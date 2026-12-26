"""The bundled engine's own commands: omnivoice-infer and omnivoice-infer-batch."""
from __future__ import annotations

import contextlib
import json
import logging
import sys
import types
from concurrent.futures import ThreadPoolExecutor

import pytest
import torch

from omnivoice.cli import infer, infer_batch
from omnivoice.models.omnivoice import _ReferenceAsrNotInstalled
from omnivoice.utils.audio import save_audio

SR = 24000


class _Model:
    sampling_rate = SR

    def __init__(self):
        self.calls = []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        texts = kwargs["text"] if isinstance(kwargs["text"], list) else [kwargs["text"]]
        if any("boom" in text for text in texts):
            raise RuntimeError("cannot say boom")
        return [torch.zeros(1, SR) for _ in texts]


@pytest.fixture(autouse=True)
def _own_logging(monkeypatch):
    """The commands replace the root logger's handlers; put them back."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    monkeypatch.setattr(root, "handlers", [])
    yield
    monkeypatch.setattr(root, "handlers", handlers)
    root.setLevel(level)


@pytest.fixture
def batch(monkeypatch, tmp_path):
    """Run the real command with a stand-in model and threads for processes."""
    model = _Model()
    ref = tmp_path / "ref.wav"
    save_audio(str(ref), torch.full((1, SR * 3), 0.1), SR)
    monkeypatch.setattr(infer_batch, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(infer_batch, "process_init",
                        lambda *_: setattr(infer_batch, "worker_model", model))
    monkeypatch.setattr(infer_batch, "worker_model", None, raising=False)
    monkeypatch.setattr(infer_batch, "get_best_device", lambda: ("cpu", 1))
    queue = types.SimpleNamespace(put=lambda _: None)
    monkeypatch.setattr(infer_batch.mp, "Manager", lambda: types.SimpleNamespace(Queue=lambda: queue))
    monkeypatch.setattr(infer_batch.mp, "set_start_method", lambda *a, **k: None)

    def run(*rows, encoding="utf-8"):
        listing = tmp_path / "list.jsonl"
        listing.write_text(
            "\n".join(row if isinstance(row, str) else json.dumps(row) for row in rows),
            encoding=encoding)
        out = tmp_path / "out"
        monkeypatch.setattr(sys, "argv", [
            "omnivoice-infer-batch", "--test_list", str(listing), "--res_dir", str(out)])
        code = infer_batch.main()
        return code, sorted(path.stem for path in out.iterdir())

    return types.SimpleNamespace(run=run, model=model, ref={"ref_audio": str(ref), "ref_text": "hi"})


def test_a_voice_can_be_made_from_a_description(batch):
    assert batch.run({"id": "a", "text": "Hello.", "instruct": "female"}) == (0, ["a"])
    [call] = batch.model.calls
    assert call["instruct"] == ["female"]
    assert call["ref_audio"] is None and call["ref_text"] is None


def test_cloned_and_described_voices_never_share_a_batch(batch):
    code, made = batch.run(
        {"id": "a", "text": "Hello.", **batch.ref},
        {"id": "b", "text": "Hello.", "instruct": "female"},
        {"id": "c", "text": "Hello.", **batch.ref},
    )
    assert (code, made) == (0, ["a", "b", "c"])
    assert sorted((len(c["text"]), c["ref_audio"] is None) for c in batch.model.calls) == [
        (1, True), (2, False)]


def test_bad_lines_are_named_and_the_others_are_still_made(batch, capsys):
    code, made = batch.run(
        {"id": "good", "text": "Hello.", **batch.ref},
        {"id": "lost", "text": "Hello.", "ref_audio": "nope.wav", "ref_text": "x"},
        {"id": "odd", "text": "Hello.", "ref_audio": ["ref.wav"], "ref_text": "x"},
        {"id": "loud", "text": "boom", **batch.ref},
        {"id": "good", "text": "Again.", **batch.ref},
        {"id": "empty", "text": " "},
        {"text": "No name."},
        "{not json",
        "[1]",
    )
    assert (code, made) == (1, ["good"])
    said = capsys.readouterr().err
    for part in ("lost: reference audio not found: nope.wav", "loud: cannot say boom",
                 "good: its \"id\" is used more than once", "empty: it has no \"text\"",
                 "odd: reference audio not found", "entry 7: it has no \"id\"", "a line of the list: not a valid JSON object",
                 "1 made, 8 failed."):
        assert part in said, part


def test_results_stay_in_their_folder_and_never_replace_each_other(batch, tmp_path):
    line = {"text": "Hello.", **batch.ref}
    code, made = batch.run(*({"id": name, **line} for name in
                             ("A", "a", "../out2", "x\\y", "c:z")))
    assert (code, made) == (1, ["A"])
    assert [path.name for path in tmp_path.glob("*.wav")] == ["ref.wav"]


def test_one_file_that_cannot_be_saved_does_not_redo_the_others(batch, monkeypatch, capsys):
    save = infer_batch.save_audio

    def failing(target, *args, **kwargs):
        if target.endswith("b.wav"):
            raise OSError("disk trouble")
        return save(target, *args, **kwargs)

    monkeypatch.setattr(infer_batch, "save_audio", failing)
    code, made = batch.run(*({"id": name, "text": "Hello.", **batch.ref} for name in "abc"))
    assert (code, made) == (1, ["a", "c"])
    assert len(batch.model.calls) == 1
    assert "Not made: b: it could not be saved: disk trouble" in capsys.readouterr().err


def test_a_list_saved_by_windows_tools_keeps_its_first_line(batch):
    assert batch.run({"id": "a", "text": "Hello.", **batch.ref}, encoding="utf-8-sig") == (0, ["a"])


def test_speed_and_language_name_on_one_line_only(batch):
    code, _ = batch.run(
        {"id": "a", "text": "Hello.", "speed": 1.2, "language_name": "English", **batch.ref},
        {"id": "b", "text": "Hello there everyone.", **batch.ref},
    )
    assert code == 0
    [call] = batch.model.calls
    assert sorted(call["speed"]) == [1.0, 1.2]
    assert set(call["language"]) == {None, "English"}


def test_an_empty_list_is_not_a_success(batch):
    assert batch.run() == (1, [])


def test_stopping_ends_only_the_commands_own_workers(batch, monkeypatch):
    def interrupted(_futures):
        raise KeyboardInterrupt

    killed = []
    monkeypatch.setattr(infer_batch, "as_completed", interrupted)
    monkeypatch.setattr(infer_batch.mp, "active_children",
                        lambda: [types.SimpleNamespace(kill=lambda: killed.append(1))])
    code, _ = batch.run({"id": "a", "text": "Hello.", **batch.ref})
    assert code == 130
    assert killed == [1]


def _infer(monkeypatch, model, *args):
    monkeypatch.setattr(infer.OmniVoice, "from_pretrained", lambda *a, **k: model)
    monkeypatch.setattr(sys, "argv", ["omnivoice-infer", "--text", "Hello.", *args])
    infer.main()


def test_infer_checks_the_reference_before_loading_the_model(monkeypatch, tmp_path, capsys):
    with pytest.raises(SystemExit) as stopped:
        _infer(monkeypatch, None, "--ref_audio", "nope.wav", "--output", str(tmp_path / "x.wav"))
    assert stopped.value.code == 2
    assert "reference audio not found: nope.wav" in capsys.readouterr().err


def test_infer_asks_for_the_words_of_the_reference(monkeypatch, tmp_path):
    ref = tmp_path / "ref.wav"
    save_audio(str(ref), torch.zeros(1, SR), SR)

    class _NoAsr(_Model):
        def generate(self, **kwargs):
            raise _ReferenceAsrNotInstalled("Model Catalogue")

    with pytest.raises(SystemExit) as stopped:
        _infer(monkeypatch, _NoAsr(), "--ref_audio", str(ref), "--output", str(tmp_path / "x.wav"))
    assert "--ref_text" in str(stopped.value.code)


def test_infer_makes_the_output_folder(monkeypatch, tmp_path):
    out = tmp_path / "new folder" / "x.wav"
    _infer(monkeypatch, _Model(), "--output", str(out))
    assert out.stat().st_size > 0


def test_demo_explains_a_half_removed_gradio(monkeypatch):
    """Uninstalling gradio can leave a folder that still imports, without its code."""
    monkeypatch.setitem(sys.modules, "gradio", types.ModuleType("gradio"))
    with contextlib.suppress(KeyError):
        monkeypatch.delitem(sys.modules, "omnivoice.cli.demo")
    with pytest.raises(SystemExit) as stopped:
        __import__("omnivoice.cli.demo")
    assert "needs Gradio" in str(stopped.value.code)
