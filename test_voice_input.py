# -*- coding: utf-8 -*-
"""
Microphone, recording, and speech recognition test for the Raspberry Pi UI.

Recommended checks:
  python3 test_voice_input.py --arecord-device plughw:2,0 --seconds 5 --skip-pyaudio
  python3 test_voice_input.py --list

Offline ASR:
  pip3 install vosk
  export AQUA_VOSK_MODEL_PATH=/home/rasp666/aquaponics-system/models/vosk-model-small-cn-0.22
  python3 test_voice_input.py --engine vosk --arecord-device plughw:2,0 --skip-pyaudio
"""

import argparse
import audioop
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave

try:
    import speech_recognition as sr
except Exception as exc:
    sr = None
    SR_IMPORT_ERROR = exc
else:
    SR_IMPORT_ERROR = None

try:
    import dashscope
    from dashscope.audio.asr import Recognition
except Exception as exc:
    dashscope = None
    Recognition = None
    DASHSCOPE_IMPORT_ERROR = exc
else:
    DASHSCOPE_IMPORT_ERROR = None

vosk = None
VOSK_IMPORT_ERROR = None


VOSK_MODEL_CANDIDATES = [
    "vosk-model-small-cn-0.22",
    "models/vosk-model-small-cn-0.22",
    "model/vosk-model-small-cn-0.22",
    "vosk-model-cn-0.22",
    "models/vosk-model-cn-0.22",
]


def print_step(text):
    print("\n== " + text)


def list_speech_recognition_mics():
    if sr is None:
        print(f"speech_recognition import failed: {type(SR_IMPORT_ERROR).__name__}: {SR_IMPORT_ERROR}")
        return []
    try:
        names = sr.Microphone.list_microphone_names()
    except Exception as exc:
        print(f"Cannot list PyAudio microphones: {type(exc).__name__}: {exc}")
        return []
    print("PyAudio microphone list:")
    for idx, name in enumerate(names):
        print(f"  [{idx}] {name}")
    return names


def list_arecord_devices():
    if not shutil.which("arecord"):
        print("arecord not found.")
        return []
    try:
        out = subprocess.check_output(["arecord", "-l"], stderr=subprocess.STDOUT, text=True)
    except Exception as exc:
        print(f"arecord -l failed: {type(exc).__name__}: {exc}")
        return []
    print("arecord capture devices:")
    print(out.strip() or "  no output")
    matches = re.findall(r"card\s+(\d+):\s+(.+?),\s+device\s+(\d+):", out)
    devices = [f"plughw:{card},{dev}" for card, _name, dev in matches]
    if devices:
        print("Suggested ALSA device names:")
        for dev in devices:
            print(f"  {dev}")
    return devices


def pick_microphone_index(names):
    preferred = ("USB2.0 Device", "USB PnP Sound Device", "USB", "Audio")
    for keyword in preferred:
        for idx, name in enumerate(names):
            if keyword.lower() in name.lower() and "hdmi" not in name.lower():
                return idx
    return None


def pick_arecord_device(devices):
    env_dev = os.getenv("AQUA_MIC_DEVICE", "").strip()
    if env_dev and env_dev in devices:
        return env_dev
    return devices[0] if devices else ""


def find_vosk_model_path():
    env_path = os.getenv("AQUA_VOSK_MODEL_PATH", "").strip()
    if env_path and os.path.isdir(env_path):
        return env_path
    base = os.path.dirname(os.path.abspath(__file__))
    for rel in VOSK_MODEL_CANDIDATES:
        path = os.path.join(base, rel)
        if os.path.isdir(path):
            return path
    return None


def recognize_vosk_wav(wav_path):
    global vosk, VOSK_IMPORT_ERROR
    if vosk is None and VOSK_IMPORT_ERROR is None:
        try:
            import vosk as vosk_module
            vosk_module.SetLogLevel(-1)
            vosk = vosk_module
        except BaseException as exc:
            VOSK_IMPORT_ERROR = exc
            print(f"Vosk unavailable: {type(exc).__name__}: {exc}")
            return None
    if vosk is None:
        print(f"Vosk unavailable: {type(VOSK_IMPORT_ERROR).__name__}: {VOSK_IMPORT_ERROR}")
        return None
    model_path = find_vosk_model_path()
    if not model_path:
        print("Vosk model not found. Set AQUA_VOSK_MODEL_PATH or put the model under ./models/.")
        return None
    print(f"Using Vosk model: {model_path}")
    model = vosk.Model(model_path)
    with wave.open(wav_path, "rb") as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            print("Vosk expects mono 16-bit wav.")
            return None
        rec = vosk.KaldiRecognizer(model, wf.getframerate())
        rec.SetWords(False)
        while True:
            data = wf.readframes(4000)
            if not data:
                break
            rec.AcceptWaveform(data)
        result = json.loads(rec.FinalResult() or "{}")
    text = str(result.get("text", "")).replace(" ", "").strip()
    if text:
        print(f"Vosk result: {text}")
    else:
        print("Vosk did not recognize speech.")
    return text or None


