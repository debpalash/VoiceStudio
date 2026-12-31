"""A published dub must contain every requested spoken segment, without early clipping."""
import asyncio
import json
import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
import torch
import soundfile as sf

from schemas.requests import DubRequest

# Trimming eases the take's end to zero (#4229); probe the take's real tail
# 50 ms (at 24 kHz) before the end to prove no words were cut.
_BEFORE_TAIL_FADE = -1200

@pytest.fixture
def render_dub(monkeypatch, tmp_path):
    import api.routers.dub_generate as dg
    job = {'duration': 4.0, 'dubbed_tracks': {}, 'segments': [], 'seg_wav_kind_by_lang': {'en': 'natural'}}
    path = tmp_path / 'job'
    path.mkdir()
    checkpoint = tmp_path / 'fixture-model'
    checkpoint.mkdir()
    (checkpoint / 'model.safetensors').write_bytes(b'fixture weights')
    tokenizer = checkpoint / 'audio_tokenizer'
    tokenizer.mkdir()
    (tokenizer / 'model.safetensors').write_bytes(b'fixture tokenizer')
    monkeypatch.setenv('OMNIVOICE_MODEL', str(checkpoint))
    events = []
    generated = []
    async def resolve():
        return 'omnivoice', backend
    def generate(**kwargs):
        generated.append(kwargs)
        return output[0]()
    backend = SimpleNamespace(sample_rate=24000, generate=generate, applies_own_mastering=True)
    output = [lambda: torch.ones(1, 24000) * .1]
    class Tasks:
        def is_cancelled(self, *_): return False
        async def add_task(self, tid, kind, func, *args):
            async for event in func(*args):
                if event.startswith('data: '): events.append(json.loads(event[6:]))
    monkeypatch.setattr(dg, '_resolve_dub_execution', resolve)
    monkeypatch.setattr(dg, '_get_job', lambda _: job)
    monkeypatch.setattr(dg, '_save_job', lambda *_: None)
    monkeypatch.setattr(dg, 'DUB_DIR', str(tmp_path))
    monkeypatch.setattr(dg, 'dub_seg_path', lambda _, sid: str(path / f'seg_{sid}.wav'))
    monkeypatch.setattr(dg, 'task_manager', Tasks())
    monkeypatch.setattr(dg, 'rvc_is_enabled', lambda: False)
    monkeypatch.setattr(dg, 'mark_synthetic', lambda a, *args, **kw: a)
    monkeypatch.setattr(dg, "mark_synthetic_async", AsyncMock(side_effect=lambda a, *args, **kw: a), raising=False)
    # The identity mark above embeds nothing, so marking reports as off.
    monkeypatch.setattr(dg, "will_mark", lambda: False)
    monkeypatch.setattr(dg, 'get_effect_chain', lambda _: None)
    monkeypatch.setattr(dg, 'normalize_audio', lambda a, **kw: a)

    async def run_async(**kwargs: Any) -> list[dict[str, Any]]:
        body = dict(segments=[dict(start=0, end=1, text='hello')], segment_ids=['a'], language_code='en', num_step=4)
        body.update(kwargs)
        await dg.dub_generate("job", DubRequest(**body))
        return events

    def run(**kwargs: Any) -> list[dict[str, Any]]:
        return asyncio.run(run_async(**kwargs))

    return SimpleNamespace(run=run, run_async=run_async, output=output, job=job, path=path, generated=generated)


