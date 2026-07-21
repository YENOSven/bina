from __future__ import annotations

import argparse
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
import wave
import uuid
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from columbina_engine import ColumbinaEngine, ColumbinaEngineError
from columbina_engine.env import load_project_env


DEFAULT_MODEL_PATH = Path(r"C:\Models\qwen3.5-4b-instruct-Q4_K_M.gguf")
DEFAULT_TTS_ROOT = PROJECT_ROOT.parent / "TTS"
DEFAULT_TTS_PYTHON = DEFAULT_TTS_ROOT / "venv" / "Scripts" / "python.exe"
DEFAULT_TTS_WORKER = DEFAULT_TTS_ROOT / "tts_worker.py"
EXIT_PHRASES = {
    "quit",
    "exit",
    "stop listening",
    "goodbye columbina",
    "goodbye bina",
}


@dataclass
class Recording:
    path: Path
    duration_seconds: float
    peak: float
    rms: float
    detection_seconds: float = 0.0
    pre_speech_wait_seconds: float = 0.0
    speech_duration_seconds: float = 0.0
    end_silence_seconds: float = 0.0
    raw_recording_seconds: float = 0.0
    vad_compute_seconds: float = 0.0
    vad_mode: str = "energy"


class MicrophoneListener:
    def __init__(
        self,
        *,
        sample_rate: int,
        block_ms: int,
        silence_ms: int,
        min_record_seconds: float,
        max_record_seconds: float,
        threshold_multiplier: float,
        min_threshold: float,
        end_threshold_ratio: float,
        input_device: int | str | None,
        show_mic_levels: bool = False,
        vad_mode: str = "energy",
        silero_threshold: float = 0.45,
        input_latency: str | float = "low",
    ):
        import numpy as np
        import sounddevice as sd

        self.np = np
        self.sd = sd
        self._requested_sample_rate = sample_rate
        self._block_ms = block_ms
        self._silence_ms = silence_ms
        self._min_record_seconds = min_record_seconds
        self._max_record_seconds = max_record_seconds
        self._explicit_input_device = input_device is not None
        self._avoided_hostapis: set[str] = set()
        self.input_device = input_device if input_device is not None else _best_input_device(sd)
        self.sample_rate = _resolve_input_sample_rate(sd, self.input_device, sample_rate)
        self._recalculate_block_settings()
        self.threshold_multiplier = threshold_multiplier
        self.min_threshold = min_threshold
        self.end_threshold_ratio = max(0.15, min(end_threshold_ratio, 0.95))
        self.noise_floor = 0.0
        self.end_threshold = min_threshold
        self.threshold = min_threshold
        self.show_mic_levels = show_mic_levels
        self.input_latency = input_latency
        self._warned_low_mic_signal = False
        self._energy_start_streak = 0
        self.vad_mode = str(vad_mode or "energy").lower()
        self._silero_gate = _SileroVadGate(threshold=silero_threshold) if self.vad_mode in {"silero", "auto"} else None
        if self._silero_gate is not None and not self._silero_gate.available:
            self._silero_gate = None
        if self.vad_mode == "silero" and self._silero_gate is None:
            print("Silero VAD is not available; using energy VAD.")
            self.vad_mode = "energy"
        elif self.vad_mode == "auto" and self._silero_gate is None:
            self.vad_mode = "energy"
        elif self._silero_gate is not None:
            self.vad_mode = "silero"
            print("Using Silero VAD for speech detection.")

    def calibrate(self, seconds: float = 1.0) -> float:
        for attempt in range(3):
            blocks = max(1, int(seconds * self.sample_rate / self.block_size))
            samples = []
            print("Calibrating microphone noise floor...")
            try:
                with self._input_stream() as stream:
                    for _ in range(blocks):
                        block, _overflowed = stream.read(self.block_size)
                        samples.append(block.copy())
                break
            except Exception as exc:
                if not self._recover_from_audio_error(exc, attempt=attempt, context="calibration"):
                    raise
        audio = self.np.concatenate(samples, axis=0).reshape(-1)
        noise = _rms(audio)
        self.noise_floor = noise
        self.threshold = max(self.min_threshold, noise * self.threshold_multiplier)
        self.end_threshold = max(noise * 1.35, self.threshold * self.end_threshold_ratio, self.min_threshold * 0.80)
        print(
            f"Noise floor={noise:.4f}; "
            f"speech threshold={self.threshold:.4f}; "
            f"silence threshold={self.end_threshold:.4f}"
        )
        return self.threshold

    def listen_once(self, output_path: Path) -> Recording:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        speech_blocks = []
        pre_roll = []
        started = False
        silent = 0
        total_blocks = 0
        waiting_blocks = 0
        level_peak = 0.0
        auto_adjust_blocks = max(1, int(4.0 * self.sample_rate / self.block_size))
        vad_compute_seconds = 0.0
        detection_seconds = 0.0
        end_silence_blocks = 0

        for attempt in range(3):
            try:
                print("\nListening... speak when ready. Press Ctrl+C to quit.")
                if self._silero_gate is not None:
                    self._silero_gate.reset()
                self._energy_start_streak = 0
                stream_started = time.perf_counter()
                with self._input_stream() as stream:
                    while True:
                        block, _overflowed = stream.read(self.block_size)
                        mono = block.reshape(-1).copy()
                        rms = _rms(mono)
                        level_peak = max(level_peak, rms)

                        if not started:
                            waiting_blocks += 1
                            pre_roll.append(mono)
                            pre_roll = pre_roll[-8:]
                            vad_started = time.perf_counter()
                            speech_detected = self._speech_detected(mono, rms)
                            vad_compute_seconds += time.perf_counter() - vad_started
                            if speech_detected:
                                started = True
                                detection_seconds = time.perf_counter() - stream_started
                                speech_blocks.extend(pre_roll)
                                total_blocks = len(speech_blocks)
                                print("Heard you. Recording...")
                            elif waiting_blocks >= auto_adjust_blocks:
                                self._adjust_waiting_threshold(level_peak)
                                waiting_blocks = 0
                                level_peak = 0.0
                            continue

                        speech_blocks.append(mono)
                        total_blocks += 1

                        vad_started = time.perf_counter()
                        speech_active = self._speech_active(mono, rms)
                        vad_compute_seconds += time.perf_counter() - vad_started
                        if not speech_active:
                            silent += 1
                        else:
                            silent = 0

                        if total_blocks >= self.min_blocks and silent >= self.silence_blocks:
                            end_silence_blocks = silent
                            break
                        if total_blocks >= self.max_blocks:
                            print("Reached max recording length.")
                            end_silence_blocks = silent
                            break
                break
            except Exception as exc:
                if not self._recover_from_audio_error(exc, attempt=attempt, context="listening"):
                    raise
                speech_blocks = []
                pre_roll = []
                started = False
                silent = 0
                total_blocks = 0
                end_silence_blocks = 0

        raw_audio = self.np.concatenate(speech_blocks, axis=0).reshape(-1)
        raw_recording_seconds = len(raw_audio) / self.sample_rate
        end_silence_seconds = min(
            raw_recording_seconds,
            end_silence_blocks * self.block_size / self.sample_rate,
        )
        speech_duration_seconds = max(0.0, raw_recording_seconds - end_silence_seconds)
        audio = _trim_trailing_silence(raw_audio, self.sample_rate, threshold=self.threshold * 0.35)
        _write_wav(output_path, audio, self.sample_rate)
        return Recording(
            path=output_path,
            duration_seconds=round(len(audio) / self.sample_rate, 3),
            peak=round(float(self.np.max(self.np.abs(audio))) if len(audio) else 0.0, 5),
            rms=round(_rms(audio), 5),
            detection_seconds=round(detection_seconds, 3),
            pre_speech_wait_seconds=round(detection_seconds, 3),
            speech_duration_seconds=round(speech_duration_seconds, 3),
            end_silence_seconds=round(end_silence_seconds, 3),
            raw_recording_seconds=round(raw_recording_seconds, 3),
            vad_compute_seconds=round(vad_compute_seconds, 4),
            vad_mode=self.vad_mode,
        )

    def _input_stream(self):
        return self.sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=self.block_size,
            device=self.input_device,
            latency=self.input_latency,
        )

    def _speech_detected(self, mono, rms: float) -> bool:
        if self._silero_gate is not None and self._silero_gate.observe(mono, self.sample_rate):
            self._energy_start_streak = 0
            return True
        if rms >= self.threshold:
            self._energy_start_streak += 1
        else:
            self._energy_start_streak = 0
        required_blocks = max(2, int(round(75.0 / max(1, self._block_ms))))
        return self._energy_start_streak >= required_blocks

    def _speech_active(self, mono, rms: float) -> bool:
        if self._silero_gate is not None:
            silero_active = bool(self._silero_gate.observe(mono, self.sample_rate))
            loud_energy_override = rms >= max(self.threshold * 1.20, self.end_threshold * 1.65)
            return silero_active or loud_energy_override
        return rms > self.end_threshold

    def _recalculate_block_settings(self) -> None:
        self.block_size = max(160, int(self.sample_rate * self._block_ms / 1000))
        self.silence_blocks = max(1, int(self._silence_ms / self._block_ms))
        self.min_blocks = max(1, int(self._min_record_seconds * self.sample_rate / self.block_size))
        self.max_blocks = max(self.min_blocks + 1, int(self._max_record_seconds * self.sample_rate / self.block_size))

    def _adjust_waiting_threshold(self, level_peak: float) -> None:
        if self.show_mic_levels:
            print(f"Mic level peak={level_peak:.4f}; trigger={self.threshold:.4f}")
        if level_peak < self.min_threshold * 0.15 and not self._warned_low_mic_signal:
            self._warned_low_mic_signal = True
            print("Mic input is near zero. If she still cannot hear you, try --input-device 1 or --input-device 9.")
        adaptive_floor = max(self.min_threshold, self.noise_floor * 1.55)
        if self.threshold <= adaptive_floor:
            return
        new_threshold = max(adaptive_floor, self.threshold * 0.75)
        if new_threshold < self.threshold:
            self.threshold = new_threshold
            print(f"Still listening; lowered speech threshold to {self.threshold:.4f}.")

    def _recover_from_audio_error(self, exc: Exception, *, attempt: int, context: str) -> bool:
        if attempt >= 2 or not _is_recoverable_audio_error(exc):
            raise RuntimeError(
                "The microphone stream failed and could not be recovered.\n\n"
                f"Last error: {type(exc).__name__}: {exc}\n\n"
                "Try unplugging/replugging the microphone, then run with --list-devices and pass --input-device <id>."
            ) from exc

        current_hostapi = _device_hostapi_name(self.sd, self.input_device)
        if current_hostapi and not self._explicit_input_device:
            self._avoided_hostapis.add(current_hostapi)
        print(f"Microphone stream was interrupted during {context}; retrying with a refreshed device...")
        time.sleep(0.5)
        self._refresh_input_device()
        return True

    def _refresh_input_device(self) -> None:
        if not self._explicit_input_device:
            refreshed = _best_input_device(self.sd, avoid_hostapis=self._avoided_hostapis)
            if refreshed is not None:
                self.input_device = refreshed
        self.sample_rate = _resolve_input_sample_rate(self.sd, self.input_device, self._requested_sample_rate)
        self._recalculate_block_settings()


