from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


load_dotenv()


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _optional_int(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    return int(raw)


@dataclass(frozen=True)
class Settings:
    dashscope_api_key: str
    qwen_model: str = "qwen-plus"
    asr_model: str = "paraformer-realtime-v2"
    tts_model: str = "cosyvoice-v2"
    tts_voice: str = "longxiaochun_v2"
    enable_tts: bool = True
    audio_input_device: int | None = None
    audio_sample_rate: int = 16000


def load_settings() -> Settings:
    return Settings(
        dashscope_api_key=os.getenv("DASHSCOPE_API_KEY", "").strip(),
        qwen_model=os.getenv("QWEN_MODEL", "qwen-plus").strip(),
        asr_model=os.getenv("ASR_MODEL", "paraformer-realtime-v2").strip(),
        tts_model=os.getenv("TTS_MODEL", "cosyvoice-v2").strip(),
        tts_voice=os.getenv("TTS_VOICE", "longxiaochun_v2").strip(),
        enable_tts=_bool_env("ENABLE_TTS", True),
        audio_input_device=_optional_int("AUDIO_INPUT_DEVICE"),
        audio_sample_rate=int(os.getenv("AUDIO_SAMPLE_RATE", "16000")),
    )