def test_segment_watermark_does_not_block_the_event_loop(
    render_dub: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import api.routers.dub_generate as dg
    from services import watermark
    from services.model_manager import begin_watermark_pool_lifecycle

    begin_watermark_pool_lifecycle()
    callbacks = []
    marks = []

    async def scenario() -> list[dict[str, Any]]:
        loop = asyncio.get_running_loop()
        ticked = threading.Event()

        def mark(audio: torch.Tensor, sr: int, *, context: str, **_kwargs: Any) -> torch.Tensor:
            marks.append((sr, context))
            loop.call_soon_threadsafe(ticked.set)
            # An event-loop caller cannot service this callback while blocked.
            callbacks.append(ticked.wait(timeout=1.0))
            return audio + 0.02

        monkeypatch.setattr(dg, "mark_synthetic", mark)
        monkeypatch.setattr(watermark, "mark_synthetic", mark)
        monkeypatch.setattr(dg, "mark_synthetic_async", watermark.mark_synthetic_async)
        return await render_dub.run_async()

    events = asyncio.run(scenario())
    assert callbacks == [True]
    assert marks == [(24000, "dub_generate.segment")]
    assert any(event["type"] == "done" for event in events)
    audio, sr = sf.read(render_dub.path / "seg_en_a.wav")
    assert sr == 24000
    assert audio.mean() == pytest.approx(0.12, abs=1 / 32768)


def test_same_second_dub_publications_have_distinct_revisions_and_cue_bounds(render_dub, monkeypatch):
    import api.routers.dub_generate as dg

    clock = SimpleNamespace(**vars(dg.time))
    clock.time = lambda: 123
    monkeypatch.setattr(dg, "time", clock)

    render_dub.run()
    first = render_dub.job["dubbed_tracks"]["en"]
    assert first["playback_cues"]["a"] == {"start": 0, "end": 1}

    events = render_dub.run(segments=[dict(start=2, end=3, text="hello")])
    latest = render_dub.job["dubbed_tracks"]["en"]
    assert latest["publication"] != first["publication"]
    assert latest["playback_cues"]["a"] == {"start": 2, "end": 3}
    done = next(event for event in reversed(events) if event["type"] == "done")
    assert latest["playback_cues"] == done["playback_cues"]


def test_failed_segment_does_not_publish_complete_track(render_dub):
    def fail(): raise RuntimeError('engine failed')
    render_dub.output[0] = fail
    events = render_dub.run()
    assert any(e['type'] == 'error' for e in events)
    assert not any(e['type'] == 'done' for e in events)
    assert not render_dub.job['dubbed_tracks']


def test_missing_partial_cache_is_regenerated(render_dub):
    events = render_dub.run(regen_only=[])
    assert render_dub.generated
    assert (render_dub.path / 'seg_en_a.wav').exists()
    assert any(e['type'] == 'done' for e in events)


@pytest.mark.parametrize("rvc_enabled", [False, True])
def test_strict_slot_keeps_full_cache_and_fits_the_tail(render_dub, monkeypatch, rvc_enabled):
    import api.routers.dub_generate as dg
    render_dub.output[0] = lambda: torch.cat((torch.ones(1, 24000)*.1, torch.ones(1, 24000)*.3), dim=-1)
    monkeypatch.setattr(dg, "rvc_is_enabled", lambda: rvc_enabled)
    monkeypatch.setattr(dg, "apply_rvc", lambda path: path)
    calls=[]
    async def stretch(wav, target, sr):
        # Probe just before the tail fade (#4229): the loud tail must arrive uncut.
        calls.append((wav.shape[-1], target, float(wav[0,-2000])))
        return torch.nn.functional.interpolate(wav.unsqueeze(0),size=target,mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events=render_dub.run(timing_strategy='strict_slot')
    assert any(e['type']=='done' for e in events)
    assert sf.info(render_dub.path/'seg_en_a.wav').duration == 2
    assert calls and calls[0][0] == 48000 and calls[0][1] == 24000
    assert calls[0][2] == pytest.approx(.3, abs=1e-4)


def test_concise_overrun_does_not_publish_truncated_track(render_dub):
    render_dub.output[0] = lambda: torch.ones(1, 48000)*.1
    events=render_dub.run()
    assert any(e['type']=='error' for e in events)
    assert not any(e['type']=='done' for e in events)
    assert not render_dub.job['dubbed_tracks']


def test_silent_engine_output_is_not_a_successful_segment(render_dub):
    render_dub.output[0] = lambda: torch.zeros(1, 24000)
    events = render_dub.run()
    assert any(e['type'] == 'error' for e in events)
    assert not render_dub.job['dubbed_tracks']


def test_camera_cut_uses_word_times_instead_of_character_ratio():
    from services.segmentation import Segment, _apply_scene_cuts
    words = [
        {'text': 'A very long early phrase', 'start': 0, 'end': 1.8},
        {'text': 'Short later phrase', 'start': 4.0, 'end': 6.0},
    ]
    segment = Segment(start=0, end=6, text='A very long early phrase Short later phrase', extra={'words': words})
    pieces = _apply_scene_cuts([segment], [4.0])
    assert len(pieces) == 2
    assert pieces[0].end == 1.8
    assert pieces[1].start == 4
    assert pieces[0].extra['words'] == words[:1]
    assert pieces[1].text == 'Short later phrase'


def test_camera_cut_inside_a_word_does_not_reassign_speech():
    from services.segmentation import Segment, _apply_scene_cuts
    words = [
        {'text': 'A lengthy opening phrase', 'start': 0, 'end': 4},
        {'text': 'And the closing phrase', 'start': 4.5, 'end': 7},
    ]
    segment = Segment(start=0, end=7, text='A lengthy opening phrase And the closing phrase', extra={'words': words})
    assert _apply_scene_cuts([segment], [3]) == [segment]


def test_failed_regeneration_preserves_previous_track(render_dub):
    previous = render_dub.path / 'dubbed_en.wav'
    previous.write_bytes(b'previous successful output')
    render_dub.job['dubbed_tracks']['en'] = {'path': str(previous)}
    def fail(): raise RuntimeError('failure')
    render_dub.output[0] = fail
    render_dub.run()
    assert previous.read_bytes() == b'previous successful output'
    assert render_dub.job['dubbed_tracks']['en']['path'] == str(previous)


def test_timing_trims_edge_silence_but_keeps_internal_pauses():
    from services.audio_dsp import trim_speech_padding
    wav = torch.cat((torch.zeros(1, 1000), torch.ones(1, 200)*.1,
                     torch.zeros(1, 200), torch.ones(1, 200)*.1, torch.zeros(1,1000)), dim=-1)
    result = trim_speech_padding(wav, 1000)
    assert result.shape[-1] == 50 + 600 + 150  # 50 ms lead-in, 150 ms tail (#4711)
    assert torch.equal(result[..., 250:450], torch.zeros(1,200))


def _replace_subtitles(job):
    from services.dub_pipeline import replace_source_segments
    imported = [{'id': 0, 'start': 0.0, 'end': 1.0, 'text': 'imported cue'}]
    replace_source_segments(job, imported)
    return imported


def test_subtitles_replaced_during_synthesis_publish_nothing(render_dub):
    previous = render_dub.path / 'dubbed_en.wav'
    previous.write_bytes(b'previous successful output')
    render_dub.job['dubbed_tracks']['en'] = {'path': str(previous)}
    replaced = []
    def synthesize():
        replaced.append(_replace_subtitles(render_dub.job))
        return torch.ones(1, 24000) * .1
    render_dub.output[0] = synthesize
    events = render_dub.run()
    assert [e.get('error_code') for e in events if e['type'] == 'error'] == ['dub_source_changed']
    assert not any(e['type'] == 'done' for e in events)
    assert previous.read_bytes() == b'previous successful output'
    assert render_dub.job['dubbed_tracks']['en'] == {'path': str(previous)}
    assert render_dub.job['segments'] is replaced[0]
    # Neither the speech nor its fingerprint reaches the segment cache.
    assert not (render_dub.path / 'seg_en_a.wav').exists()
    assert 'seg_hashes' not in render_dub.job
    assert 'seg_order' not in render_dub.job


@pytest.fixture
def assembling(render_dub, monkeypatch):
    """Half-length speech, so strict-slot assembly awaits the underrun stretch."""
    import api.routers.dub_generate as dg
    render_dub.output[0] = lambda: torch.ones(1, 12000) * .1
    hooks = []
    async def stretch(wav, target, sr):
        for hook in hooks:
            hook()
        return torch.nn.functional.interpolate(wav.unsqueeze(0), size=target, mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    previous = render_dub.path / 'dubbed_en.wav'
    previous.write_bytes(b'previous successful output')
    render_dub.job['dubbed_tracks']['en'] = {'path': str(previous)}
    # The previous track's segment cache, as previews read it.
    cached = render_dub.path / 'seg_en_a.wav'
    cached.write_bytes(b'speech of the previous track')
    render_dub.job['seg_hashes_by_lang'] = {'en': {'a': 'previous-fingerprint'}}
    render_dub.job['seg_hashes'] = {'a': 'previous-fingerprint'}
    render_dub.job['seg_order'] = ['a']
    return SimpleNamespace(hooks=hooks, previous=previous, cached=cached)


def _assert_previous_segment_cache(render_dub, assembling):
    """Previews and partial regeneration still see only the previous track."""
    assert assembling.cached.read_bytes() == b'speech of the previous track'
    assert render_dub.job['seg_hashes_by_lang'] == {'en': {'a': 'previous-fingerprint'}}
    assert render_dub.job['seg_hashes'] == {'a': 'previous-fingerprint'}
    assert render_dub.job['seg_order'] == ['a']
    assert 'seg_num_step' not in render_dub.job


def test_subtitles_replaced_during_assembly_keep_previous_track(render_dub, assembling):
    assembling.hooks.append(lambda: _replace_subtitles(render_dub.job))
    events = render_dub.run(timing_strategy='strict_slot')
    assert [e.get('error_code') for e in events if e['type'] == 'error'] == ['dub_source_changed']
    assert not any(e['type'] == 'done' for e in events)
    assert assembling.previous.read_bytes() == b'previous successful output'
    assert render_dub.job['dubbed_tracks']['en'] == {'path': str(assembling.previous)}
    assert render_dub.job['segments'][0]['text'] == 'imported cue'
    _assert_previous_segment_cache(render_dub, assembling)
    assert not list(render_dub.path.glob('.render-*'))


def test_cancel_during_assembly_keeps_previous_track(render_dub, assembling, monkeypatch):
    import api.routers.dub_generate as dg
    cancelled = []
    monkeypatch.setattr(dg.task_manager, 'is_cancelled', lambda *_: bool(cancelled))
    assembling.hooks.append(lambda: cancelled.append(True))
    events = render_dub.run(timing_strategy='strict_slot')
    assert events[-1]['type'] == 'cancelled'
    assert not any(e['type'] == 'done' for e in events)
    assert assembling.previous.read_bytes() == b'previous successful output'
    assert render_dub.job['dubbed_tracks']['en'] == {'path': str(assembling.previous)}
    _assert_previous_segment_cache(render_dub, assembling)
    assert not list(render_dub.path.glob('.render-*'))


def test_stop_is_heard_between_lines_of_the_final_mix(render_dub, monkeypatch):
    """The mix of a long video held the event loop, so a Stop waited until it was published."""
    import api.routers.dub_generate as dg
    from services import audio_io

    stopped, mixed = [], []
    real_load = audio_io.load_audio
    monkeypatch.setattr(dg.task_manager, 'is_cancelled', lambda *_: bool(stopped))

    async def scenario():
        loop = asyncio.get_running_loop()

        def load(path, *args, **kwargs):
            mixed.append(path)
            loop.call_soon_threadsafe(stopped.append, True)  # what a Stop request does
            return real_load(path, *args, **kwargs)

        monkeypatch.setattr(audio_io, 'load_audio', load)
        lines = [dict(start=i, end=i + 1, text=f'line {i}') for i in range(3)]
        return await render_dub.run_async(segments=lines, segment_ids=['a', 'b', 'c'])

    events = asyncio.run(scenario())
    assert events[-1]['type'] == 'cancelled'
    assert len(mixed) == 1
    assert not render_dub.job['dubbed_tracks']
    assert not list(render_dub.path.glob('.render-*')) and not list(render_dub.path.glob('.*.mix'))


def test_writing_the_finished_track_does_not_block_the_event_loop(render_dub, monkeypatch):
    from services import dub_mix

    answered = []
    real_chunks = dub_mix.pcm16_chunks

    async def scenario():
        loop = asyncio.get_running_loop()
        ticked = threading.Event()

        def chunks(*args, **kwargs):
            loop.call_soon_threadsafe(ticked.set)
            answered.append(ticked.wait(timeout=1.0))
            yield from real_chunks(*args, **kwargs)

        monkeypatch.setattr(dub_mix, 'pcm16_chunks', chunks)
        return await render_dub.run_async()

    events = asyncio.run(scenario())
    assert events[-1]['type'] == 'done'
    assert answered == [True]


def test_published_render_installs_its_segment_speech(render_dub, assembling):
    events = render_dub.run(timing_strategy='strict_slot')
    assert any(e['type'] == 'done' for e in events)
    assert assembling.cached.read_bytes() != b'speech of the previous track'
    assert sf.info(assembling.cached).frames == 12000
    fingerprint = render_dub.job['seg_hashes_by_lang']['en']['a']
    assert fingerprint != 'previous-fingerprint'
    assert render_dub.job['seg_hashes'] == {'a': fingerprint}
    assert not list(render_dub.path.glob('.render-*'))


def test_failed_render_leaves_cached_speech_and_fingerprints_together(render_dub):
    cached = render_dub.path / 'seg_en_a.wav'
    cached.write_bytes(b'speech the old fingerprint describes')
    render_dub.job['seg_hashes_by_lang'] = {'en': {'a': 'old-fingerprint'}}
    calls = []
    def synthesize():
        calls.append(True)
        if len(calls) > 1:
            raise RuntimeError('engine failed')
        return torch.ones(1, 24000) * .1
    render_dub.output[0] = synthesize
    events = render_dub.run(
        segments=[dict(start=0, end=1, text='new words'), dict(start=1, end=2, text='more')],
        segment_ids=['a', 'b'],
    )
    assert any(e['type'] == 'error' for e in events)
    # A later partial run trusts this pair; new speech under the old
    # fingerprint would be spliced in as up to date.
    assert cached.read_bytes() == b'speech the old fingerprint describes'
    assert render_dub.job['seg_hashes_by_lang'] == {'en': {'a': 'old-fingerprint'}}
    assert not list(render_dub.path.glob('.render-*'))


def test_published_segments_drop_qc_marks_of_the_previous_track():
    from api.routers.dub_generate import QC_FIELDS, _sync_job_segments
    job = {'segments': [{
        'id': 'a', 'start': 0.0, 'end': 1.0, 'text': 'hello', 'speaker_id': 'Speaker 1',
        'qc_drift': 0.8, 'qc_flagged': True, 'qc_recognized': 'yellow',
        'qc_measured_start': 0.1, 'qc_measured_end': 0.9,
    }]}
    _sync_job_segments(job, DubRequest(
        segments=[dict(start=0, end=1, text='hola')], segment_ids=['a'], language_code='es',
    ))
    (row,) = job['segments']
    assert row['text'] == 'hola' and row['speaker_id'] == 'Speaker 1'
    assert not set(QC_FIELDS) & set(row)


def test_qc_annotations_during_render_neither_block_nor_survive_publication(render_dub):
    render_dub.job['segments'] = [{'id': 'a', 'start': 0.0, 'end': 1.0, 'text': 'hello'}]
    def synthesize():
        # /dub/qc annotates the live rows in place; that is not a subtitle edit.
        render_dub.job['segments'][0].update(qc_drift=0.9, qc_flagged=True)
        return torch.ones(1, 24000) * .1
    render_dub.output[0] = synthesize
    events = render_dub.run()
    assert any(e['type'] == 'done' for e in events)
    assert 'qc_flagged' not in render_dub.job['segments'][0]
    assert 'qc_drift' not in render_dub.job['segments'][0]


def test_subtitle_only_render_keeps_all_speech_without_any_media(render_dub, monkeypatch):
    import api.routers.dub_generate as dg
    render_dub.job['subtitle_only'] = True
    render_dub.job['duration'] = 2
    render_dub.output[0] = lambda: torch.ones(1, 120000) * .1
    async def stretch(wav, target, sr):
        return torch.nn.functional.interpolate(wav.unsqueeze(0), size=target, mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events = render_dub.run(
        segments=[dict(start=0, end=1, text='hello'), dict(start=1, end=2, text='goodbye')],
        segment_ids=['a', 'b'], auto_fit_overflow=True,
    )
    assert any(event['type'] == 'done' for event in events), events
    assert not any(event['type'] == 'error' for event in events)
    track = render_dub.job['dubbed_tracks']['en']['path']
    assert sf.info(track).duration == pytest.approx(2, abs=.01)
    assert sf.info(render_dub.path / 'seg_en_a.wav').duration == 5
    assert sf.info(render_dub.path / 'seg_en_b.wav').duration == 5


def test_subtitle_only_tiny_cue_still_speaks_its_words(render_dub, monkeypatch):
    import api.routers.dub_generate as dg
    render_dub.job['subtitle_only'] = True
    async def stretch(wav, target, sr):
        return torch.nn.functional.interpolate(wav.unsqueeze(0), size=target, mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events = render_dub.run(segments=[dict(start=0, end=.02, text='hello')], auto_fit_overflow=True)
    assert render_dub.generated
    assert any(event['type'] == 'done' for event in events), events


def test_subtitle_only_default_keeps_its_requested_timing(render_dub, monkeypatch):
    """Fixed-window compression for SRT-only projects is part of the opt-in rescue."""
    import api.routers.dub_generate as dg
    render_dub.job['subtitle_only'] = True
    render_dub.job['duration'] = 2
    render_dub.output[0] = lambda: torch.ones(1, 120000) * .1
    async def stretch(wav, target, sr):
        pytest.fail('default SRT-only rendering must not compress speech')
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events = render_dub.run(
        segments=[dict(start=0, end=1, text='hello'), dict(start=1, end=2, text='goodbye')],
        segment_ids=['a', 'b'],
    )
    assert events[-1]['error_code'] == 'dub_timing_overflow'
    assert not render_dub.job['dubbed_tracks']


def test_failed_fit_can_retry_without_tts_and_survives_restart(render_dub, monkeypatch):
    """The user's failure: short slot, valid speech, then change timing and retry."""
    import api.routers.dub_generate as dg
    render_dub.output[0] = lambda: torch.ones(1, 48000) * .1
    first = render_dub.run(timing_strategy='concise')
    assert first[-1]['error_code'] == 'dub_timing_overflow'
    assert first[-1]['speech_saved'] == 1
    assert not render_dub.job['dubbed_tracks']
    assert not (render_dub.path / 'seg_en_a.wav').exists()
    assert list((render_dub.path / '.speech-checkpoints').glob('*.wav'))
    assert not list(render_dub.path.glob('.render-*'))
    # The next HTTP request creates a fresh cache object; nothing kept in RAM.
    render_dub.output[0] = lambda: pytest.fail('Valid speech must not be synthesized again')
    async def stretch(wav, target, sr):
        return torch.nn.functional.interpolate(wav.unsqueeze(0), size=target, mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events = render_dub.run(timing_strategy='strict_slot')
    assert events[-1]['type'] == 'done', events[-1]
    assert events[-1]['speech_reused'] == 1
    assert sf.info(render_dub.path / 'seg_en_a.wav').duration == 2


def test_long_phrase_stops_before_generating_the_rest(render_dub):
    render_dub.output[0] = lambda: torch.ones(1, 72000) * .1
    events = render_dub.run(segments=[dict(start=0, end=1, text='first'), dict(start=1, end=2, text='later')], segment_ids=['a', 'b'])
    assert events[-1]['error_code'] == 'dub_timing_overflow'
    assert events[-1]['segment_id'] == 'a'
    assert events[-1]['speech_s'] == pytest.approx(3)
    assert events[-1]['room_s'] == pytest.approx(1)
    assert len(render_dub.generated) == 1


def test_overflow_counts_the_gap_and_budget_a_line_may_use(render_dub):
    """The reported room is what the check allowed, not the cue's own length."""
    render_dub.output[0] = lambda: torch.ones(1, 72000) * .1
    events = render_dub.run(
        segments=[dict(start=0, end=1, text='first'), dict(start=1.2, end=2, text='later')],
        segment_ids=['a', 'b'], overflow_budget_s=.5,
    )
    assert events[-1]['error_code'] == 'dub_timing_overflow'
    assert events[-1]['speech_s'] == pytest.approx(3)
    assert events[-1]['room_s'] == pytest.approx(1 + .5 + .15)


def test_remixed_take_that_no_longer_fits_reports_both_lengths(render_dub):
    """A re-mix checks saved speech against new timing without synthesizing it."""
    render_dub.output[0] = lambda: torch.ones(1, 48000) * .1
    first = render_dub.run(segments=[dict(start=0, end=3, text='hello')])
    assert first[-1]['type'] == 'done'
    events = render_dub.run(segments=[dict(start=0, end=1, text='hello')], regen_only=[])
    assert events[-1]['error_code'] == 'dub_timing_overflow'
    assert events[-1]['speech_s'] == pytest.approx(2)
    assert events[-1]['room_s'] == pytest.approx(1)
    assert len(render_dub.generated) == 1


def test_fixed_window_overflow_reports_the_fitted_speech(render_dub, monkeypatch):
    import api.routers.dub_generate as dg
    render_dub.job['subtitle_only'] = True
    render_dub.job['duration'] = 2
    render_dub.output[0] = lambda: torch.ones(1, 48000) * .1
    async def stretch(wav, target, sr):
        return wav[..., :target + 240]  # a fit that lands 10 ms long
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events = render_dub.run(segments=[dict(start=0, end=1, text='hello')], auto_fit_overflow=True)
    assert events[-1]['error_code'] == 'dub_timing_overflow'
    assert 'subtitle window' in events[-1]['error']
    assert events[-1]['speech_s'] == pytest.approx(1.01)
    assert events[-1]['room_s'] == pytest.approx(1)


def test_line_with_no_time_to_play_in_reports_zero_room(render_dub, monkeypatch):
    """A cue that starts within a sample of the source's end has nothing to fit into."""
    _stretch_linear(monkeypatch)
    render_dub.job['duration'] = 1.0
    render_dub.output[0] = lambda: torch.ones(1, 48000) * .1
    events = render_dub.run(segments=[dict(start=1 - 1e-5, end=2, text='hello')], auto_fit_overflow=True)
    assert events[-1]['error_code'] == 'dub_timing_overflow'
    assert 'no time to play in' in events[-1]['error']
    assert events[-1]['speech_s'] == pytest.approx(2)
    assert events[-1]['room_s'] == 0


def test_synthesis_failure_reuses_completed_rows_on_retry(render_dub):
    calls=[]
    def synthesize():
        calls.append(True)
        if len(calls)==2: raise RuntimeError('engine unavailable')
        return torch.ones(1, 12000)*.1
    render_dub.output[0]=synthesize
    kwargs=dict(segments=[dict(start=0, end=1, text='first'),dict(start=1, end=2, text='second')],segment_ids=['a','b'])
    events=render_dub.run(**kwargs)
    assert events[-1]['type']=='error'
    assert events[-1]['speech_saved']==1
    events=render_dub.run(**kwargs)
    assert events[-1]['type']=='done'
    assert events[-1]['speech_reused']==1
    assert len(calls)==3


def test_explicit_regenerate_still_creates_a_new_take(render_dub):
    from services.dub_clip_takes import choices
    assert render_dub.run()[-1]['type']=='done'
    before=len(render_dub.generated)
    assert render_dub.run(regen_only=['a'])[-1]['type']=='done'
    assert len(render_dub.generated)==before+1
    assert len(choices(str(render_dub.path), 0, "en", "a")["takes"]) == 2


def test_edit_only_regenerates_the_changed_text_after_failure(render_dub):
    calls=[]
    def synthesize():
        calls.append(True)
        if len(calls)==2:raise RuntimeError('engine unavailable')
        return torch.ones(1,12000)*.1
    render_dub.output[0]=synthesize
    kwargs=dict(segments=[dict(start=0,end=1,text='first'),dict(start=1,end=2,text='second')],segment_ids=['a','b'])
    render_dub.run(**kwargs)
    kwargs['segments'][1]['text']='edited second'
    assert render_dub.run(**kwargs)[-1]['type']=='done'
    assert len(calls)==3


def test_recovery_checkpoint_is_scoped_to_track_language(render_dub):
    render_dub.run(language_code='en')
    before=len(render_dub.generated)
    render_dub.run(language_code='fr')
    assert len(render_dub.generated)==before+1


def test_automatic_overflow_fits_whole_phrase_and_announces_playable_take(render_dub, monkeypatch):
    import api.routers.dub_generate as dg
    render_dub.output[0] = lambda: torch.cat((torch.ones(1, 24000)*.1, torch.ones(1, 24000)*.3), dim=-1)
    calls = []
    async def stretch(wav, target, sr):
        calls.append((wav.shape[-1], target, float(wav[0, _BEFORE_TAIL_FADE])))
        return torch.nn.functional.interpolate(wav.unsqueeze(0), size=target, mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events = render_dub.run(auto_fit_overflow=True)
    assert events[-1]['type'] == 'done'
    assert events[-1]['fit_status'][0]['auto_adjusted'] is True
    assert calls[0] == pytest.approx((48000, 24000, .3), abs=1e-4)
    ready = next(e for e in events if e['type'] == 'segment_ready')
    assert ready['segment_id'] == 'a' and ready['language_code'] == 'en'
    assert events.index(ready) < next(i for i,e in enumerate(events) if e['type'] == 'assembling')
    # The audition survives staging cleanup and retains the complete natural take.
    response = dg.dub_speech_preview('job', *ready['preview_url'].split('/')[-2:])
    assert sf.info(response.path).duration == 2
    assert sf.info(render_dub.path / 'seg_en_a.wav').duration == 2


def test_automatic_fitting_is_opt_in():
    assert DubRequest(segments=[dict(start=0, end=1, text="hello")]).auto_fit_overflow is False


def test_default_concise_overflow_still_blocks_without_compression(render_dub, monkeypatch):
    import api.routers.dub_generate as dg
    render_dub.output[0] = lambda: torch.ones(1, 48000) * .1
    calls = []
    async def stretch(wav, target, sr):
        calls.append(target)
        return wav[..., :target]
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events = render_dub.run()
    assert events[-1]['error_code'] == 'dub_timing_overflow'
    assert not calls
    assert not render_dub.job['dubbed_tracks']


def test_default_smart_fit_overflow_still_blocks_without_rescue(render_dub):
    render_dub.job['duration'] = 1.0
    render_dub.output[0] = lambda: torch.ones(1, 48000) * .1
    events = render_dub.run(timing_strategy='smart_fit',
        fit_options={'allow_video_retime': False, 'audio_rate_cap': 1.2, 'max_audio_only_rate': 1.2})
    assert events[-1]['error_code'] == 'dub_timing_overflow'
    assert 'fitting limits' in events[-1]['error']
    # Two seconds of speech at the 1.8x audio-only ceiling, against the second the source has.
    assert events[-1]['speech_s'] == pytest.approx(2 / 1.8, abs=1e-3)
    assert events[-1]['room_s'] == pytest.approx(1)
    assert not any(e['type'] == 'done' for e in events)
    assert not render_dub.job['dubbed_tracks']


def test_playable_first_take_survives_a_later_engine_failure(render_dub):
    import api.routers.dub_generate as dg
    def synthesize():
        if len(render_dub.generated) == 2:
            raise RuntimeError('second line failed')
        return torch.ones(1, 24000)*.1
    render_dub.output[0] = synthesize
    events = render_dub.run(segments=[dict(start=0,end=1,text='first'),dict(start=2,end=3,text='second')], segment_ids=['a','b'])
    ready = [e for e in events if e['type'] == 'segment_ready']
    assert len(ready) == 1 and ready[0]['segment_id'] == 'a'
    assert events[-1]['type'] == 'error'
    response = dg.dub_speech_preview('job', *ready[0]['preview_url'].split('/')[-2:])
    assert sf.info(response.path).duration == 1
    assert not render_dub.job['dubbed_tracks']


def test_smart_fit_overflow_is_rescued_in_one_pitch_preserving_pass(render_dub, monkeypatch):
    import api.routers.dub_generate as dg
    render_dub.job['duration'] = 1.0
    render_dub.output[0] = lambda: torch.cat((torch.ones(1,24000)*.1, torch.ones(1,24000)*.3), dim=-1)
    calls=[]
    async def stretch(wav, target, sr):
        calls.append((wav.shape[-1], target, float(wav[0, _BEFORE_TAIL_FADE])))
        return torch.nn.functional.interpolate(wav.unsqueeze(0),size=target,mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events=render_dub.run(timing_strategy='smart_fit',auto_fit_overflow=True,
        fit_options={'allow_video_retime':False, 'audio_rate_cap':1.2,'max_audio_only_rate':1.2})
    assert events[-1]['type']=='done'
    assert len(calls)==1 and calls[0] == pytest.approx((48000,24000,.3),abs=1e-4)
    assert events[-1]['fit_status'][0]['audio_rate']==2
    assert events[-1]['fit_status'][0]['auto_adjusted'] is True


@pytest.mark.parametrize('render_id,token', [('../escape','a'*64),('a'*32,'../escape'),('a'*32,'b'*63)])
def test_speech_preview_rejects_invalid_paths(render_dub, render_id, token):
    import api.routers.dub_generate as dg
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        dg.dub_speech_preview('job',render_id,token)
    assert error.value.status_code==404


def _generation_plan(**overrides):
    import api.routers.dub_generate as dg
    body=dict(segments=[dict(start=0,end=1,text='hello')],segment_ids=['a'],language_code='en',num_step=4)
    body.update(overrides)
    return asyncio.run(dg.dub_generation_plan('job',DubRequest(**body)))


def test_preflight_reports_exact_reuse_without_synthesizing_or_publishing(render_dub):
    first=_generation_plan()
    assert first['synthesize']==1 and first['reuse']==0
    assert not render_dub.generated and not render_dub.job['dubbed_tracks']
    assert not list(render_dub.path.iterdir())
    render_dub.run()
    calls=len(render_dub.generated)
    import copy
    before=copy.deepcopy(render_dub.job)
    second=_generation_plan()
    assert second['synthesize']==0 and second['reuse']==1
    assert len(render_dub.generated)==calls and render_dub.job==before
    assert _generation_plan(guidance_scale=3)['synthesize']==1
    assert _generation_plan(regen_only=['a'])['synthesize']==1


def test_preflight_detects_a_corrupt_checkpoint_and_preserves_old_track(render_dub):
    render_dub.run()
    checkpoint=next((render_dub.path/'.speech-checkpoints').glob('*.wav'))
    checkpoint.write_bytes(b'broken')
    track=(render_dub.path/'dubbed_en.wav').read_bytes()
    plan=_generation_plan()
    assert plan['synthesize']==1 and plan['reuse']==0
    assert (render_dub.path/'dubbed_en.wav').read_bytes()==track


def test_tiny_spoken_cue_on_a_media_job_is_refused_before_any_synthesis(render_dub):
    """Main refuses this cue only after the whole render (dub_speech_missing);
    the same refusal now comes first, naming the cue and the fix."""
    from fastapi import HTTPException
    body=dict(segments=[dict(start=0,end=1,text='Hello'),dict(start=1,end=1.049,text='Right?')],segment_ids=['first','short'])
    plan=_generation_plan(**body)
    assert [(i['code'], i['cue'], i['segment_id']) for i in plan['issues']]==[('dub_cue_too_short', 2, 'short')]
    with pytest.raises(HTTPException) as error:
        render_dub.run(**body)
    assert error.value.status_code==422
    assert error.value.detail['code']=='dub_cue_too_short'
    message=error.value.detail['message']
    assert 'subtitle 2 holds words but lasts only 0.049 s (1.000-1.049 s)' in message
    assert 'Lengthen each one or merge it with a neighbouring subtitle' in message
    assert 'overflow' not in message
    assert not render_dub.generated
    assert not render_dub.job['dubbed_tracks']


def test_empty_tiny_cue_on_a_media_job_is_silence(render_dub):
    body=dict(segments=[dict(start=0,end=1,text='Hello'),dict(start=1,end=1.049,text='')],segment_ids=['first','short'])
    assert _generation_plan(**body)['issues']==[]
    assert render_dub.run(**body)[-1]['type']=='done'


def _stretch_linear(monkeypatch):
    import api.routers.dub_generate as dg
    async def stretch(wav, target, sr):
        return torch.nn.functional.interpolate(wav.unsqueeze(0), size=target, mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)


@pytest.mark.parametrize('segments,code,message', [
    ([dict(start=0,end=2,text='one'),dict(start=1.5,end=3,text='two')],
     'dub_cue_overlap', 'subtitle 2 starts before subtitle 1 ends'),
    ([dict(start=0,end=1,text='one'),dict(start=1,end=5,text='two')],
     'dub_cue_beyond_media', 'subtitle 2 ends at 5.00 s, past the end of the source (4.00 s)'),
])
def test_rescued_srt_windows_name_the_cues_to_fix(render_dub, monkeypatch, segments, code, message):
    from fastapi import HTTPException
    render_dub.job['subtitle_only'] = True
    _stretch_linear(monkeypatch)
    body=dict(segments=segments, segment_ids=['a','b'], auto_fit_overflow=True)
    plan=_generation_plan(**body)
    assert [(i['code'], i['cue'], i['segment_id']) for i in plan['issues']]==[(code, 2, 'b')]
    with pytest.raises(HTTPException) as error:
        render_dub.run(**body)
    assert error.value.status_code==422
    assert error.value.detail['code']=='dub_cue_windows_invalid'
    assert message in error.value.detail['message']
    assert 'turn off automatic overflow fitting' in error.value.detail['message']
    assert not render_dub.generated
    assert not render_dub.job['dubbed_tracks']


def test_overlapping_srt_cues_without_rescue_keep_mains_timing(render_dub):
    render_dub.job['subtitle_only'] = True
    events=render_dub.run(segments=[dict(start=0,end=2,text='one'),dict(start=1.5,end=3,text='two')], segment_ids=['a','b'])
    assert events[-1]['type']=='done'


def test_combining_a_tiny_cue_only_generates_the_combined_speech(render_dub):
    old=[dict(start=0,end=1,text='Hello'),dict(start=1,end=2,text='For it to have attributes')]
    render_dub.run(segments=old,segment_ids=['first','next'])
    calls=len(render_dub.generated)
    merged=[old[0],dict(start=1,end=3,text='Right? For it to have attributes')]
    plan=_generation_plan(segments=merged,segment_ids=['first','short'])
    assert plan['issues']==[] and plan['synthesize']==1 and plan['reuse']==1
    events=render_dub.run(segments=merged,segment_ids=['first','short'])
    assert events[-1]['type']=='done'
    assert len(render_dub.generated)==calls+1
    assert events[-1]['speech_reused']==1


def test_narration_keeps_original_captions_and_fits_without_delay(render_dub):
    render_dub.output[0] = lambda: torch.ones(1, 24000 * 5) * .1
    captions = [dict(start=0, end=.03, text='Hello'), dict(start=.03, end=1, text='world.')]
    events = render_dub.run(timing_strategy='narration', segments=[dict(start=0,end=1,text='Hello world.')], segment_ids=['block_ab'], caption_segments=captions, caption_segment_ids=['a','b'])
    done = next(e for e in events if e['type'] == 'done')
    assert done['fit_status'][0]['audio_rate'] == pytest.approx(5)
    assert done['fit_status'][0]['drift_s'] == 0
    assert done['fit_status'][0]['placed_end'] <= 1
    assert render_dub.generated[0]['duration'] is None
    assert [s['text'] for s in render_dub.job['segments']] == ['Hello','world.']
    assert render_dub.job['segments'][0]['end'] == .03
    assert render_dub.job['narration_scripts']['en']['blocks'][0]['text'] == 'Hello world.'
    assert render_dub.job['dubbed_tracks']['en']['duration'] == 4
    assert render_dub.job['narration_scripts']['en']['blocks'][0]['start'] == 0
    assert render_dub.job['narration_scripts']['en']['blocks'][0]['end'] == 1


def test_narration_export_keeps_caption_cues_and_uses_speech_blocks_for_clips(render_dub):
    from api.routers import dub_export as de
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        DubRequest(segments=[dict(start=0,end=1,text='Hello')],timing_strategy='narration')
    render_dub.run(timing_strategy='narration',segments=[dict(start=0,end=1,text='Hello world.',source_ids=['a','b'])],segment_ids=['block_ab'],caption_segments=[dict(start=0,end=.4,text='Hello'),dict(start=.4,end=1,text='world.')],caption_segment_ids=['a','b'])
    job=render_dub.job
    assert len(de._segments_for_lang(job,'en')) == 2
    assert len(de._speech_segments(job,'en')) == 1
    assert de._speech_order(job,'en') == ['block_ab']
    assert de._has_narration_audio(job['dubbed_tracks'].values())


def test_bounded_narration_does_not_move_the_following_block_and_reuses_full_takes(render_dub, monkeypatch):
    import api.routers.dub_generate as dg
    render_dub.output[0] = lambda: torch.cat((torch.ones(1, 24000)*.1, torch.ones(1, 24000)*.3),dim=-1)
    calls=[]
    async def stretch(wav,target,sr):
        calls.append((wav.shape[-1],target,float(wav[0, _BEFORE_TAIL_FADE])))
        return torch.nn.functional.interpolate(wav.unsqueeze(0),size=target,mode='linear').squeeze(0)
    monkeypatch.setattr(dg,'_pitch_preserving_stretch',stretch)
    kwargs=dict(timing_strategy='narration', segments=[dict(start=0,end=1,text='Hello',source_ids=['a']),dict(start=2,end=3,text='World',source_ids=['b'])],segment_ids=['one','two'],caption_segments=[dict(start=0,end=1,text='Hello'),dict(start=2,end=3,text='World')],caption_segment_ids=['a','b'])
    events=render_dub.run(**kwargs)
    done=next(e for e in events if e['type']=='done')
    assert [(s['placed_start'],s['placed_end'],s['drift_s']) for s in done['fit_status']]==[(0,1,0),(2,3,0)]
    assert done["playback_cues"] == {
        "one": {"start": 0.0, "end": 1.0},
        "two": {"start": 2.0, "end": 3.0},
    }
    assert all(c[0]==48000 and c[1]==24000 and c[2]==pytest.approx(.3,abs=1e-4) for c in calls)
    assert [s['end'] for s in render_dub.job['narration_scripts']['en']['blocks']]==[1,3]
    audio,_=sf.read(render_dub.job['dubbed_tracks']['en']['path'])
    assert max(abs(audio[24000:48000]))==0
    generated=len(render_dub.generated)
    repeated=render_dub.run(**kwargs,regen_only=[])
    assert next(e for e in reversed(repeated) if e['type']=='done')['speech_reused']==2
    assert len(render_dub.generated)==generated
    assert sf.info(render_dub.job['dubbed_tracks']['en']['path']).duration==4


def test_narration_rejects_shifted_source_windows_before_synthesis():
    from pydantic import ValidationError
    with pytest.raises(ValidationError,match='original SRT'):
        DubRequest(timing_strategy='narration',segments=[dict(start=1,end=3,text='Hello',source_ids=['a'])],segment_ids=['one'],caption_segments=[dict(start=0,end=2,text='Hello')],caption_segment_ids=['a'])


def test_plan_verifies_interrupted_speech_without_mutating_recovery_files(render_dub):
    render_dub.output[0] = lambda: torch.ones(1, 48000) * .1
    assert render_dub.run()[-1]['error_code'] == 'dub_timing_overflow'
    before = {str(p.relative_to(render_dub.path)): p.read_bytes()
              for p in render_dub.path.rglob('*') if p.is_file()}
    calls = len(render_dub.generated)
    assert _generation_plan()['reuse'] == 1
    assert _generation_plan(guidance_scale=3)['synthesize'] == 1
    assert len(render_dub.generated) == calls
    assert {str(p.relative_to(render_dub.path)): p.read_bytes()
            for p in render_dub.path.rglob('*') if p.is_file()} == before
    recovery = render_dub.path / '.resume' / 'en' / 'seg_a.wav'
    recovery.write_bytes(b'broken')
    assert _generation_plan()['synthesize'] == 1
    assert recovery.read_bytes() == b'broken'


def test_checkpointed_take_is_marked_once_through_the_watermark_pool(render_dub, monkeypatch):
    import shutil
    import api.routers.dub_generate as dg
    from services import dub_resume
    marks = []
    async def mark(audio, sr, *, context):
        marks.append(context)
        return audio + .02
    # Fresh speech goes through main's single async mark, never a second
    # synchronous mark inside the synthesis thread.
    monkeypatch.setattr(dg, 'mark_synthetic_async', mark)
    monkeypatch.setattr(dg, 'will_mark', lambda: True)
    monkeypatch.setattr(dg, 'mark_synthetic', lambda *a, **k: pytest.fail('marked off the watermark pool'))
    calls = []
    def synthesize():
        calls.append(True)
        if len(calls) == 2:
            raise RuntimeError('engine unavailable')
        return torch.ones(1, 24000) * .1
    render_dub.output[0] = synthesize
    kwargs = dict(segments=[dict(start=0, end=1, text='first'), dict(start=2, end=3, text='second')], segment_ids=['a', 'b'])
    assert render_dub.run(**kwargs)[-1]['type'] == 'error'
    assert marks == ['dub_generate.segment']
    # Only the private checkpoint remains (no interrupted-render journal).
    shutil.rmtree(render_dub.path / dub_resume.JOURNAL_DIRNAME, ignore_errors=True)
    assert list((render_dub.path / '.speech-checkpoints').glob('*.wav'))
    done = render_dub.run(**kwargs)[-1]
    assert done['type'] == 'done' and done['speech_reused'] == 1
    assert marks == ['dub_generate.segment'] * 2
    published, _ = sf.read(render_dub.path / 'seg_en_a.wav', dtype='float32')
    assert published.max() == pytest.approx(.12, abs=1e-3)


def test_rerenders_keep_only_recent_speech_previews(render_dub):
    import api.routers.dub_generate as dg
    urls = []
    for _ in range(7):
        events = render_dub.run()
        assert events[-1]['type'] == 'done'
        urls.append([e for e in events if e['type'] == 'segment_ready'][-1]['preview_url'])
    renders = list((render_dub.path / '.speech-previews').iterdir())
    # The current render plus the four before it; older takes are released.
    assert len(renders) == 5
    assert dg.dub_speech_preview('job', *urls[-1].split('/')[-2:]).path
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        dg.dub_speech_preview('job', *urls[0].split('/')[-2:])


@pytest.mark.parametrize('duration,segments', [
    # A job without a recorded source duration.
    (0.0, [dict(start=0, end=1, text='hello')]),
    # Overlapping cues: the next line starts with this one.
    (4.0, [dict(start=0, end=1, text='hello'), dict(start=0, end=1, text='again')]),
])
def test_concise_rescue_never_lets_overflow_through_unfitted(render_dub, monkeypatch, duration, segments):
    import api.routers.dub_generate as dg
    render_dub.job['duration'] = duration
    render_dub.output[0] = lambda: torch.ones(1, 48000) * .1
    calls = []
    async def stretch(wav, target, sr):
        calls.append(target)
        return torch.nn.functional.interpolate(wav.unsqueeze(0), size=target, mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events = render_dub.run(segments=segments, segment_ids=[str(i) for i in range(len(segments))], auto_fit_overflow=True)
    assert events[-1]['type'] == 'done'
    # The take is fitted into at least its own cue, never mixed over the next.
    assert events[-1]['fit_status'][0]['auto_adjusted'] is True
    assert calls[0] == 24000
    # The published track holds that speech, even with no recorded duration.
    track, _ = sf.read(render_dub.job['dubbed_tracks']['en']['path'], dtype='float32')
    assert len(track) >= 24000
    assert abs(track[:24000]).max() > .05


def test_pitch_preserving_fit_reports_missing_ffmpeg(monkeypatch):
    from services import ffmpeg_utils

    monkeypatch.setattr(ffmpeg_utils, 'find_ffmpeg', lambda: None)
    with pytest.raises(RuntimeError, match='FFmpeg.*Audio tools'):
        asyncio.run(ffmpeg_utils._pitch_preserving_stretch(torch.ones(1, 480), 240, 24000))


def test_cold_engine_probe_runs_off_the_dubbing_event_loop(monkeypatch):
    from services import tts_backend

    probe_threads = []

    def unavailable():
        probe_threads.append(threading.get_ident())
        return False, 'test engine unavailable'

    monkeypatch.setattr(tts_backend, 'active_backend_id', lambda: 'omnivoice')
    monkeypatch.setattr(tts_backend, 'ensure_engine_licence', lambda cls: None)
    # 'omnivoice' resolves to a host-specific subclass (e.g. the MPS subprocess
    # backend on Apple Silicon), so patch whichever class the resolver returns.
    monkeypatch.setattr(tts_backend.get_backend_class('omnivoice'), 'is_available', staticmethod(unavailable))
    with pytest.raises(ValueError, match='test engine unavailable'):
        asyncio.run(tts_backend.resolve_generation_backend(require_cloning=True))
    assert len(probe_threads) == 1
    assert probe_threads[0] != threading.get_ident()


def test_fixed_window_tiny_cue_language_is_validated_before_synthesis(render_dub, monkeypatch):
    import api.routers.dub_generate as dg
    render_dub.job['subtitle_only'] = True
    _, backend = asyncio.run(dg._resolve_dub_execution())
    checked = []
    def check(language):
        checked.append(language)
        raise ValueError('unsupported language')
    backend._check_language = check
    async def stretch(wav, target, sr):
        return torch.nn.functional.interpolate(wav.unsqueeze(0), size=target, mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    # The tiny cue is spoken under fixed windows, so it is validated too.
    with pytest.raises(ValueError, match='unsupported language'):
        render_dub.run(segments=[dict(start=0, end=.02, text='hello')], language='Klingon', auto_fit_overflow=True)
    assert checked == ['Klingon']
    assert not render_dub.generated


def test_rescue_fits_inside_a_known_source_end_and_publishes_it(render_dub, monkeypatch):
    import api.routers.dub_generate as dg
    render_dub.job['duration'] = 1.0
    render_dub.output[0] = lambda: torch.ones(1, 72000) * .1
    calls = []
    async def stretch(wav, target, sr):
        calls.append(target)
        return torch.nn.functional.interpolate(wav.unsqueeze(0), size=target, mode='linear').squeeze(0)
    monkeypatch.setattr(dg, '_pitch_preserving_stretch', stretch)
    events = render_dub.run(segments=[dict(start=0, end=2, text='hello')], auto_fit_overflow=True)
    assert events[-1]['type'] == 'done'
    assert calls == [24000]
    track, _ = sf.read(render_dub.job['dubbed_tracks']['en']['path'], dtype='float32')
    assert len(track) == 24000 and abs(track[-1200:-600]).max() > .05


def test_rescue_refuses_a_cue_that_starts_after_the_source(render_dub):
    from fastapi import HTTPException
    render_dub.job['duration'] = 1.0
    with pytest.raises(HTTPException) as error:
        render_dub.run(segments=[dict(start=0, end=1, text='one'), dict(start=1.5, end=2, text='two')],
                       segment_ids=['a', 'b'], auto_fit_overflow=True)
    assert error.value.status_code == 422
    assert 'subtitle 2 starts at 1.50 s, after the source ends (1.00 s)' in error.value.detail['message']
    assert not render_dub.generated


def test_fixed_window_with_no_playable_time_is_refused(render_dub):
    from fastapi import HTTPException
    render_dub.job['subtitle_only'] = True
    render_dub.job['duration'] = 1.0
    with pytest.raises(HTTPException) as error:
        render_dub.run(segments=[dict(start=0, end=1, text='one'), dict(start=1, end=1.0005, text='two')],
                       segment_ids=['a', 'b'], auto_fit_overflow=True)
    assert error.value.status_code == 422
    assert [i['code'] for i in error.value.detail['issues']] == ['dub_cue_beyond_media']


@pytest.mark.parametrize('ids', [['a', 'a'], ['part:1', 'part/1'], ['Take', 'take']])
def test_rows_sharing_one_speech_file_are_refused(render_dub, ids):
    from fastapi import HTTPException
    body = dict(segments=[dict(start=0, end=1, text='one'), dict(start=1, end=2, text='two')], segment_ids=ids)
    assert [i['code'] for i in _generation_plan(**body)['issues']] == ['dub_segment_id_collision']
    with pytest.raises(HTTPException) as error:
        render_dub.run(**body)
    assert error.value.detail['code'] == 'dub_segment_ids_collide'
    assert 'subtitle 2 has the same id as subtitle 1' in error.value.detail['message']
    assert not render_dub.generated


def test_tiny_cue_removed_by_pronunciation_is_intended_silence(render_dub):
    body = dict(segments=[dict(start=0, end=1, text='Hello'), dict(start=1, end=1.02, text='[[label|]]')],
                segment_ids=['first', 'gone'])
    assert _generation_plan(**body)['issues'] == []
    assert render_dub.run(**body)[-1]['type'] == 'done'


def test_plan_reports_a_silent_saved_take_like_generation(render_dub):
    render_dub.run()
    path = render_dub.path / 'seg_en_a.wav'
    sf.write(path, [0.0] * 24000, 24000)
    plan = _generation_plan(regen_only=[])
    assert [(i['code'], i['segment_id']) for i in plan['issues']] == [('dub_speech_missing', 'a')]
    assert render_dub.run(regen_only=[])[-1]['error_code'] == 'dub_speech_missing'


def _flaky_marking(monkeypatch):
    """Marking that fails until ``state['works']``; a mark adds 0.02."""
    import api.routers.dub_generate as dg
    from services import watermark

    state = {'works': False}

    def mark(audio, *_args, **_kwargs):
        return audio + 0.02 if state['works'] else audio

    monkeypatch.setattr(dg, 'mark_synthetic_async', AsyncMock(side_effect=mark))
    monkeypatch.setattr(watermark, 'mark_synthetic', mark)
    monkeypatch.setattr(watermark, "_generator", object())  # The fake embedder is already loaded.
    monkeypatch.setattr(dg, 'will_mark', lambda: True)
    monkeypatch.setattr(watermark, 'will_mark', lambda: True)
    return state


def _level(path):
    from services.audio_io import load_audio
    return pytest.approx(float(load_audio(str(path))[0].max()), abs=0.002)


@pytest.mark.parametrize('rerender', [{}, {'regen_only': []}], ids=['checkpoint', 'published'])
def test_take_whose_mark_failed_is_marked_later_without_synthesis(render_dub, monkeypatch, rerender):
    marking = _flaky_marking(monkeypatch)
    seg = render_dub.path / 'seg_en_a.wav'
    assert render_dub.run()[-1]['type'] == 'done'
    assert _level(seg) == 0.1

    assert render_dub.run(**rerender)[-1]['type'] == 'done'  # still broken
    assert _level(seg) == 0.1

    marking['works'] = True
    assert render_dub.run(**rerender)[-1]['type'] == 'done'
    assert _level(seg) == 0.12
    assert render_dub.run(**rerender)[-1]['type'] == 'done'
    assert _level(seg) == 0.12  # marked once, not again
    assert len(render_dub.generated) == 1


def test_rvc_output_never_becomes_the_kept_take(render_dub, monkeypatch):
    """Marking a reused take after RVC used to save the converted voice over it."""
    import api.routers.dub_generate as dg
    from services.audio_io import atomic_save_wav, load_audio

    def convert(path):
        audio, rate = load_audio(path)
        atomic_save_wav(path, audio * 5, rate)
        return path

    marking = _flaky_marking(monkeypatch)
    monkeypatch.setattr(dg, 'apply_rvc', convert)
    seg = render_dub.path / 'seg_en_a.wav'
    assert render_dub.run()[-1]['type'] == 'done'

    marking['works'] = True
    monkeypatch.setattr(dg, 'rvc_is_enabled', lambda: True)
    assert render_dub.run()[-1]['type'] == 'done'
    assert _level(seg) == 0.52
    monkeypatch.setattr(dg, 'rvc_is_enabled', lambda: False)
    assert render_dub.run()[-1]['type'] == 'done'
    assert _level(seg) == 0.12
    assert len(render_dub.generated) == 1


def test_missing_reference_warning_names_no_home_path(caplog):
    import api.routers.dub_generate as dg
    dg.warn_if_ref_missing('/Users/someone/private/clip.wav', job_id='j-redact', seg_id='s1')
    assert 'clip.wav' in caplog.text and '/Users/someone' not in caplog.text


def test_mux_keeps_shortest_unless_a_mapped_track_is_narration():
    from api.routers import dub_export as de
    tracks = {'fr': {'timing_strategy': 'narration'}, 'es': {'timing_strategy': 'concise'}}
    assert not de._has_narration_audio([tracks['es']])
    assert de._has_narration_audio([tracks['es'], tracks['fr']])


def test_fixed_window_shorter_than_a_sample_is_refused(render_dub):
    from fastapi import HTTPException
    render_dub.job['subtitle_only'] = True
    render_dub.job['duration'] = 2.0
    with pytest.raises(HTTPException) as error:
        render_dub.run(segments=[dict(start=0, end=1, text='one'), dict(start=1.5, end=1.50001, text='two')],
                       segment_ids=['a', 'b'], auto_fit_overflow=True)
    assert [i['code'] for i in error.value.detail['issues']] == ['dub_cue_invalid_window']
    assert not render_dub.generated


@pytest.mark.parametrize('cancel', [False, True])
def test_dub_waits_for_brief_rvc_contention_and_checks_cancellation(render_dub, monkeypatch, cancel):
    from api.routers import dub_generate as dg

    resume = threading.Event()
    cancelled = threading.Event()
    attempts = []
    monkeypatch.setattr(dg, 'rvc_is_enabled', lambda: True)
    monkeypatch.setattr(dg.task_manager, 'is_cancelled', lambda *_: cancelled.is_set())
    monkeypatch.setattr(dg, '_convert_rvc_segment', lambda audio, rate: (audio * 3, rate))

    with type(dg._rvc_pool)() as pool:
        monkeypatch.setattr(dg, '_rvc_pool', pool)
        pool.submit(resume.wait, 10)
        submit = pool.submit

        def contend(*args, **kwargs):
            attempts.append(True)
            try:
                return submit(*args, **kwargs)
            except dg.GpuPoolBusyError:
                # Free the worker during backoff, after the first rejection.
                loop = asyncio.get_running_loop()
                if cancel:
                    loop.call_soon(cancelled.set)
                loop.call_later(0.02, resume.set)
                raise

        monkeypatch.setattr(pool, 'submit', contend)
        try:
            events = asyncio.run(render_dub.run_async())
        finally:
            resume.set()
    assert not any(e['type'] == 'warning' and 'RVC skipped' in e['message'] for e in events)
    if cancel:
        assert len(attempts) == 1
        assert events[-1]['type'] == 'cancelled'
        assert not (render_dub.path / 'seg_en_a.wav').exists()
    else:
        assert len(attempts) >= 2
        assert events[-1]['type'] == 'done'
        assert _level(render_dub.path / 'seg_en_a.wav') == 0.3


def test_dub_rvc_busy_engine_keeps_finished_take(render_dub, monkeypatch):
    from api.routers import dub_generate as dg
    from services import rvc

    monkeypatch.setattr(dg, 'rvc_is_enabled', lambda: True)

    def convert(_path):
        with rvc._engine_lease():
            pytest.fail('Another call still owns RVC')

    monkeypatch.setattr(dg, 'apply_rvc', convert)
    with rvc._rvc_lock:
        async def render():
            return await asyncio.wait_for(render_dub.run_async(), 4)
        events = asyncio.run(render())
    assert any(e['type'] == 'warning' and 'RVC skipped' in e['message'] for e in events)
    assert events[-1]['type'] == 'done'
    assert _level(render_dub.path / 'seg_en_a.wav') == 0.1


def test_dub_rvc_queue_timeout_keeps_original_audio_and_never_starts_abandoned_job(render_dub, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from api.routers import dub_generate as dg

    blocker = threading.Event()
    applied = []
    monkeypatch.setattr(dg, 'rvc_is_enabled', lambda: True)
    monkeypatch.setattr(dg, 'apply_rvc', lambda path: applied.append(path))
    with ThreadPoolExecutor(max_workers=1) as cpu:
        monkeypatch.setattr(dg, '_rvc_pool', cpu)
        cpu.submit(blocker.wait, 10)
        try:
            async def render():
                return await asyncio.wait_for(render_dub.run_async(), 4)
            events = asyncio.run(render())
        finally:
            blocker.set()
    assert not applied
    assert any(e['type'] == 'warning' and 'RVC skipped' in e['message'] for e in events)
    assert events[-1]['type'] == 'done'
    assert _level(render_dub.path / 'seg_en_a.wav') == 0.1


def test_dub_rvc_timeout_leaves_abandoned_worker_its_own_wav(render_dub, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    from api.routers import dub_generate as dg
    from services.audio_io import atomic_save_wav, load_audio

    proceed = threading.Event()
    paths = []
    wrote = []

    def convert(path):
        paths.append(Path(path))
        if proceed.wait(10):
            signal, rate = load_audio(path)
            atomic_save_wav(path, signal * 3, rate)
            wrote.append(True)
            return path

    guard = dg.run_on_gpu_pool_guarded

    async def fast_guard(job, **kwargs):
        if kwargs.get('what') == 'Dub RVC':
            kwargs['timeout'] = 0.15
        return await guard(job, **kwargs)

    monkeypatch.setattr(dg, 'rvc_is_enabled', lambda: True)
    monkeypatch.setattr(dg, 'apply_rvc', convert)
    monkeypatch.setattr(dg, 'run_on_gpu_pool_guarded', fast_guard)
    with ThreadPoolExecutor(max_workers=1) as cpu:
        monkeypatch.setattr(dg, '_rvc_pool', cpu)
        try:
            async def render():
                return await asyncio.wait_for(render_dub.run_async(), 4)
            events = asyncio.run(render())
            assert paths and paths[0].is_file()
            assert any(e['type'] == 'warning' and 'RVC skipped' in e['message'] for e in events)
            assert events[-1]['type'] == 'done'
            published = render_dub.path / 'seg_en_a.wav'
            assert _level(published) == 0.1
        finally:
            proceed.set()
    # A late write remains confined to the worker's independent scratch WAV.
    assert wrote == [True]
    assert not paths[0].exists()
    assert _level(published) == 0.1


@pytest.mark.parametrize('failure', ['busy', 'timeout'])
def test_partial_render_repairs_only_the_skipped_voice_conversion(render_dub, monkeypatch, failure):
    from api.routers import dub_generate as dg
    from services.incremental import plan_incremental

    monkeypatch.setattr(dg, 'rvc_is_enabled', lambda: True)
    calls = []

    def convert(audio, sample_rate):
        calls.append(True)
        if len(render_dub.generated) == 1:
            if failure == 'busy':
                raise dg.GpuPoolBusyError('busy')
            raise dg.GpuJobTimeoutError('timeout')
        return audio * 3, sample_rate

    monkeypatch.setattr(dg, '_convert_rvc_segment', convert)
    segments = [dict(start=0, end=1, text='first'), dict(start=2, end=3, text='second')]
    inputs = [dict(seg, id=sid, num_step=4, speed=1, guidance_scale=2)
              for sid, seg in zip(['a', 'b'], segments)]
    body = dict(segments=segments, segment_ids=['a', 'b'])
    first = render_dub.run(**body)[-1]
    assert first['type'] == 'done'
    assert _level(render_dub.path / 'seg_en_a.wav') == 0.1
    assert _level(render_dub.path / 'seg_en_b.wav') == 0.3
    assert first['seg_hashes'] == render_dub.job['seg_hashes_by_lang']['en']
    plan = plan_incremental(inputs, stored_hashes=first['seg_hashes'], track_lang='en')
    assert plan['stale'] == ['a']
    assert plan['fresh'] == ['b']
    initial_conversion_calls = len(calls)

    # A fit-only or otherwise partial request cannot reuse the failed
    # conversion even if its caller never performed the incremental check.
    plan = _generation_plan(**body, regen_only=[])
    assert plan['synthesize'] == 1
    assert plan['reuse'] == 1
    repaired = render_dub.run(**body, regen_only=[])[-1]
    assert repaired['type'] == 'done'
    assert len(render_dub.generated) == 3
    assert len(calls) == initial_conversion_calls + 1
    assert _level(render_dub.path / 'seg_en_a.wav') == 0.3
    assert _level(render_dub.path / 'seg_en_b.wav') == 0.3
    assert plan_incremental(inputs, stored_hashes=repaired['seg_hashes'], track_lang='en')['fresh'] == ['a', 'b']


@pytest.mark.parametrize('conversion', ['different-rate', 'unusable', 'no-conversion'])
def test_partial_render_preserves_accepted_rvc_takes(render_dub, monkeypatch, conversion):
    from api.routers import dub_generate as dg
    from services.audio_io import atomic_save_wav, load_audio
    from services.incremental import plan_incremental

    monkeypatch.setattr(dg, 'rvc_is_enabled', lambda: True)
    calls = []

    def convert(path):
        calls.append(path)
        if conversion == 'no-conversion':
            return None
        level = 0.3 if conversion == 'different-rate' else 0.0
        atomic_save_wav(path, torch.ones(1, 40000) * level, 40000)
        return path

    monkeypatch.setattr(dg, 'apply_rvc', convert)
    segments = [dict(start=0, end=1, text='first'), dict(start=2, end=3, text='second')]
    inputs = [dict(seg, id=sid, num_step=4, speed=1, guidance_scale=2)
              for sid, seg in zip(['a', 'b'], segments)]
    body = dict(segments=segments, segment_ids=['a', 'b'])
    events = render_dub.run(**body)
    first = events[-1]
    assert first['type'] == 'done'
    warning = any(e['type'] == 'warning' and 'RVC skipped' in e['message'] for e in events)
    assert warning == (conversion != 'different-rate')
    kept = render_dub.path / 'seg_en_b.wav'
    signal, sr = load_audio(str(kept))
    assert sr == 24000
    assert signal.shape[-1] == 24000
    expected_level = 0.3 if conversion == 'different-rate' else 0.1
    assert float(signal[0, 12000]) == pytest.approx(expected_level, abs=0.002)
    original_bytes = kept.read_bytes()
    assert plan_incremental(inputs, stored_hashes=first['seg_hashes'], track_lang='en')['fresh'] == ['a', 'b']

    # Editing one cue must preserve the accepted take of its neighbor,
    # regardless of the converter's native rate or a lasting failure.
    segments[0]['text'] = 'first edited'
    plan = _generation_plan(**body, regen_only=['a'])
    assert plan['synthesize'] == 1
    assert plan['reuse'] == 1
    repaired = render_dub.run(**body, regen_only=['a'])[-1]
    assert repaired['type'] == 'done'
    assert len(render_dub.generated) == len(calls) == 3
    assert kept.read_bytes() == original_bytes


@pytest.mark.parametrize('checkpoint_only', [True, False])
def test_shortened_review_slot_skips_stale_speech_recovery(render_dub, monkeypatch, checkpoint_only):
    import shutil
    from services.dub_resume import JOURNAL_DIRNAME
    from services.narration_check import GenerationReview

    slots = []

    def review(self, text, rate, reference, seed, speed, generate, *, slot, **kwargs):
        slots.append(slot)
        return generate(seed)

    monkeypatch.setattr(GenerationReview, 'render', review)
    # Leave an oversized reviewed take in both the journal and the checkpoint.
    render_dub.output[0] = lambda: torch.ones(1, 48000) * .1
    assert render_dub.run(verify_speech=True)[-1]['error_code'] == 'dub_timing_overflow'
    if checkpoint_only:
        shutil.rmtree(render_dub.path / JOURNAL_DIRNAME)
    assert _generation_plan(verify_speech=True)['reuse'] == 1

    changed = dict(verify_speech=True, segments=[dict(start=0, end=.5, text='hello')])
    render_dub.output[0] = lambda: torch.ones(1, 10000) * .1
    assert _generation_plan(**changed)['synthesize'] == 1
    assert render_dub.run(**changed)[-1]['type'] == 'done'
    assert slots == [1, .5]


@pytest.mark.parametrize("batch_case", ["clean", "empty", "cancel"])
def test_checked_native_batch_skips_recovered_cues_and_reviews_raw_first_takes(render_dub, monkeypatch, batch_case):
    from api.routers import dub_generate as dg
    from services.narration_check import NarrationCheck

    levels = {'first': .1, 'second': .2, 'third': .3}
    batches = []
    serial = []
    checked = []
    cancelled = False

    def speech(text):
        return torch.full((1, 12000), levels[text])

    class Backend:
        sample_rate = 24000
        applies_own_mastering = True

        def generate(self, text, **kwargs):
            serial.append(text)
            return speech(text)

        def generate_batch(self, texts, **kwargs):
            nonlocal cancelled
            batches.append(texts)
            cancelled = batch_case == 'cancel'
            return [torch.empty(1, 0) if batch_case == 'empty' and text == 'third' else speech(text)
                    for text in texts]

    async def resolve():
        return 'omnivoice', Backend()

    def listen(self, audio):
        # Observe the actual raw waveform before any mastering.
        value = round(float(audio.mean()), 1)
        text = next(text for text, level in levels.items() if value == level)
        assert float(audio.mean()) == pytest.approx(levels[text], abs=.001)
        checked.append(text)
        return text

    monkeypatch.setattr(dg, '_resolve_dub_execution', resolve)
    monkeypatch.setattr(dg, 'native_batch_width', lambda _: 2)
    monkeypatch.setattr(dg.task_manager, 'is_cancelled', lambda *_: cancelled)
    monkeypatch.setattr(dg, 'normalize_audio', lambda audio, **kwargs: audio + .02)
    monkeypatch.setattr(NarrationCheck, '_listen', listen)
    render_dub.job['duration'] = 5.0
    segments = [dict(start=0, end=1, text='first'), dict(start=1, end=2.5, text='second'),
                dict(start=2.5, end=3.5, text='third')]
    assert render_dub.run(segments=[segments[1]], segment_ids=['b'], verify_speech=True)[-1]['type'] == 'done'
    kept = render_dub.path / 'seg_en_b.wav'
    original_bytes = kept.read_bytes()
    done = render_dub.run(segments=segments, segment_ids=['a', 'b', 'c'], verify_speech=True)[-1]
    assert batches == [['first', 'third']]
    if batch_case == 'cancel':
        assert done['type'] == 'cancelled'
        assert serial == checked == ['second']
        assert kept.read_bytes() == original_bytes
        assert not (render_dub.path / 'seg_en_a.wav').exists()
        return
    assert done['type'] == 'done'
    assert serial == (['second', 'third'] if batch_case == 'empty' else ['second'])
    assert checked == ['second', 'first', 'third']
    assert done['verification']['checked'] == 2
    assert kept.read_bytes() == original_bytes
    assert _level(render_dub.path / 'seg_en_a.wav') == .12
    assert _level(render_dub.path / 'seg_en_c.wav') == .32


def test_checked_native_batch_changed_first_reference_does_not_record_old_resume_key(render_dub, monkeypatch):
    from api.routers import dub_generate as dg
    from services.dub_resume import DubResumeJournal
    from services.narration_check import NarrationCheck
    from services.speech_quality import SpeakerCheck

    paths = {}
    for name in ('a', 'b', 'updated'):
        path = render_dub.path / f'{name}.wav'
        path.write_bytes(name.encode())
        paths[name] = str(path)
    segments = [dict(start=0, end=1, text='first', profile_id='auto-seg:a'),
                dict(start=1, end=2, text='second', profile_id='auto-seg:b')]
    render_dub.job['segments'] = [dict(id='a', speaker_id='Speaker 1'),
                                  dict(id='b', speaker_id='Speaker 2')]
    render_dub.job['segment_clones'] = {
        sid: dict(ref_audio=paths[sid], ref_text=sid, duration=4) for sid in ('a', 'b')
    }
    recorded = []
    serial = []

    class Backend:
        sample_rate = 24000
        applies_own_mastering = True

        def generate(self, text, *, ref_audio, **kwargs):
            serial.append((text, ref_audio))
            return torch.full((1, 24000), .1)

        def generate_batch(self, texts, **kwargs):
            # Change the current row's resolved inputs after journal preflight.
            render_dub.job['segment_clones']['a']['ref_audio'] = paths['updated']
            return [torch.full((1, 24000), .1), torch.full((1, 24000), .2)]

    async def resolve():
        return 'omnivoice', Backend()

    record = DubResumeJournal.record

    def record_segment(journal, segment_id, *args, **kwargs):
        recorded.append(segment_id)
        return record(journal, segment_id, *args, **kwargs)

    monkeypatch.setattr(dg, '_resolve_dub_execution', resolve)
    monkeypatch.setattr(dg, 'native_batch_width', lambda _: 2)
    monkeypatch.setattr(DubResumeJournal, 'record', record_segment)
    monkeypatch.setattr(NarrationCheck, '_listen', lambda _, audio: 'first' if audio.mean() < .15 else 'second')
    monkeypatch.setattr(SpeakerCheck, 'compare', lambda *_args, **_kwargs: None)
    done = render_dub.run(segments=segments, segment_ids=['a', 'b'], verify_speech=True)[-1]
    assert done['type'] == 'done'
    assert serial == [('first', paths['updated'])]
    assert recorded == ['b']


@pytest.mark.parametrize("scenario,drains,verified", [
    (scenario, drains, True)
    for scenario in ("direct_timeout", "broker_timeout", "broker_failure")
    for drains in (True, False)
] + [("broker_failure", True, False)])
def test_batch_waits_for_worker_before_serial_retry(render_dub, monkeypatch, drains, scenario, verified):
    from api.routers import dub_generate as dg
    from services.inference_cancellation import InferenceCancellation
    from services.mlx_batch_broker import MLXBatchBroker, wait_results
    from services.narration_check import NarrationCheck

    release = threading.Event()
    finished = threading.Event()
    started = threading.Event()
    serial = []
    batches = []
    workers = []
    guard = dg.run_on_gpu_pool_guarded
    scope = InferenceCancellation()

    def infer(texts):
        batches.append(texts)
        if scenario == "broker_failure" and 'first' in texts:
            # The broker claims both items before retrying a failed group singly.
            raise ValueError("first item failed")
        started.set()
        release.wait(timeout=5)
        finished.set()
        return [torch.zeros(1, 24000) for _ in texts]

    broker = None if scenario == "direct_timeout" else MLXBatchBroker(infer, max_batch=2)

    class Backend:
        sample_rate = 24000
        applies_own_mastering = True

        def generate_batch(self, texts, **kwargs):
            if broker is None:
                return infer(texts)
            return wait_results(broker.submit_many(texts, ['voice'] * len(texts)), poll=.001)

        def generate(self, text, **kwargs):
            serial.append(text)
            assert finished.is_set()
            return torch.full((1, 24000), .1)

    async def resolve():
        return 'omnivoice', Backend()

    async def timeout_batch(fn, *, what, **kwargs):
        if what != 'Dub generate batch':
            return await guard(fn, what=what, **kwargs)
        if scenario == "broker_failure":
            try:
                return await guard(fn, what=what, **kwargs)
            except ValueError:
                assert await asyncio.to_thread(started.wait, 2)
                if drains:
                    asyncio.get_running_loop().call_later(.02 if verified else .15, release.set)
                raise

        def run():
            try:
                with scope.activate():
                    fn()
            except TimeoutError:
                assert scope.cancelled.is_set()

        worker = threading.Thread(target=run)
        workers.append(worker)
        worker.start()
        assert await asyncio.to_thread(started.wait, 2)
        scope.cancel()
        if broker is not None:
            # The waiter has exited, but the broker still owns the inference.
            await asyncio.to_thread(worker.join, 2)
            assert not worker.is_alive() and not finished.is_set()
        if drains:
            asyncio.get_running_loop().call_later(.02 if verified else .15, release.set)
        raise dg.GpuJobTimeoutError("batch execution deadline")

    monkeypatch.setattr(dg, '_resolve_dub_execution', resolve)
    monkeypatch.setattr(dg, 'native_batch_width', lambda _: 2)
    monkeypatch.setattr(dg, 'run_on_gpu_pool_guarded', timeout_batch)
    monkeypatch.setattr(dg, '_BATCH_DRAIN_SECONDS', 1.0 if drains and verified else .02)
    monkeypatch.setattr(dg, 'batch_timeout_s', lambda *_: 3.)
    monkeypatch.setattr(NarrationCheck, '_listen', lambda *_: serial[-1])
    lines = ['first', 'second', 'third']
    try:
        events = render_dub.run(segments=[dict(start=i, end=i+1, text=text) for i, text in enumerate(lines)],
                                segment_ids=['a', 'b', 'c'], verify_speech=verified)
        if scenario == "broker_failure":
            assert batches == [lines[:2], ['first'], ['second']]
        else:
            assert batches == [lines[:2]]
        if drains:
            assert serial == lines
            assert events[-1]['type'] == 'done'
            if verified:
                assert events[-1]['verification']['checked'] == 3
        else:
            assert not serial
            assert events[-1]['type'] == 'error'
            assert not render_dub.job['dubbed_tracks']
    finally:
        release.set()
        for worker in workers:
            worker.join(timeout=2)
        if broker is not None:
            broker.shutdown()


@pytest.mark.parametrize("native,verified,replace_peer", [
    (False, False, False), (False, True, False), (True, False, False),
    (True, True, False), (True, True, True),
])
def test_replaced_reference_drops_stale_checkpoint(render_dub, monkeypatch, native, verified, replace_peer):
    from api.routers import dub_generate as dg
    from services.audio_io import load_audio
    from services.narration_check import NarrationCheck
    from services.speech_quality import SpeakerCheck

    first_ref = render_dub.path / 'first-reference.wav'
    second_ref = render_dub.path / 'second-reference.wav'
    first_ref.write_bytes(b'old')
    second_ref.write_bytes(b'second')
    calls = []

    def speech(text, ref_audio):
        from pathlib import Path

        content = Path(ref_audio).read_bytes()
        calls.append((text, content))
        level = .2 if text == 'second' else .1 if content == b'old' else .3
        audio = torch.full((1, 12000), level)
        if not verified and text == 'first' and content == b'old':
            first_ref.write_bytes(b'updated reference')
        return audio

    class Backend:
        sample_rate = 24000
        applies_own_mastering = True

        def generate(self, text, *, ref_audio, **kwargs):
            return speech(text, ref_audio)

        def generate_batch(self, texts, *, ref_audio, **kwargs):
            return [speech(text, ref) for text, ref in zip(texts, ref_audio)]

    async def resolve():
        return 'omnivoice', Backend()

    def listen(self, audio):
        level = round(float(audio.mean()), 1)
        if level == .1:
            replaced_ref = second_ref if replace_peer else first_ref
            if replaced_ref.read_bytes() != b'updated reference':
                replaced_ref.write_bytes(b'updated reference')
        return 'second' if level == .2 else 'first'

    monkeypatch.setattr(dg, '_resolve_dub_execution', resolve)
    monkeypatch.setattr(dg, 'native_batch_width', lambda _: 2 if native else 1)
    monkeypatch.setattr(NarrationCheck, '_listen', listen)
    monkeypatch.setattr(SpeakerCheck, 'compare', lambda *_args, **_kwargs: None)
    segments = [dict(start=0, end=1, text='first', profile_id='auto-seg:a'),
                dict(start=1, end=2, text='second', profile_id='auto-seg:b')]
    render_dub.job['segments'] = [dict(id='a', speaker_id='Speaker 1'),
                                  dict(id='b', speaker_id='Speaker 2')]
    render_dub.job['segment_clones'] = {
        'a': dict(ref_audio=str(first_ref), ref_text='first', duration=4),
        'b': dict(ref_audio=str(second_ref), ref_text='second', duration=4),
    }
    body = dict(segments=segments, segment_ids=['a', 'b'], verify_speech=verified)
    assert render_dub.run(**body)[-1]['type'] == 'done'
    assert ('first', b'old') in calls
    replaced_ref = second_ref if replace_peer else first_ref
    assert replaced_ref.read_bytes() == b'updated reference'
    wav = render_dub.path / 'seg_en_a.wav'
    assert float(load_audio(str(wav))[0].mean()) == pytest.approx(.1, abs=.002)

    calls.clear()
    assert render_dub.run(**body)[-1]['type'] == 'done'
    assert ('first', b'old' if replace_peer else b'updated reference') in calls
    assert float(load_audio(str(wav))[0].mean()) == pytest.approx(.1 if replace_peer else .3, abs=.002)


@pytest.mark.parametrize("oom", [False, True])
def test_verified_mlx_partial_group_retains_successful_cues(render_dub, monkeypatch, oom):
    from api.routers import dub_generate as dg
    from services.mlx_batch_broker import MLXBatchBroker, wait_results
    from services.narration_check import NarrationCheck

    levels = {'first': .1, 'second': .2, 'third': .3}
    serial = []
    reviewed = []

    def audio(text):
        return torch.full((1, 12000), levels[text])

    def infer(texts):
        if 'second' in texts:
            if oom:
                raise RuntimeError('out of memory')
            raise ValueError('bad item in group')
        return [audio(text) for text in texts]

    broker = MLXBatchBroker(infer, max_batch=3)

    class Backend:
        sample_rate = 24000
        applies_own_mastering = True

        def generate_batch(self, texts, **kwargs):
            return wait_results(broker.submit_many(texts, ['voice'] * len(texts)))

        def generate(self, text, **kwargs):
            serial.append((text, kwargs['num_step']))
            return audio(text)

    async def resolve():
        return 'omnivoice', Backend()

    def listen(self, take):
        text = next(key for key, level in levels.items() if round(float(take.mean()), 1) == level)
        reviewed.append(text)
        return text

    monkeypatch.setattr(dg, '_resolve_dub_execution', resolve)
    monkeypatch.setattr(dg, 'native_batch_width', lambda _: 3)
    monkeypatch.setattr(NarrationCheck, '_listen', listen)
    try:
        result = render_dub.run(segments=[dict(start=i, end=i+1, text=text) for i, text in enumerate(levels)],
                                segment_ids=['a', 'b', 'c'], verify_speech=True, num_step=16)
        assert result[-1]['type'] == 'done'
        assert reviewed == list(levels)
        assert serial == [('second', 8 if oom else 16)]
    finally:
        broker.shutdown()