class _SileroVadGate:
    def __init__(self, *, threshold: float):
        try:
            import numpy as np
            import torch
            from silero_vad import VADIterator, load_silero_vad
        except Exception:
            self.available = False
            return

        self.np = np
        self.torch = torch
        self.model = load_silero_vad()
        self.iterator = VADIterator(
            self.model,
            threshold=max(0.05, min(float(threshold), 0.95)),
            sampling_rate=16_000,
            min_silence_duration_ms=140,
            speech_pad_ms=30,
        )
        self.buffer = np.zeros(0, dtype=np.float32)
        self.active = False
        self.available = True

    def reset(self) -> None:
        if not self.available:
            return
        self.buffer = self.np.zeros(0, dtype=self.np.float32)
        self.active = False
        reset = getattr(self.iterator, "reset_states", None)
        if callable(reset):
            reset()

    def observe(self, mono, sample_rate: int) -> bool:
        if not self.available:
            return False
        audio = self._resample_to_16k(mono, sample_rate)
        if audio.size == 0:
            return self.active
        self.buffer = self.np.concatenate([self.buffer, audio.astype(self.np.float32, copy=False)])
        saw_speech = False
        while self.buffer.size >= 512:
            chunk = self.buffer[:512]
            self.buffer = self.buffer[512:]
            event = self.iterator(self.torch.from_numpy(chunk))
            if event:
                if "start" in event:
                    self.active = True
                    saw_speech = True
                elif "end" in event:
                    self.active = False
            if self.active:
                saw_speech = True
        return saw_speech or self.active

    def _resample_to_16k(self, mono, sample_rate: int):
        mono = self.np.asarray(mono, dtype=self.np.float32).reshape(-1)
        if int(sample_rate) == 16_000:
            return mono
        if mono.size == 0:
            return mono
        duration = mono.size / float(sample_rate)
        target_size = max(1, int(round(duration * 16_000)))
        source_x = self.np.linspace(0.0, duration, num=mono.size, endpoint=False)
        target_x = self.np.linspace(0.0, duration, num=target_size, endpoint=False)
        return self.np.interp(target_x, source_x, mono).astype(self.np.float32)


