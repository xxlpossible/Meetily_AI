import importlib.util
import math
import os
import struct
import subprocess
import sys
import tempfile
import types
import unittest
import wave
from pathlib import Path
from unittest.mock import patch


SAMPLE_RATE = 16000
AUDIO_SERVICE_PATH = Path(__file__).parents[1] / "services" / "audio_service.py"


def _load_audio_service():
    saved_services = sys.modules.get("services")
    saved_meeting_service = sys.modules.get("services.meeting_service")
    services_package = types.ModuleType("services")
    services_package.__path__ = []
    meeting_service_stub = types.ModuleType("services.meeting_service")
    meeting_service_stub.AUDIO_DIR = ""
    sys.modules["services"] = services_package
    sys.modules["services.meeting_service"] = meeting_service_stub
    try:
        spec = importlib.util.spec_from_file_location(
            "audio_service_timeline_test", AUDIO_SERVICE_PATH
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        if saved_services is None:
            sys.modules.pop("services", None)
        else:
            sys.modules["services"] = saved_services
        if saved_meeting_service is None:
            sys.modules.pop("services.meeting_service", None)
        else:
            sys.modules["services.meeting_service"] = saved_meeting_service


audio_service = _load_audio_service()


def _tone(duration: float, amplitude: int = 12000) -> bytes:
    return b"".join(
        struct.pack(
            "<h",
            round(amplitude * math.sin(2 * math.pi * 440 * index / SAMPLE_RATE)),
        )
        for index in range(round(SAMPLE_RATE * duration))
    )


def _silence(duration: float) -> bytes:
    return b"\x00\x00" * round(SAMPLE_RATE * duration)


def _window_rms(samples: tuple[int, ...], start: float, end: float) -> float:
    window = samples[round(start * SAMPLE_RATE):round(end * SAMPLE_RATE)]
    return math.sqrt(sum(sample * sample for sample in window) / len(window))


class AudioMergeTimelineTests(unittest.TestCase):
    def test_single_valid_track_keeps_its_meeting_join_offset(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            pcm_path = os.path.join(temp_dir, "late-participant.pcm")
            with open(pcm_path, "wb") as pcm_file:
                pcm_file.write(_tone(0.25))

            with patch.object(audio_service, "AUDIO_DIR", temp_dir):
                merged_path = audio_service.merge([
                    {
                        "user_id": 1,
                        "audio_file_path": pcm_path,
                        "join_offset_seconds": 0.5,
                    }
                ])

            decoded_path = os.path.join(temp_dir, "decoded.wav")
            subprocess.run(
                [
                    "ffmpeg", "-y", "-loglevel", "error", "-i", merged_path,
                    "-ac", "1", "-ar", str(SAMPLE_RATE), decoded_path,
                ],
                check=True,
            )
            with wave.open(decoded_path, "rb") as wav_file:
                frames = wav_file.readframes(wav_file.getnframes())
            samples = struct.unpack(f"<{len(frames) // 2}h", frames)

            self.assertLess(_window_rms(samples, 0.10, 0.30), 500)
            self.assertGreater(_window_rms(samples, 0.55, 0.70), 1000)

    def test_multi_track_mix_preserves_a_gap_between_speech_segments(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            host_path = os.path.join(temp_dir, "host.pcm")
            guest_path = os.path.join(temp_dir, "guest.pcm")
            with open(host_path, "wb") as host_file:
                host_file.write(_silence(1.5))
            with open(guest_path, "wb") as guest_file:
                guest_file.write(_tone(0.25))
                guest_file.write(_silence(0.75))
                guest_file.write(_tone(0.25))

            with patch.object(audio_service, "AUDIO_DIR", temp_dir):
                merged_path = audio_service.merge([
                    {
                        "user_id": 1,
                        "audio_file_path": host_path,
                        "join_offset_seconds": 0.0,
                    },
                    {
                        "user_id": 2,
                        "audio_file_path": guest_path,
                        "join_offset_seconds": 0.0,
                    },
                ])

            decoded_path = os.path.join(temp_dir, "decoded.wav")
            subprocess.run(
                [
                    "ffmpeg", "-y", "-loglevel", "error", "-i", merged_path,
                    "-ac", "1", "-ar", str(SAMPLE_RATE), decoded_path,
                ],
                check=True,
            )
            with wave.open(decoded_path, "rb") as wav_file:
                frames = wav_file.readframes(wav_file.getnframes())
            samples = struct.unpack(f"<{len(frames) // 2}h", frames)

            self.assertLess(_window_rms(samples, 0.30, 0.45), 500)
            self.assertGreater(_window_rms(samples, 1.05, 1.20), 1000)


if __name__ == "__main__":
    unittest.main()
