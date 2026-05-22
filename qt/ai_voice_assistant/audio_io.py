from __future__ import annotations

from pathlib import Path
from threading import Event

import numpy as np
import sounddevice as sd
import soundfile as sf


def record_until_stopped(
    output_path: Path,
    stop_event: Event,
    sample_rate: int = 16000,
    device: int | None = None,
) -> Path:
    """Record mono PCM audio until stop_event is set."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    frames: list[np.ndarray] = []

    def callback(indata, frames_count, time_info, status):
        if status:
            # sounddevice status is informational; keep recording.
            pass
        frames.append(indata.copy())

    with sd.InputStream(
        samplerate=sample_rate,
        channels=1,
        dtype="float32",
        device=device,
        callback=callback,
    ):
        stop_event.wait()

    if frames:
        audio = np.concatenate(frames, axis=0)
    else:
        audio = np.zeros((1, 1), dtype=np.float32)

    sf.write(output_path, audio, sample_rate, subtype="PCM_16")
    return output_path