class WhisperTranscriber:
    def __init__(
        self,
        *,
        model_size: str,
        device: str,
        compute_type: str,
        beam_size: int,
        vad_filter: bool,
        language: str | None = "en",
        temperature: float = 0.0,
        hotwords: str = "",
        initial_prompt: str = "",
        condition_on_previous_text: bool = False,
        decode_filters: bool = False,
        no_speech_threshold: float = 0.60,
        log_prob_threshold: float = -1.0,
        compression_ratio_threshold: float = 2.4,
    ):
        try:
            from faster_whisper import WhisperModel
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "faster-whisper is not installed. Run: .\\.venv\\Scripts\\python.exe -m pip install -e \".[voice]\""
            ) from exc

        print(f"Loading faster-whisper {model_size} on {device}...")
        self.model = WhisperModel(model_size, device=device, compute_type=compute_type)
        self.beam_size = beam_size
        self.vad_filter = vad_filter
        self.language = language or None
        self.temperature = temperature
        self.hotwords = (hotwords or "").strip()
        self.initial_prompt = (initial_prompt or "").strip()
        self.condition_on_previous_text = bool(condition_on_previous_text)
        self.decode_filters = bool(decode_filters)
        self.no_speech_threshold = no_speech_threshold
        self.log_prob_threshold = log_prob_threshold
        self.compression_ratio_threshold = compression_ratio_threshold
        self._unsupported_kwargs: set[str] = set()
        self.last_rejected_segments: list[dict[str, float | str]] = []

    def transcribe(self, path: Path) -> str:
        kwargs = {
            "vad_filter": self.vad_filter,
            "beam_size": self.beam_size,
            "condition_on_previous_text": self.condition_on_previous_text,
            "temperature": self.temperature,
            "task": "transcribe",
        }
        if self.decode_filters:
            kwargs.update(
                {
                    "no_speech_threshold": self.no_speech_threshold,
                    "log_prob_threshold": self.log_prob_threshold,
                    "compression_ratio_threshold": self.compression_ratio_threshold,
                }
            )
        if self.language:
            kwargs["language"] = self.language
        if self.hotwords:
            kwargs["hotwords"] = self.hotwords
        if self.initial_prompt:
            kwargs["initial_prompt"] = self.initial_prompt
        for key in list(self._unsupported_kwargs):
            kwargs.pop(key, None)
        while True:
            try:
                segments, _info = self.model.transcribe(str(path), **kwargs)
                break
            except TypeError as exc:
                unsupported = _unexpected_keyword_from_type_error(exc)
                if not unsupported or unsupported not in kwargs:
                    raise
                self._unsupported_kwargs.add(unsupported)
                kwargs.pop(unsupported, None)
        accepted: list[str] = []
        self.last_rejected_segments = []
        for segment in segments:
            reason = ""
            if self.decode_filters:
                reason = _whisper_segment_rejection_reason(
                    segment,
                    no_speech_threshold=self.no_speech_threshold,
                    log_prob_threshold=self.log_prob_threshold,
                    compression_ratio_threshold=self.compression_ratio_threshold,
                )
            if reason:
                self.last_rejected_segments.append(
                    {
                        "reason": reason,
                        "start": float(getattr(segment, "start", 0.0) or 0.0),
                        "end": float(getattr(segment, "end", 0.0) or 0.0),
                        "compression_ratio": float(getattr(segment, "compression_ratio", 0.0) or 0.0),
                        "no_speech_prob": float(getattr(segment, "no_speech_prob", 0.0) or 0.0),
                    }
                )
                continue
            text = str(getattr(segment, "text", "") or "").strip()
            if text:
                accepted.append(text)
        return " ".join(accepted).strip()


