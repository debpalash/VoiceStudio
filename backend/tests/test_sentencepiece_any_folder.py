"""Windows: SentencePiece could not read its vocabulary from a folder with a
non-English letter, so MOSS-TTS-Nano installed but could not speak there.

In this folder because CI runs it on Windows, where the real failure is.
"""
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from engines import _sentencepiece_paths
from services import subprocess_backend

LAUNCHER = _sentencepiece_paths.__file__
FOLDERS = ["plain", "Jos\u00e9", "\u6d4f\u89c8\u5668\u4e0b\u8f7d"]

SIDECAR = """
import json, sys
import helper_next_to_me
import sentencepiece
result = {"argv": sys.argv, "path0": sys.path[0], "name": __name__, "file": __file__}
try:
    result["pieces"] = sentencepiece.SentencePieceProcessor(model_file=sys.argv[1]).encode("hello")
except Exception as exc:
    result["error"] = type(exc).__name__
print(json.dumps(result))
sys.exit(7)
"""


def _run(command):
    run = subprocess.run([sys.executable, *map(str, command)], capture_output=True, text=True, timeout=120)
    assert run.returncode == 7, run.stderr
    return json.loads(run.stdout)


@pytest.fixture(params=FOLDERS)
def sidecar(request, tmp_path):
    folder = tmp_path / request.param
    folder.mkdir()
    (folder / "helper_next_to_me.py").write_text("")
    (folder / "main.py").write_text(SIDECAR)
    return folder


def test_an_engine_reads_a_real_vocabulary_from_any_folder(sidecar):
    spm = pytest.importorskip("sentencepiece")
    model = io.BytesIO()
    spm.SentencePieceTrainer.train(
        sentence_iterator=iter(["the library opens at nine", "hello world again"] * 50),
        model_writer=model, vocab_size=24, hard_vocab_limit=False, minloglevel=2,
    )
    vocabulary = sidecar / "tokenizer.model"
    vocabulary.write_bytes(model.getvalue())
    script = sidecar / "main.py"
    started = _run([*subprocess_backend.sidecar_command(sys.executable, str(script))[1:], vocabulary])
    assert started["pieces"]
    assert _run([LAUNCHER, script, vocabulary]) == _run([LAUNCHER, script, vocabulary]) | {
        "argv": [str(script), str(vocabulary)], "path0": str(sidecar), "name": "__main__", "file": str(script),
    }


def test_a_missing_vocabulary_is_still_an_error(sidecar):
    pytest.importorskip("sentencepiece")
    assert "error" in _run([LAUNCHER, sidecar / "main.py", sidecar / "missing.model"])


def test_the_path_is_never_given_to_the_native_code(tmp_path, monkeypatch):
    """The same check without Windows: a stand-in that refuses such a path."""
    (tmp_path / "sentencepiece.py").write_text(
        "class SentencePieceProcessor:\n"
        "    def LoadFromFile(self, name):\n"
        "        name.encode('ascii')\n"
        "        return 'by path'\n"
        "    def LoadFromSerializedProto(self, data):\n"
        "        return data\n"
    )
    model = tmp_path / "Jos\u00e9.model"
    model.write_bytes(b"vocabulary")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "sentencepiece", raising=False)
    monkeypatch.setattr(sys, "meta_path", list(sys.meta_path))
    _sentencepiece_paths.install()
    _sentencepiece_paths.install()
    import sentencepiece

    monkeypatch.delitem(sys.modules, "sentencepiece")
    processor = sentencepiece.SentencePieceProcessor()
    assert processor.LoadFromFile(str(model)) == b"vocabulary"
    assert processor.LoadFromFile("plain.model") == "by path"


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_only_windows_starts_engines_through_the_launcher(platform, monkeypatch):
    monkeypatch.setattr(subprocess_backend.sys, "platform", platform)
    command = subprocess_backend.sidecar_command("python", "main.py")
    launcher = [str(Path(LAUNCHER).resolve())] if platform == "win32" else []
    assert command == ["python", *launcher, "main.py"]