def recognize_google_audio(recognizer, audio, language):
    if sr is None:
        print(f"speech_recognition unavailable: {SR_IMPORT_ERROR}")
        return None
    if shutil.which("flac") is None:
        print("flac not found. Install with: sudo apt install -y flac")
        return None
    try:
        text = recognizer.recognize_google(audio, language=language)
        print(f"Google result: {text}")
        return text
    except sr.UnknownValueError:
        print("Google ASR could not understand the audio.")
    except sr.RequestError as exc:
        print(f"Google ASR request failed: {exc}")
    except Exception as exc:
        print(f"Google ASR error: {type(exc).__name__}: {exc}")
    return None


def dashscope_api_key():
    return (
        os.getenv("DASHSCOPE_API_KEY", "").strip()
        or os.getenv("AQUA_LLM_API_KEY", "").strip().strip('"')
        or os.getenv("QWEN_API_KEY", "").strip().strip('"')
    )


def recognize_aliyun_wav(wav_path):
    if dashscope is None or Recognition is None:
        print(f"DashScope unavailable: {type(DASHSCOPE_IMPORT_ERROR).__name__}: {DASHSCOPE_IMPORT_ERROR}")
        return None
    api_key = dashscope_api_key()
    if not api_key:
        print("DashScope API key not found. Set DASHSCOPE_API_KEY or AQUA_LLM_API_KEY.")
        return None
    dashscope.api_key = api_key
    model = os.getenv("AQUA_ASR_MODEL", "paraformer-realtime-v2").strip()
    try:
        print(f"Using Alibaba ASR model: {model}")
        rec = Recognition(model=model, format="wav", sample_rate=16000)
        result = rec.call(wav_path)
        sentence = getattr(result, "get_sentence", lambda: None)()
        if sentence and isinstance(sentence, dict) and sentence.get("text"):
            text = str(sentence["text"]).strip()
            print(f"Alibaba ASR result: {text}")
            return text
        output = getattr(result, "output", None)
        if isinstance(output, dict):
            if output.get("text"):
                text = str(output["text"]).strip()
                print(f"Alibaba ASR result: {text}")
                return text
            sentences = output.get("sentences")
            if isinstance(sentences, list):
                text = "".join(str(item.get("text", "")) for item in sentences if isinstance(item, dict)).strip()
                if text:
                    print(f"Alibaba ASR result: {text}")
                    return text
        print(f"Alibaba ASR returned no text: {result}")
    except Exception as exc:
        print(f"Alibaba ASR failed: {type(exc).__name__}: {exc}")
    return None


def recognize_recording(wav_path, engine, language):
    engine = engine.lower()
    if engine in {"auto", "aliyun", "dashscope"}:
        text = recognize_aliyun_wav(wav_path)
        if text or engine in {"aliyun", "dashscope"}:
            return text
    if engine in {"auto", "vosk"}:
        text = recognize_vosk_wav(wav_path)
        if text or engine == "vosk":
            return text
    if engine == "google":
        if sr is None:
            print(f"Cannot use Google ASR: speech_recognition unavailable: {SR_IMPORT_ERROR}")
            return None
        recognizer = sr.Recognizer()
        with sr.AudioFile(wav_path) as source:
            audio = recognizer.record(source)
        return recognize_google_audio(recognizer, audio, language)
    if sr is None:
        print(f"Cannot use Google ASR: speech_recognition unavailable: {SR_IMPORT_ERROR}")
    return None


def test_with_microphone(mic_index, seconds, engine, language):
    if sr is None:
        print(f"Skip PyAudio test: speech_recognition unavailable: {SR_IMPORT_ERROR}")
        return False

    recognizer = sr.Recognizer()
    fd, wav_path = tempfile.mkstemp(prefix="aqua_mic_pyaudio_", suffix=".wav")
    os.close(fd)
    try:
        kwargs = {"device_index": mic_index} if mic_index is not None else {}
        with sr.Microphone(**kwargs) as source:
            print(f"Using PyAudio microphone index={mic_index if mic_index is not None else 'default'}")
            print("Calibrating ambient noise...")
            recognizer.adjust_for_ambient_noise(source, duration=0.6)
            print(f"Energy threshold: {recognizer.energy_threshold:.1f}")
            print(f"Speak now. Recording {seconds} seconds.")
            chunks = []
            max_chunks = int((seconds * source.SAMPLE_RATE) / source.CHUNK)
            peak_rms = 0
            for _ in range(max_chunks):
                buf = source.stream.read(source.CHUNK)
                chunks.append(buf)
                rms = audioop.rms(buf, source.SAMPLE_WIDTH)
                peak_rms = max(peak_rms, rms)
                bar = min(40, int(rms / 80))
                sys.stdout.write("\rLevel: " + "#" * bar + " " * (40 - bar) + f" RMS={rms:5d}")
                sys.stdout.flush()
            print(f"\nPeak RMS: {peak_rms}")
            if peak_rms < 120:
                print("Audio is very quiet. Prefer arecord on this Raspberry Pi.")
            audio = sr.AudioData(b"".join(chunks), source.SAMPLE_RATE, source.SAMPLE_WIDTH)
            with open(wav_path, "wb") as f:
                f.write(audio.get_wav_data(convert_rate=16000, convert_width=2))
        return bool(recognize_recording(wav_path, engine, language))
    except Exception as exc:
        print(f"PyAudio test failed: {type(exc).__name__}: {exc}")
        return False
    finally:
        try:
            os.remove(wav_path)
        except Exception:
            pass