def _whisper_segment_rejection_reason(
    segment,
    *,
    no_speech_threshold: float | None,
    log_prob_threshold: float | None,
    compression_ratio_threshold: float | None,
) -> str:
    compression_ratio = float(getattr(segment, "compression_ratio", 0.0) or 0.0)
    if compression_ratio_threshold is not None and compression_ratio > compression_ratio_threshold:
        return "repetition"

    no_speech_prob = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
    avg_logprob = float(getattr(segment, "avg_logprob", 0.0) or 0.0)
    if (
        no_speech_threshold is not None
        and log_prob_threshold is not None
        and no_speech_prob > no_speech_threshold
        and avg_logprob < log_prob_threshold
    ):
        return "no_speech"
    return ""


class TTSWorkerClient:
    def __init__(
        self,
        *,
        device: str,
        settings: dict | None = None,
        show_logs: bool = False,
        engine: str = "auto",
        timeout_seconds: float = 8.0,
        dtype: str = "auto",
    ):
        if not DEFAULT_TTS_PYTHON.exists() or not DEFAULT_TTS_WORKER.exists():
            raise RuntimeError(f"TTS worker is not ready: {DEFAULT_TTS_WORKER}")
        self.settings = settings or {}
        self.device = device
        self.engine = engine
        self.show_logs = show_logs
        self.timeout_seconds = timeout_seconds
        self.dtype = dtype
        self.last_elapsed_seconds = 0.0
        self.last_stage_timings: dict = {}
        self.last_response: dict = {}
        self.start_count = 0
        self._response_queue: queue.Queue[dict] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self.process: subprocess.Popen | None = None
        self._start_process()

    def _start_process(self, *, ready_timeout: float = 120.0) -> None:
        self.start_count += 1
        env = os.environ.copy()
        env["COLUMBINA_TTS_ENGINE"] = self.engine
        env["COLUMBINA_TTS_DTYPE"] = self.dtype
        if self.engine == "reference":
            env["COLUMBINA_TTS_DISABLE_FINETUNED"] = "1"
        elif self.engine == "finetuned":
            env["COLUMBINA_TTS_DISABLE_FINETUNED"] = "0"
        self._response_queue = queue.Queue()
        print(f"Starting Columbina TTS worker... lifecycle_start_count={self.start_count}")
        self.process = subprocess.Popen(
            [str(DEFAULT_TTS_PYTHON), str(DEFAULT_TTS_WORKER), self.device],
            cwd=DEFAULT_TTS_ROOT,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None if self.show_logs else subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            args=(self.process, self._response_queue),
            name="columbina-tts-reader",
            daemon=True,
        )
        self._reader_thread.start()
        ready = self._read_until(
            lambda payload: payload.get("event") in {"ready", "startup_error", "stopped"} or not payload.get("ok", True),
            timeout=ready_timeout,
        )
        if not ready.get("ok") or ready.get("event") != "ready":
            raise RuntimeError(f"TTS worker failed to start: {ready}")
        engine = ready.get("engine") or "unknown"
        timings = ready.get("stage_timings") or {}
        gpu = ready.get("gpu_verification") or {}
        speaker_source = timings.get("speaker_embedding_source") or "unknown"
        recomputed = timings.get("speaker_embedding_recomputed")
        print(
            f"TTS ready on {ready.get('device')} using {engine}: {ready.get('profile')} "
            f"(speaker={speaker_source}, recomputed={recomputed}, "
            f"dtype={ready.get('inference_dtype')}, all_gpu={gpu.get('all_gpu')}, "
            f"startup={ready.get('startup_seconds')}s)"
        )

    def synthesize(self, text: str, output: Path) -> Path:
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError("TTS worker is not running. Restart the voice chat so the worker is created once cleanly.")
        request_id = uuid.uuid4().hex
        request = {"request_id": request_id, "text": text, "output": str(output), "settings": self.settings}
        self._send(request)
        try:
            response = self._read_until(
                lambda payload: (
                    payload.get("event") == "stopped"
                    or (
                        payload.get("request_id") == request_id
                        and payload.get("event") in {"synthesized", "error"}
                    )
                ),
                timeout=self.timeout_seconds,
            )
        except TimeoutError as exc:
            raise RuntimeError(
                f"TTS timed out after {self.timeout_seconds:.1f}s. "
                "The worker was left running so it will not restart mid-conversation; "
                "try a shorter reply or a faster TTS engine."
            ) from exc
        if not response.get("ok"):
            raise RuntimeError(f"TTS failed: {response.get('error')}")
        if response.get("event") == "stopped":
            raise RuntimeError(response.get("error") or "TTS worker stopped unexpectedly.")
        self.last_elapsed_seconds = float(response.get("elapsed_seconds") or 0.0)
        self.last_stage_timings = dict(response.get("stage_timings") or {})
        self.last_response = dict(response)
        return Path(response["output"])

    def close(self) -> None:
        if self.process is None or self.process.poll() is not None:
            return
        try:
            self._send({"command": "quit"})
            self._read_until(lambda payload: payload.get("event") in {"bye", "stopped"}, timeout=2.0)
        except Exception:
            pass
        finally:
            self._terminate()

    def _send(self, payload: dict) -> None:
        if self.process is None or self.process.stdin is None:
            raise RuntimeError("TTS worker stdin is closed.")
        self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def _read_response(self, *, timeout: float | None = None) -> dict:
        try:
            return self._response_queue.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError("Timed out waiting for TTS worker response.") from exc

    def _read_until(self, predicate, *, timeout: float | None = None) -> dict:
        deadline = None if timeout is None else time.perf_counter() + timeout
        while True:
            remaining = None if deadline is None else max(0.001, deadline - time.perf_counter())
            if deadline is not None and remaining <= 0.001:
                raise TimeoutError("Timed out waiting for TTS worker response.")
            payload = self._read_response(timeout=remaining)
            if predicate(payload):
                return payload
            self._handle_worker_event(payload)

    def _handle_worker_event(self, payload: dict) -> None:
        event = payload.get("event")
        if event == "lifecycle":
            message = payload.get("message") or "event"
            if message in {"worker_starting", "worker_ready", "worker_quitting", "request_started", "request_finished"}:
                details = []
                for key in ["request_id", "engine", "device", "elapsed_seconds", "startup_seconds"]:
                    if payload.get(key) is not None:
                        details.append(f"{key}={payload.get(key)}")
                stage = payload.get("stage_timings") or {}
                if message == "request_finished" and stage:
                    for label, key in [
                        ("pre", "preprocessing_seconds"),
                        ("embed", "speaker_embedding_lookup_seconds"),
                        ("model", "model_inference_seconds"),
                        ("vocoder", "vocoder_seconds"),
                        ("wav", "waveform_serialization_seconds"),
                        ("piper_first", "piper_first_chunk_seconds"),
                    ]:
                        if stage.get(key) is not None:
                            details.append(f"{label}={float(stage[key]):.2f}s")
                    if stage.get("gpu_util_max_percent") is not None:
                        details.append(f"gpu_max={int(float(stage['gpu_util_max_percent']))}%")
                    if stage.get("gpu_vram_max_mib") is not None:
                        details.append(f"vram={int(float(stage['gpu_vram_max_mib']))}MiB")
                    if stage.get("torch_cuda_end_max_allocated_mib") is not None:
                        details.append(f"cuda_alloc={int(float(stage['torch_cuda_end_max_allocated_mib']))}MiB")
                suffix = f" ({', '.join(details)})" if details else ""
                print(f"TTS lifecycle: {message}{suffix}")
            return
        if event in {"synthesized", "error"}:
            if self.show_logs:
                print(f"TTS stale response ignored: {payload}")
            return
        if self.show_logs:
            print(f"TTS worker event ignored: {payload}")

    def _reader_loop(self, process: subprocess.Popen, response_queue: queue.Queue[dict]) -> None:
        if process.stdout is None:
            return
        for line in process.stdout:
            try:
                response_queue.put(json.loads(line))
            except Exception as exc:
                response_queue.put({"ok": False, "event": "error", "error": f"{type(exc).__name__}: {exc}"})
        code = process.poll()
        response_queue.put({"ok": False, "event": "stopped", "error": f"TTS worker stopped unexpectedly with code {code}."})

    def _terminate(self) -> None:
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except Exception:
                self.process.kill()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Always-on local Columbina voice chat: microphone -> faster-whisper -> Mistral -> TTS -> playback."
    )
    parser.add_argument("--model-path", type=Path, default=None)
    parser.add_argument("--whisper-model", default="base.en")
    parser.add_argument("--whisper-device", default="cuda", choices=["cuda", "cpu"])
    parser.add_argument("--whisper-compute-type", default="float16")
    parser.add_argument("--whisper-beam-size", type=int, default=1)
    parser.add_argument("--whisper-vad-filter", action="store_true")
    parser.add_argument("--tts-device", default="auto", choices=["auto", "cuda", "cpu"])
    parser.add_argument("--tts-temperature", type=float, default=0.68)
    parser.add_argument("--tts-top-p", type=float, default=0.90)
    parser.add_argument("--tts-top-k", type=int, default=60)
    parser.add_argument("--tts-repetition-penalty", type=float, default=1.18)
    parser.add_argument("--tts-cfm-steps", type=int, default=1)
    parser.add_argument("--tts-dtype", default="auto", choices=["auto", "fp16", "bf16", "fp32"])
    parser.add_argument("--tts-engine", default="auto", choices=["auto", "reference", "finetuned", "piper", "builtin"])
    parser.add_argument("--tts-timeout-seconds", type=float, default=8.0)
    parser.add_argument("--no-tts-gpu-monitor", dest="tts_gpu_monitor", action="store_false")
    parser.add_argument("--tts-gpu-monitor-interval", type=float, default=0.5)
    parser.add_argument("--show-tts-logs", action="store_true")
    parser.add_argument("--no-tts", action="store_true")
    parser.add_argument("--no-playback", action="store_true")
    parser.add_argument("--list-devices", action="store_true")
    parser.add_argument("--input-device", default=None, help="Optional sounddevice input device id or name.")
    parser.add_argument("--input-latency", default="low", choices=["low", "high"])
    parser.add_argument("--sample-rate", type=int, default=16_000)
    parser.add_argument("--block-ms", type=int, default=30)
    parser.add_argument("--silence-ms", type=int, default=450)
    parser.add_argument("--min-record-seconds", type=float, default=0.35)
    parser.add_argument("--max-record-seconds", type=float, default=10.0)
    parser.add_argument("--threshold-multiplier", type=float, default=2.0)
    parser.add_argument("--min-threshold", type=float, default=0.006)
    parser.add_argument("--end-threshold-ratio", type=float, default=0.50)
    parser.add_argument("--show-mic-levels", action="store_true")
    parser.add_argument("--vad-mode", default="silero", choices=["energy", "silero", "auto"])
    parser.add_argument("--silero-threshold", type=float, default=0.45)
    parser.add_argument("--settle-ms", type=int, default=100)
    parser.add_argument("--max-new-tokens", type=int, default=160)
    parser.add_argument("--llm-temperature", type=float, default=0.82)
    parser.add_argument("--llm-top-p", type=float, default=0.90)
    parser.add_argument("--history-limit", type=int, default=16)
    parser.add_argument("--lore-limit", type=int, default=6)
    parser.add_argument("--few-shot-limit", type=int, default=0)
    parser.add_argument("--quality-mode", default="fast", choices=["fast", "auto", "quality"])
    parser.add_argument("--allow-regeneration", action="store_true")
    parser.add_argument("--show-timings", action="store_true")
    parser.add_argument("--recordings-dir", type=Path, default=PROJECT_ROOT / "outputs" / "voice_chat" / "recordings")
    parser.add_argument("--tts-dir", type=Path, default=PROJECT_ROOT / "outputs" / "voice_chat" / "tts")
    parser.add_argument("--debug", action="store_true")
    return parser.parse_args()


