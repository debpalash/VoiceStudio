#!/usr/bin/env python3
# Copyright    2026  Xiaomi Corp.        (authors:  Han Zhu)
#
# See ../../LICENSE for clarification regarding multiple authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Batch inference CLI for OmniVoice.

Distributes TTS generation across multiple GPUs for large-scale tasks.
Reads a JSONL test list, generates audio in parallel, and saves results.

Usage:
    omnivoice-infer-batch --model k2-fsa/OmniVoice \
        --test_list test.jsonl --res_dir results/

Test list format (JSONL, one JSON object per line):
    Required fields: "id", "text"
    Voice cloning:   "ref_audio", "ref_text"
    Voice design:    "instruct" (without "ref_audio")
    Optional:        "language_id", "language_name", "duration", "speed"

A line that cannot be spoken is reported and the others are still made. The
command exits with code 1 when any line failed.
"""

import argparse
import logging
import multiprocessing as mp
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import List, Optional, Tuple

import torch
from tqdm import tqdm

from omnivoice.models.omnivoice import OmniVoice
from omnivoice.utils.audio import load_audio, save_audio
from omnivoice.utils.common import str2bool
from omnivoice.utils.dtype import tts_dtype_name
from omnivoice.utils.data_utils import read_test_list
from omnivoice.utils.duration import RuleDurationEstimator


def get_best_device():
    """Auto-detect the best available device: CUDA > MPS > CPU."""
    if torch.cuda.is_available():
        return "cuda", torch.cuda.device_count()
    if torch.backends.mps.is_available():
        return "mps", 1
    return "cpu", 1


worker_model = None
SAMPLING_RATE = 24000


def get_parser():
    parser = argparse.ArgumentParser(description="Infer OmniVoice Model")
    parser.add_argument(
        "--model",
        type=str,
        default="k2-fsa/OmniVoice",
        help="Path to the model checkpoint (local dir or HF repo id). "
        "Audio tokenizer is expected at <checkpoint>/audio_tokenizer/.",
    )
    parser.add_argument(
        "--test_list",
        type=str,
        required=True,
        help="Path to the JSONL file containing test samples. "
        'Each line is a JSON object: {"id": "name", "text": "...", '
        '"ref_audio": "/path.wav", "ref_text": "...", '
        '"language_id": "en", "language_name": "English", '
        '"duration": 10.0, "speed": 1.2}. '
        "language_id, language_name, duration, and speed are optional.",
    )
    parser.add_argument(
        "--res_dir",
        type=str,
        required=True,
        help="Directory to save the generated audio files.",
    )
    parser.add_argument(
        "--num_step",
        type=int,
        default=32,
        help="Number of steps for iterative decoding.",
    )
    parser.add_argument(
        "--guidance_scale",
        type=float,
        default=2.0,
        help="Scale for Classifier-Free Guidance.",
    )
    parser.add_argument(
        "--t_shift",
        type=float,
        default=0.1,
        help="Shift t to smaller ones if t_shift < 1.0",
    )
    parser.add_argument(
        "--nj_per_gpu",
        type=int,
        default=1,
        help="Number of worker processes to spawn per GPU.",
    )
    parser.add_argument(
        "--audio_chunk_duration",
        type=float,
        default=15.0,
        help="Maximum duration of audio chunk (in seconds) for splitting. "
        '"Not split" if <= 0.',
    )
    parser.add_argument(
        "--audio_chunk_threshold",
        type=float,
        default=30.0,
        help=(
            "The duration threshold (in seconds) to decide"
            " whether to split audio into chunks."
        ),
    )
    parser.add_argument(
        "--batch_duration",
        type=float,
        default=1000.0,
        help="Maximum total duration (reference + generated) per batch (seconds). "
        "Only effective for parallel_chunk / no chunk mode.",
    )
    parser.add_argument(
        "--batch_size",
        type=int,
        default=0,
        help="Fixed batch size (number of samples per batch). "
        "If > 0, use fixed-size batching instead of duration-based batching.",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=0,
        help="Number of dummy inference runs per worker before real inference "
        "starts, to warm up CUDA kernels and caches.",
    )
    parser.add_argument(
        "--preprocess_prompt",
        type=str2bool,
        default=True,
        help="Whether to preprocess reference audio (silence removal, trimming). "
        "Set to False to keep raw audio.",
    )
    parser.add_argument(
        "--postprocess_output",
        type=str2bool,
        default=True,
        help="Whether to post-process generated audio (remove silence).",
    )
    parser.add_argument(
        "--layer_penalty_factor",
        type=float,
        default=5.0,
        help="The penalty factor for layer-wise sampling.",
    )
    parser.add_argument(
        "--position_temperature",
        type=float,
        default=5.0,
        help="The temperature for position selection.",
    )
    parser.add_argument(
        "--class_temperature",
        type=float,
        default=0.0,
        help="The temperature for class token sampling.",
    )
    parser.add_argument(
        "--denoise",
        type=str2bool,
        default=True,
        help="Whether to add <|denoise|> token in the reference.",
    )
    parser.add_argument(
        "--lang_id",
        type=str,
        default=None,
        help="Language id to use when test_list JSONL entries do not contain "
        "language_id/language_name fields. If provided, both language_id and "
        "language_name will be set to this value.",
    )
    return parser


def process_init(rank_queue, model_checkpoint, warmup=0):
    """Initializer for each worker process.

    Loads model (with tokenizers and duration estimator) onto a specific GPU
    via ``OmniVoice.from_pretrained()``.
    """
    global worker_model

    torch.set_num_threads(2)
    torch.set_num_interop_threads(2)

    formatter = (
        "%(asctime)s %(levelname)s [%(filename)s:%(lineno)d] "
        "[Worker %(process)d] %(message)s"
    )
    logging.basicConfig(format=formatter, level=logging.INFO, force=True)

    rank = rank_queue.get()
    device_type, device_id = rank
    if device_type == "cpu":
        worker_device = "cpu"
    elif device_type == "mps":
        worker_device = "mps"
    else:
        worker_device = f"cuda:{device_id}"

    logging.info(f"Initializing worker on device: {worker_device}")

    worker_model = OmniVoice.from_pretrained(
        model_checkpoint,
        device_map=worker_device,
        dtype=getattr(torch, tts_dtype_name(worker_device)),
        allow_tokenizer_fallback=True,
    )

    if warmup > 0:
        logging.info(f"Running {warmup} warmup iterations on {worker_device}")
        dummy_ref_audio = (
            torch.randn(1, SAMPLING_RATE),
            SAMPLING_RATE,
        )  # 1s silence
        for i in range(warmup):
            worker_model.generate(
                text=["hello"],
                language=["en"],
                ref_audio=[dummy_ref_audio],
                ref_text=["hello"],
            )
        logging.info(f"Warmup complete on {worker_device}")

    logging.info(f"Worker on {worker_device} initialized successfully.")


def estimate_sample_total_duration(
    duration_estimator: RuleDurationEstimator,
    text: str,
    ref_text: Optional[str],
    ref_audio_path: Optional[str],
    gen_duration: Optional[float] = None,
) -> float:
    ref_duration = 0.0
    if ref_audio_path:
        ref_wav = load_audio(ref_audio_path, SAMPLING_RATE)
        ref_duration = ref_wav.shape[-1] / SAMPLING_RATE

    if gen_duration is None:
        # Same stand-in as the model when there is no reference to pace from.
        pace_text, pace_duration = (
            (ref_text, ref_duration) if ref_text and ref_duration else ("Nice to meet you.", 1.0)
        )
        gen_duration = duration_estimator.estimate_duration(
            text, pace_text, pace_duration, low_threshold=2.0
        )

    return ref_duration + gen_duration


def prepare_samples(
    rows: List[dict],
    duration_estimator: RuleDurationEstimator,
    lang_id: Optional[str] = None,
) -> Tuple[List[Tuple[Tuple, float]], List[Tuple[str, str]]]:
    """Split test-list rows into speakable samples and ``(name, reason)`` problems.

    Each sample comes with its estimated total duration, used for batching.
    """
    samples, problems, seen = [], [], set()
    for number, row in enumerate(rows, 1):
        name = "" if row["id"] is None else str(row["id"])
        label = name or f"entry {number}"
        text, ref_audio = row["text"], row["ref_audio"] or None
        if not name:
            problems.append((label, 'it has no "id"'))
            continue
        # The id becomes a file name in the results folder.
        if any(char in name for char in '/\\:') or "\0" in name:
            problems.append((label, 'its "id" cannot be used as a file name'))
            continue
        # Windows and macOS do not tell "A.wav" from "a.wav".
        if name.casefold() in seen:
            problems.append((label, 'its "id" is used more than once'))
            continue
        seen.add(name.casefold())
        if not isinstance(text, str) or not text.strip():
            problems.append((label, 'it has no "text"'))
            continue
        if ref_audio and not (isinstance(ref_audio, str) and os.path.isfile(ref_audio)):
            problems.append((label, f"reference audio not found: {ref_audio}"))
            continue
        sample = (
            name,
            row["ref_text"] if ref_audio else None,
            ref_audio,
            text,
            lang_id or row["language_id"] or row["language_name"],
            row["duration"],
            row["speed"],
            row["instruct"],
        )
        try:
            total = estimate_sample_total_duration(
                duration_estimator, text, sample[1], ref_audio, gen_duration=row["duration"]
            )
        except Exception as e:
            problems.append((label, f"its reference audio could not be read: {e}"))
            continue
        samples.append((sample, total))
    return samples, problems


def make_batches(
    samples: List[Tuple[Tuple, float]], batch_duration: float, batch_size: int = 0
) -> List[List[Tuple]]:
    """Group samples, longest first, by count or by total duration.

    The model takes a reference for every item of a batch or for none, so cloned
    and designed voices never share one.
    """
    batches = []
    for cloned in (True, False):
        group = [row for row in samples if bool(row[0][2]) is cloned]
        group.sort(key=lambda x: x[1], reverse=True)
        cluster = cluster_samples_by_batch_size if batch_size > 0 else cluster_samples_by_duration
        batches += cluster(group, batch_size if batch_size > 0 else batch_duration)
    logging.info(f"Grouped {len(samples)} samples into {len(batches)} batches")
    return batches


def cluster_samples_by_duration(
    samples: List[Tuple[Tuple, float]], batch_duration: float
) -> List[List[Tuple]]:
    batches = []
    current_batch = []
    current_total_duration = 0.0

    for sample, duration in samples:
        if duration > batch_duration:
            batches.append([sample])
            continue

        if current_total_duration + duration <= batch_duration:
            current_batch.append(sample)
            current_total_duration += duration
        else:
            batches.append(current_batch)
            current_batch = [sample]
            current_total_duration = duration

    if current_batch:
        batches.append(current_batch)
    return batches


def cluster_samples_by_batch_size(
    samples: List[Tuple[Tuple, float]], batch_size: int
) -> List[List[Tuple]]:
    ordered = [sample for sample, _ in samples]
    return [ordered[i : i + batch_size] for i in range(0, len(ordered), batch_size)]


def run_inference_batch(
    batch_samples: List[Tuple],
    res_dir: str,
    **gen_kwargs,
) -> List[Tuple]:
    """Speak one batch; if it fails, try its lines one by one.

    Returns ``(name, synthesis time, audio duration, error or None)`` per line.
    """
    try:
        return _speak_batch(batch_samples, res_dir, **gen_kwargs)
    except Exception as e:
        logging.debug("Batch failed", exc_info=True)
        if len(batch_samples) == 1:
            return [(batch_samples[0][0], 0.0, 0.0, str(e) or type(e).__name__)]
        logging.warning(f"A batch of {len(batch_samples)} failed ({e}); trying its lines one by one")
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return [
        result
        for sample in batch_samples
        for result in run_inference_batch([sample], res_dir, **gen_kwargs)
    ]


def _speak_batch(
    batch_samples: List[Tuple],
    res_dir: str,
    **gen_kwargs,
) -> List[Tuple]:
    global worker_model

    save_names = []
    ref_texts = []
    ref_audio_paths = []
    texts = []
    langs = []
    durations = []
    speeds = []
    instructs = []

    for sample in batch_samples:
        save_name, ref_text, ref_audio_path, text, lang, dur, spd, instruct = sample
        save_names.append(save_name)
        ref_texts.append(ref_text)
        ref_audio_paths.append(ref_audio_path)
        texts.append(text)
        langs.append(lang)
        durations.append(dur)
        speeds.append(spd)
        instructs.append(instruct)

    cloned = ref_audio_paths[0] is not None
    start_time = time.time()
    audios = worker_model.generate(
        text=texts,
        language=langs,
        ref_audio=ref_audio_paths if cloned else None,
        ref_text=ref_texts if cloned else None,
        duration=durations if any(d is not None for d in durations) else None,
        speed=[1.0 if s is None else s for s in speeds]
        if any(s is not None for s in speeds)
        else None,
        instruct=instructs if any(i is not None for i in instructs) else None,
        **gen_kwargs,
    )
    batch_synth_time = time.time() - start_time

    results = []
    for save_name, audio in zip(save_names, audios):
        save_path = os.path.join(res_dir, save_name + ".wav")
        try:
            save_audio(save_path, audio, worker_model.sampling_rate)
        except Exception as e:
            # Only this line: the batch's other files are already complete.
            results.append((save_name, 0.0, 0.0, f"it could not be saved: {e}"))
            continue
        audio_duration = audio.shape[-1] / worker_model.sampling_rate
        results.append(
            (
                save_name,
                batch_synth_time / len(batch_samples),
                audio_duration,
                None,
            )
        )

    return results


def main():
    formatter = "%(asctime)s %(levelname)s [%(filename)s:%(lineno)d] %(message)s"
    logging.basicConfig(format=formatter, level=logging.INFO, force=True)
    mp.set_start_method("spawn", force=True)

    parser = get_parser()
    args = parser.parse_args()
    if not os.path.isfile(args.test_list):
        parser.error(f"test list not found: {args.test_list}")
    os.makedirs(args.res_dir, exist_ok=True)

    with open(args.test_list, encoding="utf-8-sig") as f:
        listed = sum(1 for line in f if line.strip())
    rows = read_test_list(args.test_list)
    samples, problems = prepare_samples(rows, RuleDurationEstimator(), args.lang_id)
    problems += [("a line of the list", "not a valid JSON object")] * (listed - len(rows))
    batches = make_batches(samples, args.batch_duration, args.batch_size)

    total_synthesis_time = []
    total_audio_duration = []

    if batches:
        device_type, num_devices = get_best_device()
        if device_type == "cpu":
            logging.warning(
                "No GPU found. Falling back to CPU inference. This might be slow."
            )

        num_processes = num_devices * args.nj_per_gpu
        logging.info(
            f"Using {device_type} ({num_devices} device(s))."
            f" Spawning {num_processes} worker processes."
        )

        manager = mp.Manager()
        rank_queue = manager.Queue()
        for rank in list(range(num_devices)) * args.nj_per_gpu:
            rank_queue.put((device_type, rank))

        executor = ProcessPoolExecutor(
            max_workers=num_processes,
            initializer=process_init,
            initargs=(rank_queue, args.model, args.warmup),
        )
        try:
            logging.info("Running batch inference")
            args_dict = vars(args)
            futures = {
                executor.submit(run_inference_batch, batch_samples=batch, **args_dict): batch
                for batch in batches
            }
            for future in tqdm(
                as_completed(futures), total=len(futures), desc="Processing samples"
            ):
                try:
                    result = future.result()
                except Exception as e:
                    problems += [(sample[0], str(e)) for sample in futures[future]]
                    continue
                for s_name, synth_time, audio_dur, error in result:
                    if error:
                        problems.append((s_name, error))
                        continue
                    total_synthesis_time.append(synth_time)
                    total_audio_duration.append(audio_dur)
            executor.shutdown()
        except KeyboardInterrupt:
            logging.error("Stopped. The lines already finished are in the results folder.")
            # Only this command's own workers: the process group can include
            # the script that started it.
            executor.shutdown(wait=False, cancel_futures=True)
            for child in mp.active_children():
                child.kill()
            return 130

    made = len(total_audio_duration)
    total_synthesis_time = sum(total_synthesis_time)
    total_audio_duration = sum(total_audio_duration)
    logging.info("--- Summary ---")
    logging.info(f"Total audio duration: {total_audio_duration:.2f}s")
    logging.info(f"Total synthesis time: {total_synthesis_time:.2f}s")
    if total_audio_duration > 0:
        average_rtf = total_synthesis_time / total_audio_duration
        logging.info(f"Average RTF: {average_rtf:.4f}")
    else:
        logging.warning("No speech was generated. RTF cannot be computed.")

    for name, reason in problems:
        logging.error(f"Not made: {name}: {reason}")
    if problems:
        logging.error(f"{made} made, {len(problems)} failed.")
        return 1
    if not samples:
        logging.error("The test list is empty.")
        return 1
    logging.info("Done!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