def wav_peak_rms(path):
    with wave.open(path, "rb") as wf:
        sample_width = wf.getsampwidth()
        peak = 0
        while True:
            data = wf.readframes(2048)
            if not data:
                break
            peak = max(peak, audioop.rms(data, sample_width))
    return peak


def test_with_arecord(device, seconds, engine, language):
    if not shutil.which("arecord"):
        print("Skip arecord test: arecord is not installed.")
        return False

    fd, wav_path = tempfile.mkstemp(prefix="aqua_mic_arecord_", suffix=".wav")
    os.close(fd)
    try:
        cmd = ["arecord", "-q"]
        devices = list_arecord_devices()
        if device and device not in devices:
            print(f"Requested device {device} is not in current arecord list; using auto/default.")
            device = devices[0] if devices else ""
        if device:
            cmd.extend(["-D", device])
        cmd.extend(["-d", str(seconds), "-f", "S16_LE", "-r", "16000", "-c", "1", wav_path])
        print("Running: " + " ".join(cmd))
        print(f"Speak now. Recording {seconds} seconds.")
        subprocess.run(cmd, check=True, timeout=seconds + 3)
        peak = wav_peak_rms(wav_path)
        print(f"Recorded wav: {wav_path}")
        print(f"Peak RMS: {peak}")
        if peak < 120:
            print("Audio is very quiet. Check ALSA input device, gain, or microphone distance.")
        return bool(recognize_recording(wav_path, engine, language))
    except Exception as exc:
        print(f"arecord test failed: {type(exc).__name__}: {exc}")
        return False
    finally:
        try:
            os.remove(wav_path)
        except Exception:
            pass


def main():
    parser = argparse.ArgumentParser(description="Test microphone recording and speech recognition")
    parser.add_argument("--list", action="store_true", help="List microphone devices only")
    parser.add_argument("--mic-index", type=int, default=None, help="PyAudio microphone index")
    parser.add_argument("--arecord-device", default="", help="ALSA device, for example plughw:2,0")
    parser.add_argument("--seconds", type=int, default=5, help="Recording seconds")
    parser.add_argument("--language", default="zh-CN", help="Google ASR language, default zh-CN")
    parser.add_argument("--engine", default=os.getenv("AQUA_ASR_ENGINE", "aliyun"), choices=["auto", "aliyun", "dashscope", "vosk", "google"], help="ASR engine")
    parser.add_argument("--skip-pyaudio", action="store_true", help="Skip PyAudio recording test")
    parser.add_argument("--skip-arecord", action="store_true", help="Skip arecord fallback test")
    args = parser.parse_args()

    print_step("Environment")
    print(f"Python: {sys.version.split()[0]}")
    print(f"speech_recognition: {'ok' if sr is not None else 'missing'}")
    print(f"flac: {'ok' if shutil.which('flac') else 'missing'}")
    print(f"dashscope: {'ok' if dashscope is not None else 'missing'}")
    print("vosk: lazy")
    model_path = find_vosk_model_path()
    print(f"Vosk model: {model_path if model_path else 'not found'}")
    if sr is None:
        print(f"speech_recognition import error: {SR_IMPORT_ERROR}")
    if vosk is None:
        print("Offline ASR install: python3 -m pip install --break-system-packages vosk")
    if dashscope is None:
        print("Alibaba ASR install: python3 -m pip install --break-system-packages dashscope")

    print_step("Devices")
    names = [] if args.skip_pyaudio else list_speech_recognition_mics()
    arecord_devices = list_arecord_devices()
    if args.list:
        return 0

    mic_index = args.mic_index
    if mic_index is None:
        env_idx = os.getenv("AQUA_MIC_INDEX", "").strip()
        mic_index = int(env_idx) if env_idx.isdigit() else pick_microphone_index(names)
    arecord_device = args.arecord_device.strip() or pick_arecord_device(arecord_devices)

    ok = False
    if not args.skip_pyaudio:
        print_step("PyAudio Recording")
        ok = test_with_microphone(mic_index, args.seconds, args.engine, args.language) or ok
    if not args.skip_arecord:
        print_step("arecord Recording")
        ok = test_with_arecord(arecord_device, args.seconds, args.engine, args.language) or ok

    print_step("Result")
    if ok:
        print("Recording and speech recognition succeeded.")
        return 0
    print("Test did not succeed. Check current arecord device, dashscope install, and Aliyun API key/network.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