def main() -> int:
    load_project_env(PROJECT_ROOT)
    args = parse_args()

    try:
        import sounddevice as sd
    except ModuleNotFoundError:
        print("sounddevice is not installed. Run: .\\.venv\\Scripts\\python.exe -m pip install -e \".[voice]\"")
        return 1

    if args.list_devices:
        print(sd.query_devices())
        return 0

    input_device = _parse_device(args.input_device)
    model_path = args.model_path or Path(os.environ.get("COLUMBINA_MODEL_PATH") or DEFAULT_MODEL_PATH)

    tts = None
    try:
        engine = ColumbinaEngine(model_path=model_path)
        transcriber = WhisperTranscriber(
            model_size=args.whisper_model,
            device=args.whisper_device,
            compute_type=args.whisper_compute_type,
            beam_size=args.whisper_beam_size,
            vad_filter=args.whisper_vad_filter,
        )
        listener = MicrophoneListener(
            sample_rate=args.sample_rate,
            block_ms=args.block_ms,
            silence_ms=args.silence_ms,
            min_record_seconds=args.min_record_seconds,
            max_record_seconds=args.max_record_seconds,
            threshold_multiplier=args.threshold_multiplier,
            min_threshold=args.min_threshold,
            end_threshold_ratio=args.end_threshold_ratio,
            input_device=input_device,
            show_mic_levels=args.show_mic_levels,
            vad_mode=args.vad_mode,
            silero_threshold=args.silero_threshold,
            input_latency=args.input_latency,
        )
        tts = (
            None
            if args.no_tts
            else TTSWorkerClient(
                device=args.tts_device,
                settings=_tts_settings(args),
                show_logs=args.show_tts_logs,
                engine=args.tts_engine,
                timeout_seconds=args.tts_timeout_seconds,
                dtype=args.tts_dtype,
            )
        )
        listener.calibrate()
    except (ColumbinaEngineError, RuntimeError, OSError) as exc:
        if tts is not None:
            tts.close()
        print(exc)
        return 1

    history: list[dict] = []
    turn = 0
    try:
        while True:
            turn += 1
            turn_started = time.perf_counter()
            recording_path = args.recordings_dir / f"turn_{turn:04d}.wav"
            recording = listener.listen_once(recording_path)
            if recording.duration_seconds < args.min_record_seconds:
                print("Too short; listening again.")
                continue

            asr_started = time.perf_counter()
            user_text = transcriber.transcribe(recording.path)
            asr_seconds = time.perf_counter() - asr_started
            if not user_text:
                print("I did not catch words there.")
                continue
            print(f"You: {user_text}")
            if _should_exit(user_text):
                print("Voice chat stopped.")
                break

            llm_started = time.perf_counter()
            generation_overrides = _voice_generation_overrides(args)
            result = engine.generate(
                user_text,
                history=history,
                debug=args.debug or args.show_timings,
                generation_overrides=generation_overrides,
            )
            llm_seconds = time.perf_counter() - llm_started
            reply = result.text if args.debug or args.show_timings else result
            print(f"Columbina: {reply}")
            history.extend(
                [
                    {"role": "user", "content": user_text},
                    {"role": "assistant", "content": reply},
                ]
            )

            if tts is not None:
                output = args.tts_dir / f"turn_{turn:04d}.wav"
                try:
                    tts_started = time.perf_counter()
                    spoken = tts.synthesize(reply, output)
                    tts_seconds = getattr(tts, "last_elapsed_seconds", time.perf_counter() - tts_started)
                    playback_started = time.perf_counter()
                    if not args.no_playback:
                        play_wav(spoken)
                        time.sleep(max(0, args.settle_ms) / 1000)
                    playback_seconds = time.perf_counter() - playback_started
                except RuntimeError as exc:
                    print(exc)
                    tts_seconds = 0.0
                    playback_seconds = 0.0
            else:
                tts_seconds = 0.0
                playback_seconds = 0.0
            if args.show_timings:
                total = time.perf_counter() - turn_started
                prompt_tokens = getattr(result, "estimated_prompt_tokens", None)
                quality_mode = getattr(result, "selected_quality_mode", None)
                prompt_part = f", prompt_tokens~{prompt_tokens}" if prompt_tokens is not None else ""
                quality_part = f", quality={quality_mode}" if quality_mode else ""
                print(
                    "Timing: "
                    f"vad_wait={recording.pre_speech_wait_seconds:.2f}s, "
                    f"speech={recording.speech_duration_seconds:.2f}s, "
                    f"end_silence={recording.end_silence_seconds:.2f}s, "
                    f"recorded={recording.duration_seconds:.2f}s, "
                    f"asr={asr_seconds:.2f}s, "
                    f"llm={llm_seconds:.2f}s, "
                    f"tts={tts_seconds:.2f}s, "
                    f"playback={playback_seconds:.2f}s, "
                    f"total={total:.2f}s"
                    f"{prompt_part}"
                    f"{quality_part}"
                )
    except KeyboardInterrupt:
        print("\nVoice chat stopped.")
    finally:
        if tts is not None:
            tts.close()
    return 0


