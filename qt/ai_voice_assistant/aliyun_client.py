from __future__ import annotations

import json
from http import HTTPStatus
from pathlib import Path
from typing import Any

import dashscope
from dashscope.audio.asr import Recognition
from dashscope.audio.tts_v2 import SpeechSynthesizer
from openai import OpenAI

from config import Settings


class AliyunVoiceAssistant:
    def __init__(self, settings: Settings):
        if not settings.dashscope_api_key:
            raise ValueError("请先在 .env 中填写 DASHSCOPE_API_KEY")

        self.settings = settings
        dashscope.api_key = settings.dashscope_api_key
        self.chat_client = OpenAI(
            api_key=settings.dashscope_api_key,
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        )
        self.messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": (
                    "你是一个运行在树莓派上的中文 AI 语音助手。"
                    "回答要自然、简洁、适合朗读。"
                ),
            }
        ]

    def chat(self, user_text: str) -> str:
        self.messages.append({"role": "user", "content": user_text})
        response = self.chat_client.chat.completions.create(
            model=self.settings.qwen_model,
            messages=self.messages,
            temperature=0.7,
        )
        answer = response.choices[0].message.content or ""
        self.messages.append({"role": "assistant", "content": answer})
        return answer.strip()

    def transcribe(self, wav_path: Path) -> str:
        recognition = Recognition(
            model=self.settings.asr_model,
            format="wav",
            sample_rate=self.settings.audio_sample_rate,
            language_hints=["zh", "en"],
            callback=None,
        )
        result = recognition.call(str(wav_path))
        if hasattr(result, "status_code") and result.status_code != HTTPStatus.OK:
            message = getattr(result, "message", "") or getattr(result, "error_message", "")
            raise RuntimeError(f"语音识别失败：{message or result}")
        return _extract_transcript(result)

    def synthesize(self, text: str, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        synthesizer = SpeechSynthesizer(
            model=self.settings.tts_model,
            voice=self.settings.tts_voice,
        )
        audio = synthesizer.call(text)
        if not audio:
            raise RuntimeError("TTS 未返回音频数据")
        output_path.write_bytes(audio)
        return output_path


def _extract_transcript(result: Any) -> str:
    if result is None:
        return ""

    if isinstance(result, str):
        try:
            result = json.loads(result)
        except json.JSONDecodeError:
            return result.strip()

    if hasattr(result, "get_sentence"):
        sentence = result.get_sentence()
        if isinstance(sentence, dict):
            return str(sentence.get("text", "")).strip()
        return str(sentence or "").strip()

    if isinstance(result, dict):
        candidates = [
            result.get("text"),
            result.get("sentence", {}).get("text") if isinstance(result.get("sentence"), dict) else None,
            result.get("output", {}).get("text") if isinstance(result.get("output"), dict) else None,
        ]
        for candidate in candidates:
            if candidate:
                return str(candidate).strip()

        output = result.get("output")
        if isinstance(output, dict):
            sentences = output.get("sentences")
            if isinstance(sentences, list):
                return "".join(str(item.get("text", "")) for item in sentences if isinstance(item, dict)).strip()

    return str(result).strip()