def _parse_device(value: str | None) -> int | str | None:
    if value is None or not str(value).strip():
        return None
    value = str(value).strip()
    return int(value) if value.isdigit() else value


def _best_input_device(sd, avoid_hostapis: set[str] | None = None) -> int | str | None:
    devices = sd.query_devices()
    hostapis = sd.query_hostapis()
    avoid_hostapis = avoid_hostapis or set()
    preferred_apis = ["Windows WASAPI", "MME", "Windows DirectSound", "Windows WDM-KS"]

    for api_name in preferred_apis:
        if api_name in avoid_hostapis:
            continue
        for index, device in enumerate(devices):
            hostapi = hostapis[int(device["hostapi"])]["name"]
            if hostapi != api_name or int(device["max_input_channels"]) <= 0:
                continue
            name = str(device["name"]).lower()
            if "mapper" in name or "primary sound capture" in name:
                continue
            print(f"Using input device {index}: {device['name']}, {hostapi}")
            return index

    for index, device in enumerate(devices):
        if int(device["max_input_channels"]) > 0:
            hostapi = hostapis[int(device["hostapi"])]["name"]
            if hostapi in avoid_hostapis:
                continue
            print(f"Using input device {index}: {device['name']}, {hostapi}")
            return index

    return None


def _device_hostapi_name(sd, input_device: int | str | None) -> str | None:
    try:
        device = sd.query_devices(input_device, "input")
        hostapi = sd.query_hostapis()[int(device["hostapi"])]
        return str(hostapi["name"])
    except Exception:
        return None


def _is_recoverable_audio_error(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    return any(
        marker in text
        for marker in [
            "audclnt_e_device_invalidated",
            "device invalidated",
            "unanticipated host error",
            "paerrorcode -9999",
            "mme error 6",
            "no driver installed",
        ]
    )


def _resolve_input_sample_rate(sd, input_device: int | str | None, requested: int) -> int:
    try:
        sd.check_input_settings(
            device=input_device,
            channels=1,
            dtype="float32",
            samplerate=requested,
        )
        return requested
    except Exception:
        pass

    try:
        device = sd.query_devices(input_device, "input")
        native = int(float(device.get("default_samplerate") or 48_000))
    except Exception:
        native = 48_000

    try:
        sd.check_input_settings(
            device=input_device,
            channels=1,
            dtype="float32",
            samplerate=native,
        )
        if native != requested:
            print(f"Using input sample rate {native} Hz instead of {requested} Hz.")
        return native
    except Exception:
        return requested


def _should_exit(text: str) -> bool:
    normalized = " ".join(text.lower().strip(" .!?").split())
    return normalized in EXIT_PHRASES


def _unexpected_keyword_from_type_error(exc: TypeError) -> str | None:
    message = str(exc)
    match = re.search(r"unexpected keyword argument '([^']+)'", message)
    if match:
        return match.group(1)
    match = re.search(r'got an unexpected keyword argument "([^"]+)"', message)
    if match:
        return match.group(1)
    return None


def _voice_generation_overrides(args: argparse.Namespace) -> dict:
    quality_mode = args.quality_mode
    return {
        "max_new_tokens": args.max_new_tokens,
        "temperature": args.llm_temperature,
        "top_p": args.llm_top_p,
        "history_message_limit": args.history_limit,
        "lore_entry_limit": args.lore_limit,
        "few_shot_limit": args.few_shot_limit,
        "quality_mode": quality_mode,
        "automatic_quality_selection": quality_mode == "auto",
        "maximum_regenerations": 1 if args.allow_regeneration else 0,
    }


def _tts_settings(args: argparse.Namespace) -> dict:
    return {
        "temperature": args.tts_temperature,
        "top_p": args.tts_top_p,
        "top_k": args.tts_top_k,
        "repetition_penalty": args.tts_repetition_penalty,
        "cfm_steps": args.tts_cfm_steps,
        "gpu_monitor": args.tts_gpu_monitor,
        "gpu_monitor_interval_seconds": args.tts_gpu_monitor_interval,
    }


def _rms(audio) -> float:
    if len(audio) == 0:
        return 0.0
    return float(math.sqrt(float((audio * audio).mean())))


def _trim_trailing_silence(audio, sample_rate: int, *, threshold: float):
    if len(audio) == 0:
        return audio
    frame = max(1, int(sample_rate * 0.02))
    last = len(audio)
    for start in range(len(audio) - frame, 0, -frame):
        if _rms(audio[start : start + frame]) >= threshold:
            last = min(len(audio), start + frame * 3)
            break
    return audio[:last]


def _write_wav(path: Path, audio, sample_rate: int) -> None:
    import numpy as np

    pcm = np.clip(audio, -1.0, 1.0)
    pcm = (pcm * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())


def play_wav(path: Path) -> None:
    if sys.platform.startswith("win"):
        import winsound

        path = Path(path).resolve()
        if not path.is_file() or path.stat().st_size <= 44:
            raise RuntimeError(f"Playback WAV is missing or empty: {path}")
        try:
            with wave.open(str(path), "rb") as handle:
                if handle.getnchannels() < 1 or handle.getnframes() < 1:
                    raise RuntimeError(f"Playback WAV contains no audio frames: {path}")
        except wave.Error as exc:
            raise RuntimeError(f"Playback WAV is invalid: {path}") from exc
        flags = winsound.SND_FILENAME | winsound.SND_SYNC
        try:
            winsound.PlaySound(str(path), flags)
        except RuntimeError:
            # Reset a stale Windows sound request and retry the complete WAV once.
            winsound.PlaySound(None, 0)
            winsound.PlaySound(str(path), flags)
        return
    print(f"Playback file: {path}")


if __name__ == "__main__":
    raise SystemExit(main())
