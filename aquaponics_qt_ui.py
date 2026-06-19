# -*- coding: utf-8 -*-
import argparse
import base64
import glob
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime
from urllib.parse import parse_qs, urlparse

os.environ.setdefault("QT_IM_MODULE", "ibus")
os.environ.setdefault("GTK_IM_MODULE", "ibus")
os.environ.setdefault("XMODIFIERS", "@im=ibus")

try:
    import audioop
except Exception:
    audioop = None

import minimalmodbus
import serial
try:
    import RPi.GPIO as GPIO
except Exception:
    GPIO = None
try:
    import lgpio
except Exception:
    lgpio = None
from PyQt5.QtCore import QEvent, QObject, QPointF, QProcess, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QInputDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QScroller,
    QScrollerProperties,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
try:
    import psutil
except Exception:
    psutil = None
try:
    import requests
except Exception:
    requests = None
try:
    import speech_recognition as sr
except Exception as exc:
    sr = None
    SR_IMPORT_ERROR = exc
else:
    SR_IMPORT_ERROR = None
try:
    import dashscope
    from dashscope.audio.asr import Recognition, RecognitionCallback
except Exception as exc:
    dashscope = None
    Recognition = None
    RecognitionCallback = object
    DASHSCOPE_IMPORT_ERROR = exc
else:
    DASHSCOPE_IMPORT_ERROR = None
vosk = None
VOSK_IMPORT_ERROR = None
try:
    import cv2
except Exception:
    cv2 = None


def load_project_env():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip()
                if value and value[0] not in {"'", '"'}:
                    value = value.split(" #", 1)[0].strip()
                value = value.strip("'\"")
                if key and key not in os.environ:
                    os.environ[key] = value
    except Exception:
        pass


load_project_env()


# Device configuration
LEVEL_PORT = os.getenv("AQUA_LEVEL_PORT", "").strip()
TEMP_PORT = os.getenv("AQUA_TEMP_PORT", "").strip()
RELAY_PORT = os.getenv("AQUA_RELAY_PORT", "/dev/ttyAMA5").strip()

LEVEL_ADDR = 1
TEMP_ADDR = 1
RELAY_ADDR = 1

FLOW_PIN = 23
RELAY_CHANNEL_MIN = 1
RELAY_CHANNEL_MAX = 8
RELAY_ACTIVE_HIGH = False
# True means relay COM is wired to NC contact.
# In this case, user-level ON/OFF semantics are inverted at contact side.
RELAY_CONTACT_NC = True
PUMP_RELAY_CHANNEL = int(os.getenv("AQUA_PUMP_RELAY_CHANNEL", "1"))
AERATOR_RELAY_CHANNEL = int(os.getenv("AQUA_AERATOR_RELAY_CHANNEL", "2"))
LIGHT_RELAY_CHANNELS = [
    int(ch)
    for ch in os.getenv("AQUA_LIGHT_RELAY_CHANNELS", "3,4,5").replace(";", ",").split(",")
    if ch.strip().isdigit()
]
MIN_PUMP_LEVEL = float(os.getenv("AQUA_MIN_PUMP_LEVEL", "0.30"))
FLOW_PULSES_PER_LPM = 6.6
FLOW_DEBOUNCE_SEC = 0.0005
FLOW_EDGE = os.getenv("AQUA_FLOW_EDGE", "rising").strip().lower()
FLOW_PULL_UP = os.getenv("AQUA_FLOW_PULL_UP", "1").strip().lower() not in {"0", "false", "no", "off"}
FLOW_METHOD = os.getenv("AQUA_FLOW_METHOD", "poll").strip().lower()
FLOW_POLL_INTERVAL_SEC = float(os.getenv("AQUA_FLOW_POLL_INTERVAL_SEC", "0.002"))
CAMERA_WIDTH = int(os.getenv("AQUA_CAMERA_WIDTH", "640"))
CAMERA_HEIGHT = int(os.getenv("AQUA_CAMERA_HEIGHT", "480"))
CAMERA_FPS = int(os.getenv("AQUA_CAMERA_FPS", "15"))
LOGO_CANDIDATES = [
    "logo.png",
    "assets/logo.png",
    "aquaponics_logo.png",
]
VOICE_WAKEUP_CANDIDATES = [
    "voice_wakeup.wav",
    "assets/voice_wakeup.wav",
    "voice_wakeup.mp3",
    "assets/voice_wakeup.mp3",
]
STARTUP_MUSIC_CANDIDATES = [
    "boot_music.wav",
    "boot_music.mp3",
    "boot_music.ogg",
    "boot.wav",
    "boot.mp3",
    "boot.ogg",
    "assets/boot_music.wav",
    "assets/boot_music.mp3",
    "assets/boot_music.ogg",
    "assets/boot.wav",
    "assets/boot.mp3",
    "assets/boot.ogg",
]
VOSK_MODEL_CANDIDATES = [
    "vosk-model-small-cn-0.22",
    "models/vosk-model-small-cn-0.22",
    "model/vosk-model-small-cn-0.22",
    "vosk-model-cn-0.22",
    "models/vosk-model-cn-0.22",
]
DEFAULT_QWEN_BASE_URL = "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
DEFAULT_QWEN_MODEL = "qwen3.6-plus"
UI_CONFIG_NAME = "ui_config.json"


def _dedupe_existing_ports(paths):
    seen = set()
    ports = []
    for path in paths:
        if not path or not os.path.exists(path):
            continue
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        ports.append(path)
    return ports


def list_modbus_ports(include_uart=False):
    ports = []
    ports.extend(sorted(glob.glob("/dev/serial/by-path/*")))
    ports.extend(sorted(glob.glob("/dev/serial/by-id/*")))
    ports.extend(sorted(glob.glob("/dev/ttyUSB*")))
    ports.extend(sorted(glob.glob("/dev/ttyACM*")))
    if include_uart:
        ports.extend(["/dev/serial0", "/dev/serial1"])
        ports.extend(sorted(glob.glob("/dev/ttyAMA*")))
        ports.extend(sorted(glob.glob("/dev/ttyS*")))
    return _dedupe_existing_ports(ports)


def _make_modbus_instrument(port, address, timeout=1.0):
    sensor = minimalmodbus.Instrument(port, address)
    sensor.mode = minimalmodbus.MODE_RTU
    sensor.serial.baudrate = 9600
    sensor.serial.bytesize = 8
    sensor.serial.parity = serial.PARITY_NONE
    sensor.serial.stopbits = 1
    sensor.serial.timeout = timeout
    sensor.debug = False
    sensor.clear_buffers_before_each_transaction = True
    sensor.close_port_after_each_call = True
    return sensor


def _close_modbus_port(device):
    try:
        device.serial.close()
    except Exception:
        pass


def _log_startup_audio(text):
    try:
        base = os.path.dirname(os.path.abspath(__file__))
        log_dir = os.path.join(base, "logs")
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "startup_audio.log"), "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now().strftime('%F %T')}] {text}\n")
    except Exception:
        pass


def _find_audio_file(candidates):
    base = os.path.dirname(os.path.abspath(__file__))
    for rel in candidates:
        path = os.path.join(base, rel)
        if os.path.exists(path):
            return path
    return None


def _preferred_audio_device():
    audio_device = os.getenv("AQUA_AUDIO_DEVICE", "").strip()
    if audio_device:
        return audio_device
    if not shutil.which("aplay"):
        return ""
    try:
        out = subprocess.check_output(["aplay", "-l"], stderr=subprocess.DEVNULL, text=True)
    except Exception:
        return ""
    matches = re.findall(r"card\s+(\d+):\s+(.+?),\s+device\s+(\d+):", out)
    for card, name, dev in matches:
        lname = name.lower()
        if "usb" in lname or "device" in lname or "audio" in lname:
            for control in ("Master", "Speaker", "PCM"):
                try:
                    subprocess.run(
                        ["amixer", "-c", card, "sset", control, "95%", "unmute"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=2,
                    )
                except Exception:
                    pass
            return f"plughw:{card},{dev}"
    if matches:
        card, _, dev = matches[0]
        return f"plughw:{card},{dev}"
    return ""


def _audio_play_commands(path, audio_device=""):
    ext = os.path.splitext(path)[1].lower()
    commands = []
    if ext == ".wav" and shutil.which("aplay"):
        if audio_device:
            commands.append(["aplay", "-D", audio_device, path])
        commands.append(["aplay", path])
    if shutil.which("mpg123"):
        commands.append(["mpg123", "-q", path])
        if audio_device:
            commands.append(["mpg123", "-q", "-o", "alsa", "-a", audio_device, path])
    if shutil.which("paplay"):
        commands.append(["paplay", path])
    if shutil.which("ffplay"):
        commands.append(["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", path])
    if shutil.which("cvlc"):
        commands.append(["cvlc", "--play-and-exit", path])
    return commands


def _pcm_rms(fragment, sample_width):
    if audioop is not None:
        return audioop.rms(fragment, sample_width)
    if not fragment or sample_width <= 0:
        return 0
    count = len(fragment) // sample_width
    if count <= 0:
        return 0
    total = 0
    for i in range(count):
        chunk = fragment[i * sample_width : (i + 1) * sample_width]
        value = int.from_bytes(chunk, byteorder="little", signed=True)
        total += value * value
    return int(math.sqrt(total / count))


def play_audio_file(path, timeout=8):
    if not path or not os.path.exists(path):
        return False
    audio_device = _preferred_audio_device()
    for cmd in _audio_play_commands(path, audio_device):
        try:
            result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
            if result.returncode == 0:
                return True
        except Exception:
            pass
    return False


def play_startup_music_async():
    if os.getenv("AQUA_BOOT_MUSIC_PLAYED", "").strip() == "1":
        return
    music_file = _find_audio_file(STARTUP_MUSIC_CANDIDATES)
    if not music_file:
        _log_startup_audio("boot music file not found.")
        return

    def worker():
        _log_startup_audio(f"startup music file: {music_file}")
        if play_audio_file(music_file, timeout=12):
            _log_startup_audio("startup music played.")
        else:
            _log_startup_audio("no available audio player or playback failed.")

    threading.Thread(target=worker, daemon=True).start()


def _read_level_from_port(port):
    sensor = _make_modbus_instrument(port, LEVEL_ADDR, timeout=0.45)
    try:
        raw = sensor.read_register(4, 0, 3, True)
        decimal = sensor.read_register(3, 0, 3, False)
        if decimal < 0 or decimal > 4:
            raise ValueError(f"invalid decimal={decimal}")
        return raw / (10 ** decimal)
    finally:
        _close_modbus_port(sensor)


def _read_temp_from_port(port):
    sensor = _make_modbus_instrument(port, TEMP_ADDR, timeout=0.45)
    try:
        return sensor.read_register(0, 1, 3, True)
    finally:
        _close_modbus_port(sensor)


def detect_level_port(candidates=None):
    if LEVEL_PORT and os.path.exists(LEVEL_PORT):
        return LEVEL_PORT, _read_level_from_port(LEVEL_PORT)
    candidates = candidates or list_modbus_ports()
    best = None
    for port in candidates:
        try:
            value = _read_level_from_port(port)
        except Exception:
            continue
        score = 10
        if 0 <= value <= 20:
            score += 20
        if best is None or score > best[0]:
            best = (score, port, value)
    if best is None:
        raise RuntimeError("未发现可读取的液位 Modbus USB 串口")
    return best[1], best[2]


def detect_temp_port(candidates=None, prefer_not=None):
    if TEMP_PORT and os.path.exists(TEMP_PORT):
        return TEMP_PORT, _read_temp_from_port(TEMP_PORT)
    candidates = candidates or list_modbus_ports()
    best = None
    prefer_real = os.path.realpath(prefer_not) if prefer_not else None
    for port in candidates:
        try:
            value = _read_temp_from_port(port)
        except Exception:
            continue
        score = 10
        if -10 <= value <= 80:
            score += 10
        if 5 <= value <= 45:
            score += 20
        if prefer_real and os.path.realpath(port) != prefer_real:
            score += 30
        if best is None or score > best[0]:
            best = (score, port, value)
    if best is None:
        raise RuntimeError("未发现可读取的水温 Modbus USB 串口")
    return best[1], best[2]


def resolve_relay_port(used_ports=None):
    if RELAY_PORT and os.path.exists(RELAY_PORT):
        return RELAY_PORT
    env_port = os.getenv("AQUA_RELAY_PORT", "").strip()
    if env_port:
        raise RuntimeError(f"继电器串口不存在：{env_port}")
    used_real = {os.path.realpath(p) for p in (used_ports or []) if p}
    candidates = list_modbus_ports(include_uart=True)
    for port in candidates:
        if os.path.realpath(port) in used_real:
            continue
        basename = os.path.basename(port)
        if basename.startswith(("ttyAMA", "ttyS", "serial")):
            return port
    found = ", ".join(candidates) if candidates else "无"
    raise RuntimeError(f"未发现继电器串口；已发现串口：{found}；请在 .env 设置 AQUA_RELAY_PORT=/dev/实际串口")


TXT = {
    "window_title": "\u9c7c\u83dc\u5171\u751f\u63a7\u5236\u9762\u677f",
    "header_title": "\u9c7c\u83dc\u5171\u751f\u8fd0\u884c\u9762\u677f",
    "group_nav": "\u9875\u9762\u5bfc\u822a",
    "menu_home": "\u4e3b\u9875",
    "menu_device": "\u8bbe\u5907\u63a7\u5236",
    "menu_ai": "AI\u52a9\u624b",
    "menu_log": "\u8fd0\u884c\u65e5\u5fd7",
    "menu_alert": "\u544a\u8b66\u4e2d\u5fc3",
    "menu_data": "\u67e5\u770b\u6570\u636e",
    "menu_camera": "\u6444\u50cf\u5934\u753b\u9762",
    "menu_setting": "\u8bbe\u7f6e",
    "menu_trend": "\u53c2\u6570\u8d8b\u52bf",
    "important": "\u91cd\u8981\u63d0\u793a",
    "device_status": "\u8bbe\u5907\u72b6\u6001",
    "relay_control": "\u7ee7\u7535\u5668\u63a7\u5236\uff088\u8def\uff09",
    "log_title": "\u8fd0\u884c\u65e5\u5fd7",
    "ai_text_title": "AI\u6587\u5b57\u4ea4\u4e92",
    "ai_input_placeholder": "\u8f93\u5165\u8981\u95eeAI\u7684\u95ee\u9898",
    "ai_send": "\u53d1\u9001",
    "ai_with_camera": "\u9644\u5e26\u6444\u50cf\u5934",
    "ai_with_search": "\u8054\u7f51\u641c\u7d22",
    "ai_answer_wait": "\u6b63\u5728\u8bf7\u6c42\u5343\u95ee...",
    "ai_answer_empty": "\u8bf7\u5148\u8f93\u5165\u95ee\u9898",
    "ai_answer_no_provider": "AI API\u672a\u914d\u7f6e\uff0c\u8bf7\u68c0\u67e5AQUA_LLM_API_KEY",
    "ai_keyboard": "\u952e\u76d8",
    "ai_lang_zh": "\u4e2d\u6587",
    "ai_lang_en": "English",
    "camera_title": "\u6444\u50cf\u5934\u753b\u9762\uff08\u4fdd\u7559\uff09",
    "camera_wait": "\u5f53\u524d\u6444\u50cf\u5934\u672a\u63a5\u5165",
    "setting_title": "\u8bbe\u7f6e",
    "setting_home_title": "\u4e3b\u9875\u6807\u9898",
    "setting_home_title_hint": "\u5728\u8fd9\u91cc\u81ea\u5b9a\u4e49\u4e3b\u9875\u9876\u90e8\u6807\u9898",
    "save": "\u4fdd\u5b58",
    "save_ok": "\u4fdd\u5b58\u6210\u529f",
    "save_fail": "\u4fdd\u5b58\u5931\u8d25",
    "data_title": "\u67e5\u770b\u6570\u636e",
    "data_refresh": "\u5237\u65b0\u6570\u636e",
    "data_clear": "\u4e00\u952e\u6e05\u7406\u6570\u636e\u5e93",
    "data_clear_confirm": "\u786e\u8ba4\u6e05\u7a7a\u672c\u5730\u6570\u636e\u5e93\u5417\uff1f\u8fd9\u4e2a\u64cd\u4f5c\u4e0d\u53ef\u6062\u590d\u3002",
    "data_empty": "\u5f53\u524d\u6570\u636e\u5e93\u65e0\u6570\u636e",
    "sys_title": "\u7cfb\u7edf\u72b6\u6001",
    "net_status": "\u7f51\u7edc\u8fde\u63a5\uff1a",
    "wifi_name": "WiFi\u540d\u79f0\uff1a",
    "wifi_config": "WiFi\u914d\u7f6e",
    "wifi_ssid": "WiFi\u540d\u79f0",
    "wifi_password": "WiFi\u5bc6\u7801",
    "wifi_connect": "\u8fde\u63a5WiFi",
    "wifi_connecting": "\u6b63\u5728\u8fde\u63a5WiFi...",
    "wifi_refresh": "\u5237\u65b0",
    "wifi_more_settings": "\u66f4\u591a Wi-Fi \u8bbe\u7f6e",
    "wifi_disconnect": "\u65ad\u5f00\u8fde\u63a5",
    "wifi_connected_secure": "\u5df2\u8fde\u63a5\uff0c\u5b89\u5168",
    "wifi_secured": "\u5b89\u5168",
    "wifi_open": "\u5f00\u653e\u7f51\u7edc",
    "wifi_scan_failed": "WiFi\u626b\u63cf\u5931\u8d25",
    "wifi_auth_refresh": "\u6388\u6743\u5237\u65b0",
    "wifi_auth_hint": "\u7cfb\u7edf\u9700\u8981\u6388\u6743\u624d\u80fd\u641c\u7d22\u9644\u8fd1WiFi",
    "wifi_system_password": "\u8f93\u5165\u7cfb\u7edf\u5bc6\u7801\u7528\u4e8e\u5237\u65b0WiFi\u5217\u8868",
    "wifi_empty_ssid": "\u8bf7\u8f93\u5165WiFi\u540d\u79f0",
    "wifi_connected": "WiFi\u5df2\u8fde\u63a5",
    "wifi_failed": "WiFi\u8fde\u63a5\u5931\u8d25",
    "signal_strength": "\u4fe1\u53f7\u5f3a\u5ea6\uff1a",
    "cpu_usage": "CPU\u5360\u7528\uff1a",
    "mem_used": "\u5185\u5b58\u5df2\u7528\uff1a",
    "mem_free": "\u5185\u5b58\u5269\u4f59\uff1a",
    "tf_storage": "TF\u5361\u5b58\u50a8\uff1a",
    "camera_status": "\u6444\u50cf\u5934\u72b6\u6001\uff1a",
    "unknown": "\u672a\u77e5",
    "connected": "\u5df2\u8fde\u63a5",
    "disconnected": "\u672a\u8fde\u63a5",
    "start": "\u5f00\u59cb\u91c7\u96c6",
    "stop": "\u505c\u6b62\u91c7\u96c6",
    "all_off": "\u5168\u90e8\u5173\u95ed",
    "quick_actions": "\u5feb\u6377\u64cd\u4f5c",
    "status_overview": "\u72b6\u6001\u603b\u89c8",
    "system_status_page": "\u7cfb\u7edf\u72b6\u6001",
    "device_status_page": "\u8bbe\u5907\u72b6\u6001",
    "one_key_pump": "\u4e00\u952e\u5f00\u6cf5",
    "one_key_aerator": "\u4e00\u952e\u589e\u6c27",
    "emergency_stop": "\u7d27\u6025\u505c\u673a",
    "init_all_devices": "\u521d\u59cb\u5316\u6240\u6709\u8bbe\u5907",
    "safety_interlock": "\u5b89\u5168\u4e92\u9501",
    "low_level_pump_lock": "\u4f4e\u6c34\u4f4d\u7981\u6b62\u5f00\u6cf5",
    "remote_second_confirm": "\u8fdc\u7a0b\u547d\u4ee4\u9700\u4e8c\u6b21\u786e\u8ba4",
    "no_flow_stop": "\u65e0\u6d41\u91cf\u544a\u8b66\u505c\u673a",
    "enabled": "\u5df2\u542f\u7528",
    "blocked": "\u5df2\u963b\u6b62",
    "alert_center": "\u544a\u8b66\u4e2d\u5fc3",
    "alert_active": "\u5f53\u524d\u544a\u8b66",
    "alert_history": "\u8fd1\u671f\u4e8b\u4ef6",
    "alert_empty": "\u6682\u65e0\u544a\u8b66\u6216\u8fdc\u7a0b\u64cd\u4f5c\u8bb0\u5f55",
    "home_alert_hint": "\u6700\u8fd1\u544a\u8b66\u548c\u8fdc\u7a0b\u64cd\u4f5c",
    "sensor_anomaly": "\u4f20\u611f\u5668\u5f02\u5e38",
    "comm_anomaly": "\u901a\u4fe1\u5f02\u5e38",
    "remote_control": "\u8fdc\u7a0b\u63a7\u5236",
    "last_update": "\u6700\u540e\u66f4\u65b0\uff1a",
    "online": "\u5728\u7ebf",
    "init_failed": "\u521d\u59cb\u5316\u5931\u8d25",
    "ok": "\u6b63\u5e38",
    "err": "\u9519\u8bef",
    "off": "\u5173\u95ed",
    "on": "\u5f00\u542f",
    "not_init": "\u672a\u521d\u59cb\u5316",
    "hint": "\u70b9\u51fb\u67e5\u770b\u5b9e\u65f6\u8d8b\u52bf",
    "voice_title": "AI\u8bed\u97f3\u4ea4\u4e92\u4e2d...",
    "voice_idle": "\u6b63\u5728\u7b49\u5f85\u8bed\u97f3\uff0c\u70b9\u51fb\u4efb\u610f\u5904\u9000\u51fa",
    "voice_listening": "\u6b63\u5728\u5f55\u97f3\u8bc6\u522b...",
    "voice_no_engine": "\u672a\u5b89\u88c5 SpeechRecognition\uff0c\u8bed\u97f3\u901a\u9053\u672a\u542f\u7528",
    "voice_no_command": "\u672a\u8bc6\u522b\u5230\u53ef\u6267\u884c\u6307\u4ee4",
    "voice_wakeup": "\u6709\u4ec0\u4e48\u53ef\u4ee5\u5e2e\u60a8\uff1f",
    "voice_thinking": "\u6b63\u5728\u601d\u8003\u56de\u7b54...",
    "voice_answered": "\u5df2\u4e3a\u60a8\u56de\u7b54",
    "voice_cmd_exec": "\u6b63\u5728\u6267\u884c\u6307\u4ee4",
    "voice_engine_hint": "\u8bf7\u8fd0\u884c install_voice_deps.sh \u5b89\u88c5 SpeechRecognition/PyAudio\uff0c\u5e76\u68c0\u67e5 USB \u9ea6\u514b\u98ce",
    "trend_wait": "\u6570\u636e\u4e0d\u8db3\uff0c\u7b49\u5f85\u66f4\u65b0...",
    "trend_hint": "\u9009\u62e9\u65f6\u95f4\u7a97\u53e3\uff0c\u56fe\u8868\u6309\u79d2\u5237\u65b0",
    "trend_10m": "10 \u5206\u949f",
    "trend_1h": "1 \u5c0f\u65f6",
    "trend_1d": "1 \u5929",
    "trend_title_suffix": "\u8d8b\u52bf\u6298\u7ebf\u56fe",
    "relay_err": "\u7ee7\u7535\u5668\u9519\u8bef",
    "relay_not_init": "\u7ee7\u7535\u5668\u672a\u521d\u59cb\u5316",
    "tip": "\u63d0\u793a",
    "close_confirm": "\u786e\u8ba4\u5173\u95ed\u63a7\u5236\u9762\u677f\u5417\uff1f\n\u5173\u95ed\u540e\u5c06\u505c\u6b62\u91c7\u96c6\u5e76\u5173\u95ed\u5168\u90e8\u7ee7\u7535\u5668\u3002",
    "alert_none": "\u6682\u65e0\u544a\u8b66",
    "alert_count": "{} \u6761\u544a\u8b66",
    "part_fail": "\u90e8\u5206\u901a\u9053\u5173\u95ed\u5931\u8d25",
    "failed_list": "\u4ee5\u4e0b\u901a\u9053\u5173\u95ed\u5931\u8d25",
    "all_off_ok": "\u5168\u90e8\u7ee7\u7535\u5668\u5df2\u5173\u95ed",
    "already_running": "\u91c7\u96c6\u5df2\u5728\u8fd0\u884c",
    "started": "\u5f00\u59cb\u91c7\u96c6",
    "stopped": "\u505c\u6b62\u91c7\u96c6",
    "read_level_fail": "\u6db2\u4f4d\u8bfb\u53d6\u5931\u8d25",
    "read_temp_fail": "\u6c34\u6e29\u8bfb\u53d6\u5931\u8d25",
    "read_flow_fail": "\u6d41\u901f\u8bfb\u53d6\u5931\u8d25",
    "flow_init_ok": "\u6d41\u901f\u4f20\u611f\u5668\u521d\u59cb\u5316\u6210\u529f",
    "flow_init_fail": "\u6d41\u901f\u4f20\u611f\u5668\u521d\u59cb\u5316\u5931\u8d25",
    "level_init_ok": "\u6db2\u4f4d\u4f20\u611f\u5668\u521d\u59cb\u5316\u6210\u529f",
    "level_init_fail": "\u6db2\u4f4d\u4f20\u611f\u5668\u521d\u59cb\u5316\u5931\u8d25",
    "temp_init_ok": "\u6c34\u6e29\u4f20\u611f\u5668\u521d\u59cb\u5316\u6210\u529f",
    "temp_init_fail": "\u6c34\u6e29\u4f20\u611f\u5668\u521d\u59cb\u5316\u5931\u8d25",
    "relay_init_ok": "\u7ee7\u7535\u5668\u521d\u59cb\u5316\u6210\u529f",
    "relay_init_fail": "\u7ee7\u7535\u5668\u521d\u59cb\u5316\u5931\u8d25",
    "addr": "\u5730\u5740",
    "acc": "\u7d2f\u8ba1\u4e2d",
    "home_btn": "Home",
    "db_path": "\u6570\u636e\u5e93\u8def\u5f84\uff1a",
    "ports": "\u4e32\u53e3\uff1a",
    "ui_desc": "\u9c7c\u83dc\u5171\u751f Qt \u89e6\u5c4f\u754c\u9762",
    "fullscreen_help": "\u5168\u5c4f\u542f\u52a8\uff08\u6811\u8393\u6d3e\u89e6\u5c4f\u63a8\u8350\uff09",
}


PAGE_HOME = 0
PAGE_DEVICE = 1
PAGE_AI = 2
PAGE_LOG = 3
PAGE_DATA = 4
PAGE_CAMERA = 5
PAGE_SETTING = 6
PAGE_TREND = 7
PAGE_ALERT = 8


flow_frequency = 0
flow_total_liters = 0.0
flow_lock = threading.Lock()
gpio_handle = None
flow_cb = None
flow_backend = None
flow_poll_thread = None
flow_poll_stop = None
last_pulse_time = 0.0


def flow_callback_rpi(channel):
    global flow_frequency, last_pulse_time
    now = time.time()
    with flow_lock:
        if now - last_pulse_time > FLOW_DEBOUNCE_SEC:
            flow_frequency += 1
            last_pulse_time = now


def flow_callback_lgpio(chip, gpio, level, timestamp):
    global flow_frequency, last_pulse_time
    # lgpio timestamp is typically nanoseconds; use it for stable debounce.
    if timestamp and timestamp > 1_000_000:
        now = timestamp / 1_000_000_000.0
    else:
        now = time.time()
    with flow_lock:
        if now - last_pulse_time > FLOW_DEBOUNCE_SEC:
            flow_frequency += 1
            last_pulse_time = now


def _rpi_flow_edge():
    if FLOW_EDGE in {"falling", "down"}:
        return GPIO.FALLING
    if FLOW_EDGE in {"both", "both_edges", "all"}:
        return GPIO.BOTH
    return GPIO.RISING


def _lgpio_flow_edge():
    if FLOW_EDGE in {"falling", "down"}:
        return lgpio.FALLING_EDGE
    if FLOW_EDGE in {"both", "both_edges", "all"}:
        return lgpio.BOTH_EDGES
    return lgpio.RISING_EDGE


def _flow_edge_matches(prev_level, current_level):
    if prev_level == current_level:
        return False
    if FLOW_EDGE in {"falling", "down"}:
        return prev_level == 1 and current_level == 0
    if FLOW_EDGE in {"both", "both_edges", "all"}:
        return True
    return prev_level == 0 and current_level == 1


def _count_flow_pulse():
    global flow_frequency, last_pulse_time
    now = time.time()
    with flow_lock:
        if now - last_pulse_time > FLOW_DEBOUNCE_SEC:
            flow_frequency += 1
            last_pulse_time = now


def flow_poll_loop(handle, stop_event):
    try:
        prev = lgpio.gpio_read(handle, FLOW_PIN)
    except Exception:
        return
    while not stop_event.is_set():
        try:
            current = lgpio.gpio_read(handle, FLOW_PIN)
        except Exception:
            break
        if _flow_edge_matches(prev, current):
            _count_flow_pulse()
        prev = current
        time.sleep(FLOW_POLL_INTERVAL_SEC)


def setup_flow_sensor():
    global gpio_handle, flow_cb, flow_backend, flow_poll_thread, flow_poll_stop
    if flow_backend is not None:
        return

    if lgpio is not None and FLOW_METHOD in {"poll", "polling"}:
        gpio_handle = lgpio.gpiochip_open(0)
        try:
            flags = lgpio.SET_PULL_UP if FLOW_PULL_UP else 0
            lgpio.gpio_claim_input(gpio_handle, FLOW_PIN, flags)
        except Exception:
            lgpio.gpio_claim_input(gpio_handle, FLOW_PIN)
        flow_poll_stop = threading.Event()
        flow_poll_thread = threading.Thread(
            target=flow_poll_loop,
            args=(gpio_handle, flow_poll_stop),
            daemon=True,
        )
        flow_poll_thread.start()
        flow_backend = "lgpio-poll"
        return

    # Prefer RPi.GPIO because user's validated test uses it.
    if GPIO is not None:
        try:
            GPIO.setmode(GPIO.BCM)
            pull = GPIO.PUD_UP if FLOW_PULL_UP else GPIO.PUD_OFF
            GPIO.setup(FLOW_PIN, GPIO.IN, pull_up_down=pull)
            GPIO.add_event_detect(
                FLOW_PIN,
                _rpi_flow_edge(),
                callback=flow_callback_rpi,
                bouncetime=1,
            )
            flow_backend = "rpi"
            return
        except Exception:
            try:
                GPIO.cleanup()
            except Exception:
                pass

    # Fallback: lgpio
    if lgpio is None:
        raise RuntimeError("RPi.GPIO and lgpio are both unavailable")
    gpio_handle = lgpio.gpiochip_open(0)
    try:
        flags = lgpio.SET_PULL_UP if FLOW_PULL_UP else 0
        lgpio.gpio_claim_input(gpio_handle, FLOW_PIN, flags)
    except Exception:
        lgpio.gpio_claim_input(gpio_handle, FLOW_PIN)
    flow_cb = lgpio.callback(gpio_handle, FLOW_PIN, _lgpio_flow_edge(), flow_callback_lgpio)
    flow_backend = "lgpio"


def cleanup_flow_sensor():
    global gpio_handle, flow_cb, flow_backend, flow_poll_thread, flow_poll_stop
    if flow_poll_stop is not None:
        try:
            flow_poll_stop.set()
        except Exception:
            pass
    if flow_poll_thread is not None:
        try:
            flow_poll_thread.join(timeout=1.0)
        except Exception:
            pass
    flow_poll_thread = None
    flow_poll_stop = None

    if flow_backend == "rpi" and GPIO is not None:
        try:
            GPIO.remove_event_detect(FLOW_PIN)
        except Exception:
            pass
        try:
            GPIO.cleanup()
        except Exception:
            pass
        flow_backend = None
        return

    if lgpio is not None:
        try:
            if flow_cb is not None:
                flow_cb.cancel()
        except Exception:
            pass
        flow_cb = None
        try:
            if gpio_handle is not None:
                lgpio.gpiochip_close(gpio_handle)
        except Exception:
            pass
        gpio_handle = None
    flow_backend = None


def read_flow(elapsed_sec):
    global flow_frequency, flow_total_liters
    with flow_lock:
        pulse_count = flow_frequency
        flow_frequency = 0
    elapsed = max(elapsed_sec, 1e-6)
    frequency_hz = pulse_count / elapsed
    flow_l_min = frequency_hz / FLOW_PULSES_PER_LPM
    liters_this_interval = flow_l_min * (elapsed / 60.0)
    flow_total_liters += liters_this_interval
    return flow_l_min, flow_total_liters


def create_level_sensor():
    global LEVEL_PORT
    if not LEVEL_PORT:
        LEVEL_PORT, _ = detect_level_port()
    return _make_modbus_instrument(LEVEL_PORT, LEVEL_ADDR)


def read_level(sensor):
    raw = sensor.read_register(4, 0, 3, True)
    decimal = sensor.read_register(3, 0, 3, False)
    return raw / (10 ** decimal)


def create_temp_sensor():
    global TEMP_PORT
    if not TEMP_PORT:
        TEMP_PORT, _ = detect_temp_port(prefer_not=LEVEL_PORT)
    return _make_modbus_instrument(TEMP_PORT, TEMP_ADDR)


def read_temperature(sensor):
    return sensor.read_register(0, 1, 3, True)


def create_relay():
    global RELAY_PORT
    RELAY_PORT = resolve_relay_port([LEVEL_PORT, TEMP_PORT])
    return _make_modbus_instrument(RELAY_PORT, RELAY_ADDR)


def _relay_coil_addr(channel: int) -> int:
    if not (RELAY_CHANNEL_MIN <= channel <= RELAY_CHANNEL_MAX):
        raise ValueError("\u7ee7\u7535\u5668\u901a\u9053\u5fc5\u987b\u5728 1~8 \u4e4b\u95f4")
    return channel - 1


def relay_set(relay, channel: int, state: bool):
    coil_addr = _relay_coil_addr(channel)
    # state: user-facing logical state (ON/OFF of contact output).
    # If wired to NC, logical state is inverted relative to coil energized state.
    coil_state = (not state) if RELAY_CONTACT_NC else state
    value = 1 if coil_state else 0
    if not RELAY_ACTIVE_HIGH:
        value = 0 if coil_state else 1
    relay.write_bit(coil_addr, value, functioncode=5)


def relay_off(relay, channel: int):
    relay_set(relay, channel, False)


class DataStore:
    def __init__(self, db_path):
        self.db_path = db_path
        self.lock = threading.Lock()
        self.conn = None
        self._open_connection()
        self._ensure_schema()

    def _open_connection(self):
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        # Better resilience on Pi if power is unstable.
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")

    def _ensure_schema(self):
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS readings (
                ts INTEGER PRIMARY KEY,
                level REAL,
                temp REAL,
                flow REAL,
                total_flow REAL
            )
            """
        )
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_readings_ts ON readings(ts)")
        self.conn.commit()

    @staticmethod
    def _is_malformed_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        return ("malformed" in msg) or ("disk image is malformed" in msg)

    def _recover_database(self):
        try:
            if self.conn is not None:
                self.conn.close()
        except Exception:
            pass

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        bad_path = f"{self.db_path}.bad_{ts}"
        try:
            if os.path.exists(self.db_path):
                os.replace(self.db_path, bad_path)
        except Exception:
            # If rename fails, try removing so we can recreate.
            try:
                if os.path.exists(self.db_path):
                    os.remove(self.db_path)
            except Exception:
                pass

        self._open_connection()
        self._ensure_schema()

    def insert(self, ts, level, temp, flow, total_flow):
        with self.lock:
            try:
                self.conn.execute(
                    "INSERT OR REPLACE INTO readings (ts, level, temp, flow, total_flow) VALUES (?, ?, ?, ?, ?)",
                    (ts, level, temp, flow, total_flow),
                )
                self.conn.commit()
            except sqlite3.DatabaseError as exc:
                if not self._is_malformed_error(exc):
                    raise
                self._recover_database()
                self.conn.execute(
                    "INSERT OR REPLACE INTO readings (ts, level, temp, flow, total_flow) VALUES (?, ?, ?, ?, ?)",
                    (ts, level, temp, flow, total_flow),
                )
                self.conn.commit()

    def query_metric(self, metric, window_minutes):
        if metric not in {"level", "temp", "flow", "total_flow"}:
            return []
        now_ts = int(time.time())
        min_ts = now_ts - window_minutes * 60
        sql = f"SELECT ts, {metric} FROM readings WHERE ts >= ? AND {metric} IS NOT NULL ORDER BY ts ASC"
        with self.lock:
            try:
                rows = self.conn.execute(sql, (min_ts,)).fetchall()
            except sqlite3.DatabaseError as exc:
                if not self._is_malformed_error(exc):
                    raise
                self._recover_database()
                rows = []
        return rows

    def query_recent(self, limit=300):
        with self.lock:
            try:
                rows = self.conn.execute(
                    "SELECT ts, level, temp, flow, total_flow FROM readings ORDER BY ts DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            except sqlite3.DatabaseError as exc:
                if not self._is_malformed_error(exc):
                    raise
                self._recover_database()
                rows = []
        return list(reversed(rows))

    def query_recent_dicts(self, limit=300):
        safe_limit = max(1, min(int(limit), 2000))
        rows = self.query_recent(safe_limit)
        return [
            {
                "ts": ts,
                "time": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
                "level": level,
                "temp": temp,
                "flow": flow,
                "total_flow": total_flow,
            }
            for ts, level, temp, flow, total_flow in rows
        ]

    def clear_all(self):
        with self.lock:
            self.conn.execute("DELETE FROM readings")
            self.conn.commit()

    def close(self):
        with self.lock:
            if self.conn is not None:
                self.conn.close()


class RemoteApiServer:
    def __init__(self, app_window):
        self.app_window = app_window
        self.httpd = None
        self.thread = None
        self.host = os.getenv("AQUA_REMOTE_API_HOST", "").strip() or self._default_host()
        self.port = int(os.getenv("AQUA_REMOTE_API_PORT", "8765"))
        self.token = os.getenv("AQUA_REMOTE_API_TOKEN", "").strip() or secrets.token_urlsafe(18)

    @staticmethod
    def _default_host():
        try:
            out = subprocess.check_output(["tailscale", "ip", "-4"], stderr=subprocess.DEVNULL, text=True).strip()
            if out:
                return out.splitlines()[0].strip()
        except Exception:
            pass
        return "127.0.0.1"

    def start(self):
        handler = self._make_handler()
        class ReusableThreadingHTTPServer(ThreadingHTTPServer):
            allow_reuse_address = True

        self.httpd = ReusableThreadingHTTPServer((self.host, self.port), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=1.0)
            self.thread = None

    def _make_handler(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "AquaponicsRemoteAPI/1.0"

            def log_message(self, fmt, *args):
                return

            def do_OPTIONS(self):
                self.send_response(204)
                self._cors_headers()
                self.end_headers()

            def do_GET(self):
                if not self._authorized():
                    return self._json({"ok": False, "error": "unauthorized"}, 401)
                parsed = urlparse(self.path)
                if parsed.path == "/api/health":
                    return self._json({"ok": True, "name": "aquaponics", "ts": int(time.time())})
                if parsed.path == "/api/status":
                    return self._json({"ok": True, "data": owner.app_window.remote_status_snapshot()})
                if parsed.path == "/api/readings":
                    query = parse_qs(parsed.query)
                    limit = query.get("limit", ["300"])[0]
                    try:
                        rows = owner.app_window.store.query_recent_dicts(limit)
                    except Exception as exc:
                        return self._json({"ok": False, "error": str(exc)}, 500)
                    return self._json({"ok": True, "data": rows})
                if parsed.path == "/api/camera/snapshot":
                    return self._send_snapshot()
                return self._json({"ok": False, "error": "not found"}, 404)

            def do_POST(self):
                if not self._authorized():
                    return self._json({"ok": False, "error": "unauthorized"}, 401)
                parsed = urlparse(self.path)
                try:
                    payload = self._read_json()
                except Exception as exc:
                    return self._json({"ok": False, "error": f"invalid json: {exc}"}, 400)
                if parsed.path == "/api/relay":
                    try:
                        channel = int(payload.get("channel"))
                        state = bool(payload.get("state"))
                    except Exception:
                        return self._json({"ok": False, "error": "channel and state are required"}, 400)
                    if not (RELAY_CHANNEL_MIN <= channel <= RELAY_CHANNEL_MAX):
                        return self._json({"ok": False, "error": "channel out of range"}, 400)
                    owner.app_window.remote_relay_requested.emit(channel, state)
                    return self._json({"ok": True, "accepted": True, "channel": channel, "state": state})
                if parsed.path == "/api/relays/all-off":
                    owner.app_window.remote_all_off_requested.emit()
                    return self._json({"ok": True, "accepted": True})
                return self._json({"ok": False, "error": "not found"}, 404)

            def _authorized(self):
                expected = owner.token
                header = self.headers.get("Authorization", "")
                token = self.headers.get("X-Aqua-Token", "")
                if header.lower().startswith("bearer "):
                    token = header.split(" ", 1)[1].strip()
                return bool(expected) and secrets.compare_digest(token, expected)

            def _read_json(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                return json.loads(raw.decode("utf-8"))

            def _json(self, obj, status=200):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self._cors_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_snapshot(self):
                path = owner.app_window.remote_camera_snapshot_path()
                if not path or not os.path.exists(path):
                    return self._json({"ok": False, "error": "snapshot unavailable"}, 404)
                try:
                    with open(path, "rb") as f:
                        body = f.read()
                except Exception as exc:
                    return self._json({"ok": False, "error": str(exc)}, 500)
                self.send_response(200)
                self._cors_headers()
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _cors_headers(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Authorization, X-Aqua-Token, Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        return Handler


class SensorWorker(QObject):
    data_updated = pyqtSignal(dict)
    log = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, level_sensor, temp_sensor):
        super().__init__()
        self.level_sensor = level_sensor
        self.temp_sensor = temp_sensor
        self.running = True
        self.last_flow_sample_ts = None

    def stop(self):
        self.running = False

    def run(self):
        while self.running:
            now = time.time()
            if self.last_flow_sample_ts is None:
                elapsed = 1.0
            else:
                elapsed = now - self.last_flow_sample_ts
            self.last_flow_sample_ts = now

            payload = {
                "level": None,
                "temp": None,
                "flow": None,
                "total_flow": None,
                "ts_text": datetime.now().strftime("%H:%M:%S"),
                "ts_unix": int(time.time()),
                "level_ok": False,
                "temp_ok": False,
                "flow_ok": False,
            }
            try:
                if self.level_sensor is not None:
                    payload["level"] = read_level(self.level_sensor)
                    payload["level_ok"] = True
            except Exception as exc:
                self.log.emit(f"{TXT['read_level_fail']}：{exc}")
            try:
                if self.temp_sensor is not None:
                    payload["temp"] = read_temperature(self.temp_sensor)
                    payload["temp_ok"] = True
            except Exception as exc:
                self.log.emit(f"{TXT['read_temp_fail']}：{exc}")
            try:
                payload["flow"], payload["total_flow"] = read_flow(elapsed)
                payload["flow_ok"] = True
            except Exception as exc:
                self.log.emit(f"{TXT['read_flow_fail']}：{exc}")
            self.data_updated.emit(payload)
            time.sleep(1.0)
        self.finished.emit()


class TrendChartWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.points = []
        self.setMinimumHeight(360)

    def set_data(self, points):
        self.points = points
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect().adjusted(80, 24, -20, -72)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        if rect.width() <= 0 or rect.height() <= 0:
            return

        y_ticks = 6
        x_ticks = 6
        painter.setPen(QPen(QColor("#d9e2ec"), 1))
        for i in range(y_ticks):
            y = rect.top() + int(i * rect.height() / (y_ticks - 1))
            painter.drawLine(rect.left(), y, rect.right(), y)
        for i in range(x_ticks):
            x = rect.left() + int(i * rect.width() / (x_ticks - 1))
            painter.drawLine(x, rect.top(), x, rect.bottom())

        if len(self.points) < 2:
            painter.setPen(QPen(QColor("#627d98")))
            painter.drawText(rect, Qt.AlignCenter, TXT["trend_wait"])
            return

        values = [v for _, v in self.points]
        v_min = min(values)
        v_max = max(values)
        if abs(v_max - v_min) < 1e-8:
            v_min -= 1.0
            v_max += 1.0
        pad = (v_max - v_min) * 0.1
        v_min -= pad
        v_max += pad

        ts_min = self.points[0][0]
        ts_max = self.points[-1][0]
        if ts_max <= ts_min:
            ts_max = ts_min + 1

        painter.setPen(QPen(QColor("#0b7285"), 3))
        prev = None
        for ts, val in self.points:
            x = rect.left() + ((ts - ts_min) / (ts_max - ts_min)) * rect.width()
            y_ratio = (val - v_min) / (v_max - v_min)
            y = rect.bottom() - y_ratio * rect.height()
            p = QPointF(x, y)
            if prev is not None:
                painter.drawLine(prev, p)
            prev = p

        painter.setPen(QPen(QColor("#243b53"), 2))
        painter.drawRect(rect)
        painter.setPen(QPen(QColor("#334e68")))
        for i in range(y_ticks):
            y = rect.top() + int(i * rect.height() / (y_ticks - 1))
            v = v_max - (i / (y_ticks - 1)) * (v_max - v_min)
            painter.drawText(8, y + 5, f"{v:.2f}")
        for i in range(x_ticks):
            x = rect.left() + int(i * rect.width() / (x_ticks - 1))
            tick_ts = ts_min + int((i / (x_ticks - 1)) * (ts_max - ts_min))
            label = datetime.fromtimestamp(tick_ts).strftime("%H:%M:%S")
            painter.drawText(x - 30, rect.bottom() + 24, label)


class RelaySwitch(QWidget):
    toggled = pyqtSignal(bool)

    def __init__(self):
        super().__init__()
        self._checked = False
        self.setFixedSize(94, 40)

    def setChecked(self, state):
        self._checked = state
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._checked = not self._checked
            self.toggled.emit(self._checked)
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        r = self.rect().adjusted(2, 2, -2, -2)
        bg = QColor("#76d672") if self._checked else QColor("#f06292")
        painter.setBrush(bg)
        painter.setPen(QPen(QColor("#c1c7d0"), 1))
        painter.drawRoundedRect(r, 18, 18)

        painter.setPen(QPen(QColor("#1f2933")))
        font = painter.font()
        font.setPointSize(13)
        font.setBold(True)
        painter.setFont(font)
        symbol = "\u2713" if self._checked else "\u2715"
        symbol_x = r.left() + 14 if self._checked else r.right() - 25
        painter.drawText(symbol_x, r.center().y() + 5, symbol)

        thumb_d = 30
        x = r.right() - thumb_d - 4 if self._checked else r.left() + 4
        y = r.top() + (r.height() - thumb_d) // 2
        painter.setBrush(QColor("#ffffff"))
        painter.setPen(QPen(QColor("#d0d7de"), 1))
        painter.drawEllipse(x, y, thumb_d, thumb_d)


class ClickableMetricCard(QFrame):
    clicked = pyqtSignal(str)

    def __init__(self, key, title, unit):
        super().__init__()
        self.key = key
        self.setObjectName("metricCard")
        self.setCursor(Qt.PointingHandCursor)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        self.title = QLabel(title)
        self.title.setObjectName("cardTitle")
        self.value = QLabel("--")
        self.value.setObjectName("cardValue")
        self.unit = QLabel(unit)
        self.unit.setObjectName("cardUnit")
        self.status = QLabel(TXT["not_init"])
        self.status.setObjectName("cardStatus")
        self.hint = QLabel(TXT["hint"])
        self.hint.setObjectName("cardHint")

        layout.addWidget(self.title)
        layout.addWidget(self.value)
        layout.addWidget(self.unit)
        layout.addWidget(self.status)
        layout.addWidget(self.hint)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.key)
        super().mousePressEvent(event)


class RelayTile(QFrame):
    def __init__(self, channel):
        super().__init__()
        self.channel = channel
        self.setObjectName("relayTile")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)
        self.channel_label = QLabel(f"CH{channel}")
        self.channel_label.setObjectName("relayChannel")
        self.status_label = QLabel(TXT["off"])
        self.status_label.setObjectName("relayStatusOff")
        self.switch = RelaySwitch()
        layout.addWidget(self.channel_label)
        layout.addWidget(self.status_label)
        layout.addWidget(self.switch, 0, Qt.AlignLeft)


class BaseLLMProvider:
    def chat(self, text):
        raise NotImplementedError


class OpenAICompatibleProvider(BaseLLMProvider):
    def __init__(self, base_url, api_key, model, timeout_sec=18, max_tokens=180):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_sec = timeout_sec
        self.max_tokens = max_tokens
        self.last_error = ""
        self.system_prompt = (
            "你是鱼菜共生控制面板里的中文语音助手。"
            "回答要像现场语音一样简短、自然、明确，默认不超过80个汉字。"
            "涉及设备控制时，只说明可执行建议；真正的继电器开关由本地程序解析并执行。"
            "如果用户问水位、水温、流速等实时数值，而当前消息没有提供数据，请提示查看屏幕实时数据。"
            "除系统控制外，也可以回答常识、学习、生活和技术问题。"
            "当启用联网搜索时，优先结合最新网页信息回答，并尽量说明信息来源。"
        )

    def _bool_env(self, name, default=False):
        raw = os.getenv(name, "").strip().lower()
        if not raw:
            return default
        return raw in {"1", "true", "yes", "on"}

    def _clean_answer(self, text):
        if not text:
            return ""
        text = re.sub(r"<think>.*?</think>", "", str(text), flags=re.S | re.I)
        text = re.sub(r"\s+", " ", text).strip()
        return text

    def _image_content(self, image_path):
        if not image_path or not os.path.exists(image_path):
            return None
        try:
            with open(image_path, "rb") as f:
                encoded = base64.b64encode(f.read()).decode("ascii")
            return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}
        except Exception:
            return None

    def chat(self, text, image_path=None, enable_search=None):
        self.last_error = ""
        if requests is None:
            self.last_error = "requests 未安装"
            return None
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        user_content = text
        image_content = self._image_content(image_path)
        if image_content is not None:
            user_content = [
                {"type": "text", "text": text or "请分析这张摄像头画面。"},
                image_content,
            ]
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": user_content},
            ],
            "temperature": float(os.getenv("AQUA_LLM_TEMPERATURE", "0.35")),
            "top_p": float(os.getenv("AQUA_LLM_TOP_P", "0.8")),
            "max_tokens": self.max_tokens,
            "stream": False,
        }
        if not self._bool_env("AQUA_LLM_ENABLE_THINKING", False):
            payload["enable_thinking"] = False
        if enable_search is None:
            enable_search = self._bool_env("AQUA_LLM_ENABLE_SEARCH", False)
        if enable_search and image_content is None:
            payload["enable_search"] = True
            payload["search_options"] = {
                "forced_search": self._bool_env("AQUA_LLM_FORCE_SEARCH", False),
                "enable_source": True,
            }
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=(4, self.timeout_sec))
            if resp.status_code >= 400:
                try:
                    err = resp.json().get("error", {})
                    message = err.get("message") or resp.text
                    code = err.get("code") or err.get("type") or resp.status_code
                    self.last_error = f"{resp.status_code} {code}: {message}"
                except Exception:
                    self.last_error = f"{resp.status_code}: {resp.text[:300]}"
                return None
            data = resp.json()
            message = data["choices"][0]["message"]
            content = message.get("content", "")
            if isinstance(content, list):
                content = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
            answer = self._clean_answer(content)
            if not answer:
                self.last_error = f"模型返回空内容，原始 message={message}"
            return answer
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            print(f"LLM调用失败：{self.last_error}")
            return None


class VoiceCommandController(QObject):
    status = pyqtSignal(str)
    partial_recognized = pyqtSignal(str)
    recognized = pyqtSignal(str)
    answered = pyqtSignal(str)
    parsed_command = pyqtSignal(dict)
    level_changed = pyqtSignal(float)

    def __init__(self, llm_provider=None, image_provider=None):
        super().__init__()
        self.llm_provider = llm_provider
        self.image_provider = image_provider
        self.running = False
        self.worker = None
        self.vosk_model = None

    def start(self, timeout_sec=15):
        if self.running:
            return
        ok, setup_msg = self.diagnose_voice_setup()
        if not ok:
            self.status.emit(f"AI语音启用失败：{setup_msg}")
            return
        if setup_msg and "兜底" in setup_msg:
            self.status.emit(setup_msg)
        self.running = True
        self.worker = threading.Thread(target=self._run, args=(timeout_sec,), daemon=True)
        self.worker.start()

    def stop(self):
        self.running = False

    def _find_wakeup_audio(self):
        return _find_audio_file(VOICE_WAKEUP_CANDIDATES)

    def _play_audio_file(self, path):
        return play_audio_file(path)

    def _pyaudio_status(self):
        try:
            import pyaudio  # noqa: F401
            return True, ""
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"

    def diagnose_voice_setup(self):
        issues = []
        hints = []
        pyaudio_ok, pyaudio_detail = self._pyaudio_status()
        arecord_ok = shutil.which("arecord") is not None
        arecord_devices = self._list_arecord_devices() if arecord_ok else []
        sr_mics = []
        if sr is not None:
            try:
                sr_mics = sr.Microphone.list_microphone_names()
            except Exception:
                pass
        else:
            hints.append("SpeechRecognition 未安装，将使用 arecord 录音")

        if not pyaudio_ok and not arecord_ok:
            issues.append(f"PyAudio 未安装或不可用（{pyaudio_detail}），且系统没有 arecord")
            hints.append("运行 ./install_voice_deps.sh")
        elif not pyaudio_ok:
            hints.append("PyAudio 不可用，将尝试 arecord 兜底录音")

        if not arecord_devices and not sr_mics:
            issues.append("未发现麦克风录音设备")
            hints.append("检查 USB 麦克风连接，运行 arecord -l")

        engine = os.getenv("AQUA_ASR_ENGINE", "aliyun").strip().lower()
        if engine in {"aliyun", "dashscope"} and (Recognition is None or dashscope is None):
            issues.append("dashscope 未安装或不可用，阿里云语音识别无法使用")
            hints.append("运行：.venv/bin/python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple dashscope")
        if engine in {"aliyun", "dashscope"} and not self._dashscope_api_key():
            issues.append("未配置可用于语音识别的 DASHSCOPE_API_KEY/AQUA_ASR_API_KEY")
            hints.append("聊天模型 AQUA_LLM_API_KEY 只有在使用 DashScope 兼容地址时才会作为语音识别兜底")
        if engine == "google" and sr is None:
            issues.append("Google 识别需要 SpeechRecognition")

        ok = not issues
        message = "；".join(issues + hints) if (issues or hints) else "语音依赖和麦克风检查通过"
        return ok, message

    def _preferred_microphone_index(self):
        env_idx = os.getenv("AQUA_MIC_INDEX", "").strip()
        if env_idx.isdigit():
            return int(env_idx)
        try:
            names = sr.Microphone.list_microphone_names()
        except Exception:
            return None
        preferred = ("USB2.0 Device", "USB PnP Sound Device", "USB", "Audio")
        for keyword in preferred:
            for idx, name in enumerate(names):
                if keyword.lower() in name.lower() and "hdmi" not in name.lower():
                    return idx
        return None

    def _preferred_arecord_device(self):
        env_dev = os.getenv("AQUA_MIC_DEVICE", "").strip()
        devices = self._list_arecord_devices()
        if env_dev and env_dev in devices:
            return env_dev
        if env_dev:
            print(f"录音设备不可用，自动选择当前设备：{env_dev}")
        if devices:
            return devices[0]
        return ""

    def _list_arecord_devices(self):
        try:
            out = subprocess.check_output(["arecord", "-l"], stderr=subprocess.DEVNULL, text=True)
        except Exception:
            return []
        matches = re.findall(r"card\s+(\d+):\s+(.+?),\s+device\s+(\d+):", out)
        usb_devices = []
        other_devices = []
        for card, name, dev in matches:
            device = f"plughw:{card},{dev}"
            if "usb" in name.lower() or "device" in name.lower():
                usb_devices.append(device)
            else:
                other_devices.append(device)
        return usb_devices + other_devices

    def _find_vosk_model_path(self):
        env_path = os.getenv("AQUA_VOSK_MODEL_PATH", "").strip()
        if env_path and os.path.isdir(env_path):
            return env_path
        base = os.path.dirname(os.path.abspath(__file__))
        for rel in VOSK_MODEL_CANDIDATES:
            path = os.path.join(base, rel)
            if os.path.isdir(path):
                return path
        return None

    def _recognize_vosk_wav(self, wav_path):
        global vosk, VOSK_IMPORT_ERROR
        if vosk is None and VOSK_IMPORT_ERROR is None:
            try:
                import vosk as vosk_module
                vosk_module.SetLogLevel(-1)
                vosk = vosk_module
            except BaseException as exc:
                VOSK_IMPORT_ERROR = exc
                return None
        if vosk is None:
            return None
        model_path = self._find_vosk_model_path()
        if not model_path:
            return None
        if self.vosk_model is None:
            self.vosk_model = vosk.Model(model_path)
        with wave.open(wav_path, "rb") as wf:
            if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
                return None
            recognizer = vosk.KaldiRecognizer(self.vosk_model, wf.getframerate())
            recognizer.SetWords(False)
            while True:
                data = wf.readframes(4000)
                if not data:
                    break
                recognizer.AcceptWaveform(data)
            result = json.loads(recognizer.FinalResult() or "{}")
        return str(result.get("text", "")).replace(" ", "").strip() or None

    def _write_audio_to_wav(self, audio):
        fd, wav_path = tempfile.mkstemp(prefix="aqua_voice_sr_", suffix=".wav")
        os.close(fd)
        with open(wav_path, "wb") as f:
            f.write(audio.get_wav_data(convert_rate=16000, convert_width=2))
        return wav_path

    def _dashscope_api_key(self):
        def clean(value):
            return (value or "").strip().strip("'\"")

        explicit_key = clean(os.getenv("DASHSCOPE_API_KEY")) or clean(os.getenv("AQUA_ASR_API_KEY"))
        if explicit_key:
            return explicit_key
        qwen_key = clean(os.getenv("QWEN_API_KEY"))
        if qwen_key:
            return qwen_key
        base_url = clean(os.getenv("AQUA_LLM_BASE_URL")).lower()
        llm_key = clean(os.getenv("AQUA_LLM_API_KEY"))
        if llm_key and ("dashscope" in base_url or "bailian" in base_url):
            return llm_key
        return ""

    def _recognize_aliyun_wav(self, wav_path):
        if Recognition is None or dashscope is None:
            return None
        api_key = self._dashscope_api_key()
        if not api_key:
            return None
        dashscope.api_key = api_key
        model = os.getenv("AQUA_ASR_MODEL", "paraformer-realtime-v2").strip()
        try:
            class _NoopCallback(RecognitionCallback):
                pass

            rec = Recognition(model=model, callback=_NoopCallback(), format="wav", sample_rate=16000)
            result = rec.call(wav_path)
            sentence = getattr(result, "get_sentence", lambda: None)()
            if sentence and isinstance(sentence, dict):
                text = sentence.get("text")
                if text:
                    return str(text).strip()
            output = getattr(result, "output", None)
            if isinstance(output, dict):
                for key in ("text", "sentence"):
                    if output.get(key):
                        return str(output[key]).strip()
                sentences = output.get("sentences")
                if isinstance(sentences, list):
                    text = "".join(str(item.get("text", "")) for item in sentences if isinstance(item, dict))
                    if text:
                        return text.strip()
            if isinstance(result, dict):
                output = result.get("output", {})
                if isinstance(output, dict):
                    if output.get("text"):
                        return str(output["text"]).strip()
                    sentences = output.get("sentences")
                    if isinstance(sentences, list):
                        text = "".join(str(item.get("text", "")) for item in sentences if isinstance(item, dict))
                        if text:
                            return text.strip()
        except Exception as exc:
            print(f"阿里云语音识别失败：{type(exc).__name__}: {exc}")
        return None

    @staticmethod
    def _sentence_text(sentence):
        if isinstance(sentence, dict):
            return str(sentence.get("text", "") or "").strip()
        if isinstance(sentence, list):
            return "".join(str(item.get("text", "")) for item in sentence if isinstance(item, dict)).strip()
        return ""

    def _recognize_aliyun_realtime(self, timeout_sec):
        if Recognition is None or dashscope is None:
            return None
        api_key = self._dashscope_api_key()
        if not api_key:
            return None
        dashscope.api_key = api_key

        model = os.getenv("AQUA_ASR_MODEL", "paraformer-realtime-v2").strip() or "paraformer-realtime-v2"
        min_voice_rms = int(os.getenv("AQUA_MIC_MIN_RMS", "120"))
        silence_ms = int(os.getenv("AQUA_VOICE_SILENCE_MS", "900"))
        chunk_ms = int(os.getenv("AQUA_VOICE_CHUNK_MS", "100"))
        sample_rate = 16000
        sample_width = 2
        chunk_bytes = int(sample_rate * sample_width * chunk_ms / 1000)
        final_text = {"value": ""}
        opened = threading.Event()
        completed = threading.Event()
        error_holder = {"error": None}

        controller = self

        class _RealtimeCallback(RecognitionCallback):
            def on_open(self):
                opened.set()

            def on_event(self, result):
                sentence = getattr(result, "get_sentence", lambda: None)()
                text = controller._sentence_text(sentence)
                if text:
                    final_text["value"] = text
                    controller.partial_recognized.emit(text)

            def on_complete(self):
                completed.set()

            def on_error(self, result):
                error_holder["error"] = str(result)
                completed.set()

        rec = Recognition(model=model, callback=_RealtimeCallback(), format="pcm", sample_rate=sample_rate)
        proc = None
        try:
            rec.start()
            opened.wait(timeout=5)
            cmd = ["arecord", "-q"]
            record_device = self._preferred_arecord_device()
            if record_device:
                cmd.extend(["-D", record_device])
            cmd.extend(["-t", "raw", "-f", "S16_LE", "-r", str(sample_rate), "-c", "1"])
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

            started = False
            last_voice_ts = time.time()
            deadline = time.time() + max(3, timeout_sec)
            while self.running and time.time() < deadline:
                chunk = proc.stdout.read(chunk_bytes) if proc.stdout else b""
                if not chunk:
                    break
                rms = float(_pcm_rms(chunk, sample_width))
                self.level_changed.emit(min(1.0, rms / 3200.0))
                if rms >= min_voice_rms:
                    started = True
                    last_voice_ts = time.time()
                try:
                    rec.send_audio_frame(chunk)
                except Exception as exc:
                    if "stopped" in str(exc).lower():
                        break
                    raise
                if started and (time.time() - last_voice_ts) * 1000 >= silence_ms:
                    break

            try:
                rec.stop()
            except Exception as exc:
                if "stopped" not in str(exc).lower():
                    raise
            completed.wait(timeout=3)
            text = final_text["value"].strip()
            if text:
                return text
            if error_holder["error"]:
                print(f"阿里云实时语音识别失败：{error_holder['error']}")
            return None
        except Exception as exc:
            print(f"阿里云实时语音识别失败：{type(exc).__name__}: {exc}")
            try:
                if getattr(rec, "_running", False):
                    rec.stop()
            except Exception:
                pass
            return None
        finally:
            if proc is not None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

    def _recognize_speech(self, recognizer, audio, wav_path=None):
        engine = os.getenv("AQUA_ASR_ENGINE", "aliyun").strip().lower()
        temp_wav = None
        try:
            use_wav = wav_path
            if use_wav is None and audio is not None:
                temp_wav = self._write_audio_to_wav(audio)
                use_wav = temp_wav
            if engine in {"auto", "aliyun", "dashscope"}:
                text = self._recognize_aliyun_wav(use_wav) if use_wav else None
                if text:
                    return text
                if engine in {"aliyun", "dashscope"}:
                    raise RuntimeError("阿里云语音识别不可用，请安装dashscope并检查DASHSCOPE_API_KEY/AQUA_LLM_API_KEY")
            if engine in {"auto", "vosk"}:
                use_wav = wav_path
                if use_wav is None and audio is not None:
                    temp_wav = self._write_audio_to_wav(audio)
                    use_wav = temp_wav
                text = self._recognize_vosk_wav(use_wav) if use_wav else None
                if text:
                    return text
                if engine == "vosk":
                    raise RuntimeError("Vosk离线识别不可用，请安装vosk并配置AQUA_VOSK_MODEL_PATH")
            if engine == "google":
                if recognizer is None or audio is None:
                    raise RuntimeError("Google 识别需要 SpeechRecognition/PyAudio")
                if shutil.which("flac") is None:
                    raise RuntimeError("缺少 flac，请执行：sudo apt install -y flac")
                return recognizer.recognize_google(audio, language="zh-CN")
            raise RuntimeError("语音识别失败：阿里云和离线Vosk均未返回文本")
        except Exception as exc:
            if sr is not None and isinstance(exc, sr.RequestError):
                raise RuntimeError(f"在线语音识别请求失败：{exc}")
            raise
        finally:
            if temp_wav:
                try:
                    os.remove(temp_wav)
                except Exception:
                    pass

    def _should_use_camera(self, text):
        return any(key in text for key in ("摄像头", "画面", "图片", "图像", "看到", "看看", "识别一下", "观察"))

    def _speak(self, text, prefer_wakeup_file=False):
        if prefer_wakeup_file:
            wake_audio = self._find_wakeup_audio()
            if wake_audio and self._play_audio_file(wake_audio):
                return
        if shutil.which("espeak-ng"):
            try:
                subprocess.run(
                    ["espeak-ng", "-v", "zh", "-s", "160", text],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=8,
                )
                return
            except Exception:
                pass
        if shutil.which("espeak"):
            try:
                subprocess.run(
                    ["espeak", "-s", "160", text],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=8,
                )
            except Exception:
                pass

    def _parse_command(self, text):
        t = text.replace(" ", "").replace("，", "").replace("。", "").upper()
        cn_digits = {
            "一": "1",
            "幺": "1",
            "二": "2",
            "两": "2",
            "三": "3",
            "四": "4",
            "五": "5",
            "六": "6",
            "七": "7",
            "八": "8",
        }
        for cn, digit in cn_digits.items():
            t = t.replace(cn, digit)

        if any(key in t for key in ("全部关闭", "全部关掉", "全关", "关闭全部", "关闭所有", "关掉所有", "所有关闭")):
            return {"action": "all_off"}

        on_words = ("打开", "开启", "启动", "开起", "开一下", "开")
        off_words = ("关闭", "关掉", "停止", "停掉", "断开", "关一下", "关")
        has_on = any(word in t for word in on_words)
        has_off = any(word in t for word in off_words)
        if not (has_on or has_off):
            return None

        channel_patterns = [
            r"CH([1-8])",
            r"([1-8])号",
            r"第([1-8])路",
            r"([1-8])路",
            r"继电器([1-8])",
            r"([1-8])继电器",
            r"通道([1-8])",
            r"([1-8])通道",
            r"([1-8])",
        ]
        channel = None
        for pattern in channel_patterns:
            m = re.search(pattern, t)
            if m:
                channel = int(m.group(1))
                break
        if channel is None:
            return None

        # If both appear, prefer the last action word in the spoken sentence.
        last_on = max((t.rfind(word) for word in on_words), default=-1)
        last_off = max((t.rfind(word) for word in off_words), default=-1)
        state = last_on > last_off
        return {"action": "relay", "channel": channel, "state": state}
        return None

    def _run(self, timeout_sec):
        self.status.emit(TXT["voice_wakeup"])
        self._speak(TXT["voice_wakeup"], prefer_wakeup_file=True)
        if not self.running:
            return
        audio_wav_path = None
        try:
            text = None
            realtime_enabled = os.getenv("AQUA_ASR_REALTIME", "1").strip().lower() not in {"0", "false", "no"}
            if realtime_enabled and shutil.which("arecord") and Recognition is not None and dashscope is not None:
                self.status.emit(f"{TXT['voice_listening']}（实时识别）")
                text = self._recognize_aliyun_realtime(timeout_sec)

            if text is None:
                self.status.emit(TXT["voice_listening"])
                recog = sr.Recognizer() if sr is not None else None
                audio = None
                mic_exc = None
                min_voice_rms = int(os.getenv("AQUA_MIC_MIN_RMS", "120"))
                if sr is not None:
                    try:
                        mic_index = self._preferred_microphone_index()
                        mic_kwargs = {"device_index": mic_index} if mic_index is not None else {}
                        with sr.Microphone(**mic_kwargs) as source:
                            recog.adjust_for_ambient_noise(source, duration=0.4)
                            energy_gate = max(150.0, recog.energy_threshold * 0.65)
                            max_chunks = int((timeout_sec * source.SAMPLE_RATE) / source.CHUNK)
                            silence_limit = max(8, int((0.9 * source.SAMPLE_RATE) / source.CHUNK))
                            chunks = []
                            speaking = False
                            silence_chunks = 0
                            peak_rms = 0

                            for _ in range(max_chunks):
                                if not self.running:
                                    break
                                buf = source.stream.read(source.CHUNK)
                                chunks.append(buf)
                                rms = float(_pcm_rms(buf, source.SAMPLE_WIDTH))
                                peak_rms = max(peak_rms, int(rms))
                                level = min(1.0, rms / 3200.0)
                                self.level_changed.emit(level)

                                if rms >= energy_gate:
                                    speaking = True
                                    silence_chunks = 0
                                elif speaking:
                                    silence_chunks += 1
                                    if silence_chunks >= silence_limit:
                                        break

                            if peak_rms >= min_voice_rms:
                                audio = sr.AudioData(b"".join(chunks), source.SAMPLE_RATE, source.SAMPLE_WIDTH)
                            else:
                                mic_exc = RuntimeError(f"PyAudio录音音量过低，峰值RMS={peak_rms}")
                    except Exception as exc:
                        mic_exc = exc

                # Fallback when PyAudio/mic stream is unavailable:
                # record with arecord and recognize directly from wav.
                if audio is None and shutil.which("arecord"):
                    self.status.emit(f"{TXT['voice_listening']}（arecord 兜底）")
                    fd, wav_path = tempfile.mkstemp(prefix="aqua_voice_", suffix=".wav")
                    os.close(fd)
                    try:
                        cmd = [
                            "arecord",
                            "-q",
                        ]
                        record_device = self._preferred_arecord_device()
                        if record_device:
                            cmd.extend(["-D", record_device])
                        cmd.extend([
                            "-d",
                            str(max(3, min(10, int(timeout_sec)))),
                            "-f",
                            "S16_LE",
                            "-r",
                            "16000",
                            "-c",
                            "1",
                            wav_path,
                        ])
                        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout_sec + 2)
                        audio_wav_path = wav_path
                        self.level_changed.emit(0.45)
                        if sr is not None and recog is not None:
                            with sr.AudioFile(wav_path) as source:
                                audio = recog.record(source)
                    except Exception:
                        try:
                            os.remove(wav_path)
                        except Exception:
                            pass
                        raise

                if audio is None and audio_wav_path is None:
                    if mic_exc is not None:
                        raise RuntimeError(f"麦克风不可用：{mic_exc}")
                    raise RuntimeError("未能获取语音输入")
                text = self._recognize_speech(recog, audio, audio_wav_path)

            if not text:
                raise RuntimeError("没有识别到有效语音")
            self.level_changed.emit(0.0)
            self.recognized.emit(text)
            cmd = self._parse_command(text)
            if cmd is not None:
                self.parsed_command.emit(cmd)
                self.status.emit(TXT["voice_cmd_exec"])
            else:
                if self.llm_provider is not None:
                    self.status.emit(TXT["voice_thinking"])
                    image_path = None
                    if self.image_provider is not None and self._should_use_camera(text):
                        try:
                            image_path = self.image_provider()
                        except Exception:
                            image_path = None
                    voice_search = os.getenv("AQUA_VOICE_LLM_ENABLE_SEARCH", "0").strip().lower() in {"1", "true", "yes", "on"}
                    llm_resp = self.llm_provider.chat(text, image_path=image_path, enable_search=(image_path is None and voice_search))
                    if image_path:
                        try:
                            os.remove(image_path)
                        except Exception:
                            pass
                    if llm_resp:
                        self.answered.emit(llm_resp)
                        self.status.emit(TXT["voice_answered"])
                        self._speak(llm_resp[:120])
                        return
                self.status.emit(TXT["voice_no_command"])
        except Exception as exc:
            self.level_changed.emit(0.0)
            self.status.emit(f"{TXT['voice_no_command']}：{exc}")
        finally:
            try:
                if "audio_wav_path" in locals() and audio_wav_path:
                    os.remove(audio_wav_path)
            except Exception:
                pass
            self.level_changed.emit(0.0)
            self.running = False


class VoiceEffectOverlay(QWidget):
    closed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.phase = 0.0
        self.live_level = 0.0
        self.status_text = TXT["voice_idle"]
        self.result_text = ""
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(40)
        self.auto_close_timer = QTimer(self)
        self.auto_close_timer.setSingleShot(True)
        self.auto_close_timer.timeout.connect(self.close)
        self.auto_close_timer.start(15000)

    def set_status(self, text):
        self.status_text = text
        self.update()

    def set_result(self, text):
        self.result_text = text
        self.update()

    def set_level(self, level):
        try:
            self.live_level = max(0.0, min(1.0, float(level)))
        except Exception:
            self.live_level = 0.0
        self.update()

    def _tick(self):
        self.phase += 0.22
        self.update()

    def mousePressEvent(self, event):
        self.close()

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), QColor(8, 12, 30, 236))

        w = self.width()
        h = self.height()
        center_y = h * 0.58
        start_x = int(w * 0.16)
        end_x = int(w * 0.84)
        width = max(end_x - start_x, 1)

        colors = ["#4dd0e1", "#7c4dff", "#00e676", "#40c4ff"]
        amp_boost = 1.0 + self.live_level * 1.8
        amps = [16 * amp_boost, 24 * amp_boost, 18 * amp_boost, 12 * amp_boost]
        freqs = [2.3, 1.8, 2.9, 3.4]

        for i, color in enumerate(colors):
            painter.setPen(QPen(QColor(color), 3))
            prev = None
            for x in range(start_x, end_x):
                t = (x - start_x) / width
                y = center_y + amps[i] * (1.0 - abs(2 * t - 1)) * math.sin(
                    (t * freqs[i] * 6.28318) + self.phase + i * 0.8
                )
                p = QPointF(x, y)
                if prev is not None:
                    painter.drawLine(prev, p)
                prev = p

        painter.setPen(QPen(QColor("#e6eefc")))
        painter.setFont(QFont("Noto Sans CJK SC", 18, QFont.Bold))
        painter.drawText(self.rect().adjusted(0, 12, 0, 0), Qt.AlignHCenter | Qt.AlignTop, TXT["voice_title"])
        painter.setFont(QFont("Noto Sans CJK SC", 12))
        painter.drawText(self.rect().adjusted(24, 0, -24, -18), Qt.AlignHCenter | Qt.AlignBottom, self.status_text)
        if self.result_text:
            painter.setFont(QFont("Noto Sans CJK SC", 11))
            painter.setPen(QPen(QColor("#b9d3ff")))
            painter.drawText(self.rect().adjusted(24, h - 88, -24, -42), Qt.AlignCenter, self.result_text[:80])


class AquaponicsQtWindow(QMainWindow):
    ai_answer_ready = pyqtSignal(str, str)
    ai_answer_error = pyqtSignal(str)
    remote_relay_requested = pyqtSignal(int, bool)
    remote_all_off_requested = pyqtSignal()
    wifi_configured = pyqtSignal(bool, str)
    wifi_scan_ready = pyqtSignal(list, str)

    def __init__(self, fullscreen=False):
        super().__init__()
        self.setWindowTitle(TXT["window_title"])
        self.resize(1250, 760)
        self.setMinimumSize(1024, 620)

        self.level_sensor = None
        self.temp_sensor = None
        self.relay = None
        self.worker_thread = None
        self.worker = None
        self.monitoring = False
        self.camera_capture = None
        self.camera_timer = None
        self.camera_device = None
        self.camera_snapshot_path = os.path.join(tempfile.gettempdir(), "aquaponics_camera.jpg")
        self.camera_process = None
        self.camera_frame_buffer = bytearray()
        self.camera_frame_size = CAMERA_WIDTH * CAMERA_HEIGHT * 3

        self.warned_alert_keys = set()
        self.alert_events = []
        self.virtual_keyboard_process = None
        self.ai_input_language = "zh"
        self.ai_pinyin_buffer = ""
        self.ai_pinyin_suffix = ""
        self.ai_candidate_page = 0
        self.ai_candidate_cache = []
        self.wifi_scan_password = ""
        self.latest_data = {}
        self.remote_api = None

        self.relay_states = {i: False for i in range(1, 9)}
        self.relay_tiles = {}
        self.relay_status_summary = {}

        self.metric_titles = {
            "level": "\u6db2\u4f4d",
            "temp": "\u6c34\u6e29",
            "flow": "\u6d41\u901f",
            "total_flow": "\u7d2f\u8ba1\u6d41\u91cf",
        }
        self.current_trend_key = "temp"
        self.current_window_minutes = 60
        self.voice_overlay = None
        self.last_voice_text = ""
        self.ui_config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), UI_CONFIG_NAME)
        self.ui_config = self._load_ui_config()
        self.user_lexicon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "user_lexicon.json")
        self.user_lexicon = self._load_user_lexicon()
        self.home_title_text = self.ui_config.get("home_title", TXT["header_title"]).strip() or TXT["header_title"]
        self._close_confirmed = False

        db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aquaponics_data.db")
        self.store = DataStore(db_path)
        self.db_path = db_path
        self.llm_provider = self._build_llm_provider()
        self.voice_controller = VoiceCommandController(self.llm_provider, image_provider=self.capture_camera_snapshot_for_ai)
        self.voice_controller.status.connect(self.on_voice_status)
        self.voice_controller.partial_recognized.connect(self.on_voice_partial_recognized)
        self.voice_controller.recognized.connect(self.on_voice_recognized)
        self.voice_controller.answered.connect(self.on_voice_answered)
        self.voice_controller.parsed_command.connect(self.on_voice_command)
        self.voice_controller.level_changed.connect(self.on_voice_level_changed)
        self.ai_answer_ready.connect(self.on_ai_answer_ready)
        self.ai_answer_error.connect(self.on_ai_answer_error)
        self.wifi_configured.connect(self.on_wifi_configured)
        self.wifi_scan_ready.connect(self.render_wifi_networks)
        self.remote_relay_requested.connect(lambda ch, state: self.set_relay(ch, state, source="remote", show_errors=False))
        self.remote_all_off_requested.connect(lambda: self.all_relays_off(source="remote", show_errors=False))

        self._build_ui()
        QApplication.instance().installEventFilter(self)
        self._apply_style()
        self._init_devices()
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.update_system_status)
        self.status_timer.start(5000)
        self.update_system_status()
        self.start_camera()
        self.start_remote_api()
        QTimer.singleShot(600, self.start_monitor)
        if fullscreen:
            self.showFullScreen()

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(240)
        self.sidebar_layout = QVBoxLayout(self.sidebar)
        self.sidebar_layout.setContentsMargins(12, 16, 12, 16)
        self.sidebar_layout.setSpacing(8)
        root_layout.addWidget(self.sidebar, 0)

        self.content_wrap = QWidget()
        self.content_layout = QVBoxLayout(self.content_wrap)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.addWidget(self.content_wrap, 1)

        self._build_sidebar()
        self._build_global_header()
        self._build_pages()

    def _build_global_header(self):
        self.global_header = QFrame()
        self.global_header.setObjectName("globalHeader")
        header_layout = QHBoxLayout(self.global_header)
        header_layout.setContentsMargins(18, 12, 18, 8)
        header_layout.setSpacing(12)

        self.global_title_label = QLabel(self.home_title_text)
        self.global_title_label.setObjectName("globalTitle")
        self.home_title_label = self.global_title_label
        header_layout.addWidget(self.global_title_label)
        header_layout.addStretch(1)

        self.global_wifi_btn = QPushButton("WiFi")
        self.global_wifi_btn.setObjectName("globalWifiBtn")
        self.global_wifi_btn.setIcon(self._make_wifi_icon())
        self.global_wifi_btn.setIconSize(QSize(22, 22))
        self.global_wifi_btn.setMinimumHeight(38)
        self.global_wifi_btn.clicked.connect(self.open_wifi_config_dialog)
        header_layout.addWidget(self.global_wifi_btn, 0, Qt.AlignVCenter)

        self.global_alert_btn = QPushButton(TXT["alert_none"])
        self.global_alert_btn.setObjectName("globalAlertBtn")
        self.global_alert_btn.setProperty("state", "ok")
        self.global_alert_btn.setMinimumHeight(38)
        self.global_alert_btn.clicked.connect(lambda: self.goto_page(PAGE_ALERT))
        header_layout.addWidget(self.global_alert_btn, 0, Qt.AlignVCenter)

        self.min_btn = QPushButton("—")
        self.min_btn.setObjectName("minBtn")
        self.min_btn.setFixedSize(46, 38)
        self.min_btn.clicked.connect(self.showMinimized)
        header_layout.addWidget(self.min_btn, 0, Qt.AlignVCenter)

        self.exit_btn = QPushButton("✕")
        self.exit_btn.setObjectName("exitBtn")
        self.exit_btn.setFixedSize(46, 38)
        self.exit_btn.clicked.connect(self.request_close)
        header_layout.addWidget(self.exit_btn, 0, Qt.AlignVCenter)

        self.content_layout.addWidget(self.global_header, 0)

    def _make_wifi_icon(self):
        pix = QPixmap(24, 24)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor("#0f5f6b"), 2)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawArc(3, 5, 18, 14, 35 * 16, 110 * 16)
        painter.drawArc(6, 9, 12, 9, 35 * 16, 110 * 16)
        painter.drawArc(9, 13, 6, 5, 35 * 16, 110 * 16)
        painter.setBrush(QColor("#0f5f6b"))
        painter.drawEllipse(10, 18, 4, 4)
        painter.end()
        return QIcon(pix)

    def _build_sidebar(self):
        top = QHBoxLayout()
        self.logo_btn = QPushButton("A")
        self.logo_btn.setObjectName("logoBtn")
        self.logo_btn.setFixedSize(44, 44)
        self.logo_btn.clicked.connect(self.open_voice_overlay)
        self._apply_logo_icon()
        top.addWidget(self.logo_btn, 0, Qt.AlignLeft)
        top.addStretch(1)
        self.sidebar_layout.addLayout(top)

        self.sidebar_layout.addSpacing(18)

        self.nav_sub_wrap = QWidget()
        self.nav_sub_layout = QVBoxLayout(self.nav_sub_wrap)
        self.nav_sub_layout.setContentsMargins(0, 0, 0, 0)
        self.nav_sub_layout.setSpacing(8)
        self.sidebar_layout.addWidget(self.nav_sub_wrap)

        self.nav_items = [
            ("home", TXT["menu_home"], PAGE_HOME),
            ("control", TXT["menu_device"], PAGE_DEVICE),
            ("ai", TXT["menu_ai"], PAGE_AI),
            ("log", TXT["menu_log"], PAGE_LOG),
            ("data", TXT["menu_data"], PAGE_DATA),
            ("camera", TXT["menu_camera"], PAGE_CAMERA),
            ("setting", TXT["menu_setting"], PAGE_SETTING),
        ]

        self.nav_buttons = {}
        for icon, label, page in self.nav_items:
            btn = QPushButton(label)
            btn.setObjectName("navSubBtn")
            btn.setMinimumHeight(42)
            btn.setIcon(self._make_nav_icon(icon))
            btn.setIconSize(QSize(22, 22))
            btn.clicked.connect(lambda _, p=page: self.goto_page(p))
            self.nav_sub_layout.addWidget(btn)
            self.nav_buttons[page] = btn

        self.sidebar_layout.addStretch(1)

    def _make_nav_icon(self, kind):
        pix = QPixmap(24, 24)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor("#f7fbff"), 2)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        if kind == "home":
            painter.drawLine(4, 12, 12, 5)
            painter.drawLine(12, 5, 20, 12)
            painter.drawRect(7, 12, 10, 8)
            painter.drawLine(11, 20, 11, 16)
        elif kind == "control":
            painter.drawEllipse(5, 5, 14, 14)
            painter.drawLine(12, 3, 12, 8)
            painter.drawLine(12, 16, 12, 21)
            painter.drawLine(3, 12, 8, 12)
            painter.drawLine(16, 12, 21, 12)
        elif kind == "ai":
            painter.drawRoundedRect(5, 5, 14, 12, 4, 4)
            painter.drawLine(9, 17, 7, 21)
            painter.drawEllipse(8, 10, 1, 1)
            painter.drawEllipse(15, 10, 1, 1)
        elif kind == "alert":
            painter.drawLine(12, 4, 21, 20)
            painter.drawLine(21, 20, 3, 20)
            painter.drawLine(3, 20, 12, 4)
            painter.drawLine(12, 9, 12, 14)
            painter.drawPoint(12, 17)
        elif kind == "log":
            painter.drawRoundedRect(6, 4, 12, 16, 2, 2)
            painter.drawLine(9, 9, 15, 9)
            painter.drawLine(9, 13, 15, 13)
            painter.drawLine(9, 17, 13, 17)
        elif kind == "data":
            painter.drawLine(4, 19, 21, 19)
            painter.drawLine(4, 19, 4, 5)
            painter.drawLine(6, 16, 10, 12)
            painter.drawLine(10, 12, 14, 14)
            painter.drawLine(14, 14, 20, 7)
            painter.setBrush(QColor("#f7fbff"))
            for x, y in [(6, 16), (10, 12), (14, 14), (20, 7)]:
                painter.drawEllipse(x - 2, y - 2, 4, 4)
        elif kind == "camera":
            painter.drawRoundedRect(4, 7, 16, 11, 2, 2)
            painter.drawRect(7, 5, 5, 2)
            painter.drawEllipse(10, 9, 6, 6)
        else:
            painter.drawEllipse(5, 5, 14, 14)
            painter.drawEllipse(10, 10, 4, 4)
            for x1, y1, x2, y2 in [(12, 2, 12, 5), (12, 19, 12, 22), (2, 12, 5, 12), (19, 12, 22, 12)]:
                painter.drawLine(x1, y1, x2, y2)
        painter.end()
        return QIcon(pix)

    def _build_pages(self):
        self.stack = QStackedWidget()
        self.content_layout.addWidget(self.stack)

        self.home_page = QWidget()
        self.device_page = QWidget()
        self.ai_page = QWidget()
        self.log_page = QWidget()
        self.data_page = QWidget()
        self.camera_page = QWidget()
        self.setting_page = QWidget()
        self.trend_page = QWidget()
        self.alert_page = QWidget()

        self.stack.addWidget(self.home_page)
        self.stack.addWidget(self.device_page)
        self.stack.addWidget(self.ai_page)
        self.stack.addWidget(self.log_page)
        self.stack.addWidget(self.data_page)
        self.stack.addWidget(self.camera_page)
        self.stack.addWidget(self.setting_page)
        self.stack.addWidget(self.trend_page)
        self.stack.addWidget(self.alert_page)

        self._build_home_page()
        self._build_device_page()
        self._build_ai_page()
        self._build_log_page()
        self._build_data_page()
        self._build_camera_page()
        self._build_setting_page()
        self._build_trend_page()
        self._build_alert_page()

    def _page_header(self, parent_layout, title_text):
        row = QHBoxLayout()
        title = QLabel(title_text)
        title.setObjectName("pageTitle")
        row.addWidget(title)
        row.addStretch(1)
        parent_layout.addLayout(row)

    def _enable_touch_scroll(self, scroll):
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setAttribute(Qt.WA_AcceptTouchEvents, True)
        scroll.viewport().setAttribute(Qt.WA_AcceptTouchEvents, True)
        QScroller.grabGesture(scroll.viewport(), QScroller.TouchGesture)
        QScroller.grabGesture(scroll.viewport(), QScroller.LeftMouseButtonGesture)
        props = QScroller.scroller(scroll.viewport()).scrollerProperties()
        props.setScrollMetric(QScrollerProperties.DragStartDistance, 0.006)
        props.setScrollMetric(QScrollerProperties.MaximumVelocity, 0.45)
        QScroller.scroller(scroll.viewport()).setScrollerProperties(props)

    def _make_status_scroll_page(self, widget):
        scroll = QScrollArea()
        scroll.setObjectName("statusScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(widget)
        self._enable_touch_scroll(scroll)
        return scroll

    def _build_home_page(self):
        outer = QVBoxLayout(self.home_page)
        outer.setContentsMargins(16, 8, 16, 14)
        outer.setSpacing(12)

        top = QGridLayout()
        top.setHorizontalSpacing(12)
        top.setVerticalSpacing(12)
        outer.addLayout(top)

        self.level_card = ClickableMetricCard("level", "\u6db2\u4f4d", "m / \u8bbe\u5907\u5355\u4f4d")
        self.temp_card = ClickableMetricCard("temp", "\u6c34\u6e29", "\u2103")
        self.flow_card = ClickableMetricCard("flow", "\u6d41\u901f", "L/min")
        self.total_flow_card = ClickableMetricCard("total_flow", "\u7d2f\u8ba1\u6d41\u91cf", "L")
        for card in [self.level_card, self.temp_card, self.flow_card, self.total_flow_card]:
            card.clicked.connect(self.open_trend_page)
        top.addWidget(self.level_card, 0, 0)
        top.addWidget(self.temp_card, 0, 1)
        top.addWidget(self.flow_card, 0, 2)
        top.addWidget(self.total_flow_card, 0, 3)

        lower = QHBoxLayout()
        lower.setSpacing(14)
        outer.addLayout(lower, 1)

        overview_group = QGroupBox(TXT["status_overview"])
        overview_layout = QVBoxLayout(overview_group)
        overview_layout.setContentsMargins(12, 16, 12, 12)
        overview_layout.setSpacing(8)
        pager = QHBoxLayout()
        pager.setSpacing(8)
        self.status_prev_btn = QPushButton("<")
        self.status_next_btn = QPushButton(">")
        self.status_prev_btn.setObjectName("pagerBtn")
        self.status_next_btn.setObjectName("pagerBtn")
        self.status_prev_btn.setFixedSize(34, 30)
        self.status_next_btn.setFixedSize(34, 30)
        self.status_page_label = QLabel(TXT["system_status_page"])
        self.status_page_label.setObjectName("statusPageLabel")
        self.status_page_label.setAlignment(Qt.AlignCenter)
        self.status_prev_btn.clicked.connect(lambda: self.flip_status_page(-1))
        self.status_next_btn.clicked.connect(lambda: self.flip_status_page(1))
        pager.addWidget(self.status_prev_btn)
        pager.addWidget(self.status_page_label, 1)
        pager.addWidget(self.status_next_btn)
        overview_layout.addLayout(pager)

        self.status_stack = QStackedWidget()
        self.status_stack.setObjectName("statusStack")
        sys_page = QWidget()
        sys_layout = QGridLayout(sys_page)
        sys_layout.setContentsMargins(4, 6, 4, 4)
        sys_layout.setHorizontalSpacing(10)
        sys_layout.setVerticalSpacing(7)
        self.net_status_val = QLabel(TXT["unknown"])
        self.signal_strength_val = QLabel("--")
        self.cpu_usage_val = QLabel("--")
        self.mem_used_val = QLabel("--")
        self.mem_free_val = QLabel("--")
        self.camera_status_val = QLabel(TXT["unknown"])
        for row, (title, value) in enumerate([
            (TXT["net_status"], self.net_status_val),
            (TXT["signal_strength"], self.signal_strength_val),
            (TXT["cpu_usage"], self.cpu_usage_val),
            (TXT["mem_used"], self.mem_used_val),
            (TXT["tf_storage"], self.mem_free_val),
            (TXT["camera_status"], self.camera_status_val),
        ]):
            title_label = QLabel(title)
            title_label.setObjectName("statusTitle")
            value.setObjectName("statusValue")
            value.setWordWrap(True)
            sys_layout.addWidget(title_label, row, 0)
            sys_layout.addWidget(value, row, 1)
        self.status_stack.addWidget(self._make_status_scroll_page(sys_page))

        device_page = QWidget()
        status_layout = QGridLayout(device_page)
        status_layout.setContentsMargins(4, 6, 4, 4)
        status_layout.setHorizontalSpacing(14)
        status_layout.setVerticalSpacing(12)
        for i in range(1, 9):
            ch = QLabel(f"CH{i}")
            ch.setObjectName("relayChannel")
            st = QLabel(TXT["off"])
            st.setObjectName("relayStatusOff")
            self.relay_status_summary[i] = st
            r = (i - 1) // 2
            c = (i - 1) % 2
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            row.addWidget(ch)
            row.addWidget(st)
            row.addStretch(1)
            holder = QWidget()
            holder.setLayout(row)
            status_layout.addWidget(holder, r, c)
        self.status_stack.addWidget(self._make_status_scroll_page(device_page))

        safety_page = QWidget()
        safety_page_layout = QVBoxLayout(safety_page)
        safety_page_layout.setContentsMargins(4, 6, 4, 4)
        safety_page_layout.setSpacing(8)
        safety_title = QLabel(TXT["safety_interlock"])
        safety_title.setObjectName("safetyTitle")
        self.safety_low_level = QLabel()
        self.safety_flow_stop = QLabel()
        self.safety_remote_confirm = QLabel()
        for label in [self.safety_low_level, self.safety_flow_stop, self.safety_remote_confirm]:
            label.setObjectName("safetyPill")
            label.setWordWrap(True)
        safety_page_layout.addWidget(safety_title)
        safety_page_layout.addWidget(self.safety_low_level)
        safety_page_layout.addWidget(self.safety_flow_stop)
        safety_page_layout.addWidget(self.safety_remote_confirm)
        safety_page_layout.addStretch(1)
        self.status_stack.addWidget(self._make_status_scroll_page(safety_page))
        overview_layout.addWidget(self.status_stack, 1)
        lower.addWidget(overview_group, 3)

        quick_group = QGroupBox(TXT["quick_actions"])
        quick_layout = QVBoxLayout(quick_group)
        quick_layout.setContentsMargins(14, 18, 14, 12)
        quick_layout.setSpacing(10)
        quick_buttons = QGridLayout()
        quick_buttons.setHorizontalSpacing(16)
        quick_buttons.setVerticalSpacing(10)
        self.btn_one_key_pump = QPushButton(TXT["one_key_pump"])
        self.btn_one_key_aerator = QPushButton(TXT["one_key_aerator"])
        self.btn_quick_all_off = QPushButton(TXT["all_off"])
        self.btn_emergency_stop = QPushButton(TXT["emergency_stop"])
        self.btn_init_all = QPushButton(TXT["init_all_devices"])
        self.btn_emergency_stop.setObjectName("dangerBtn")
        self.btn_quick_all_off.setObjectName("warningBtn")
        for btn in [
            self.btn_one_key_pump,
            self.btn_one_key_aerator,
            self.btn_quick_all_off,
            self.btn_emergency_stop,
            self.btn_init_all,
        ]:
            btn.setMinimumHeight(42)
            btn.setMinimumWidth(116)
        self.btn_one_key_pump.clicked.connect(self.one_key_pump)
        self.btn_one_key_aerator.clicked.connect(self.one_key_aerator)
        self.btn_quick_all_off.clicked.connect(self.all_relays_off)
        self.btn_emergency_stop.clicked.connect(self.emergency_stop)
        self.btn_init_all.clicked.connect(self.initialize_all_devices)
        quick_buttons.addWidget(self.btn_one_key_pump, 0, 0)
        quick_buttons.addWidget(self.btn_one_key_aerator, 0, 1)
        quick_buttons.addWidget(self.btn_quick_all_off, 1, 0)
        quick_buttons.addWidget(self.btn_emergency_stop, 1, 1)
        quick_buttons.addWidget(self.btn_init_all, 2, 0, 1, 2)
        quick_layout.addLayout(quick_buttons)
        quick_layout.addStretch(1)
        lower.addWidget(quick_group, 2)

        home_alert_group = QGroupBox(TXT["alert_center"])
        home_alert_layout = QVBoxLayout(home_alert_group)
        home_alert_layout.setContentsMargins(12, 16, 12, 12)
        home_alert_layout.setSpacing(8)
        hint = QLabel(TXT["home_alert_hint"])
        hint.setObjectName("homeAlertHint")
        self.home_alert_view = QPlainTextEdit()
        self.home_alert_view.setReadOnly(True)
        self.home_alert_view.setObjectName("homeAlertView")
        self.home_alert_view.setPlainText(TXT["alert_empty"])
        home_alert_layout.addWidget(hint)
        home_alert_layout.addWidget(self.home_alert_view, 1)
        lower.addWidget(home_alert_group, 2)
        self.update_status_page_label()
        self.refresh_alert_center()

        footer = QHBoxLayout()
        footer.setSpacing(24)
        outer.addLayout(footer)
        self.btn_start = QPushButton(TXT["start"])
        self.btn_stop = QPushButton(TXT["stop"])
        self.btn_start.setToolTip("启动传感器实时采集")
        self.btn_stop.setToolTip("停止传感器实时采集，不影响继电器状态")
        for btn in [self.btn_start, self.btn_stop]:
            btn.setMinimumHeight(56)
            btn.setMinimumWidth(132)
            footer.addWidget(btn)
        self.btn_start.clicked.connect(self.start_monitor)
        self.btn_stop.clicked.connect(self.stop_monitor)
        self.footer_info = QLabel(TXT["last_update"] + "--")
        self.footer_info.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        footer.addWidget(self.footer_info, 1)

    def flip_status_page(self, direction):
        if not hasattr(self, "status_stack"):
            return
        count = self.status_stack.count()
        if count <= 0:
            return
        next_index = (self.status_stack.currentIndex() + direction) % count
        self.status_stack.setCurrentIndex(next_index)
        self.update_status_page_label()

    def update_status_page_label(self):
        if not hasattr(self, "status_page_label") or not hasattr(self, "status_stack"):
            return
        titles = [TXT["system_status_page"], TXT["device_status_page"], TXT["safety_interlock"]]
        index = self.status_stack.currentIndex()
        title = titles[index] if 0 <= index < len(titles) else TXT["status_overview"]
        self.status_page_label.setText(f"{title}  {index + 1}/{self.status_stack.count()}")

    def _build_device_page(self):
        outer = QVBoxLayout(self.device_page)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)
        self._page_header(outer, TXT["menu_device"])

        relay_group = QGroupBox(TXT["relay_control"])
        relay_layout = QGridLayout(relay_group)
        relay_layout.setHorizontalSpacing(12)
        relay_layout.setVerticalSpacing(12)
        outer.addWidget(relay_group, 1)

        for i in range(1, 9):
            tile = RelayTile(i)
            tile.switch.toggled.connect(lambda state, ch=i: self.set_relay(ch, state))
            self.relay_tiles[i] = tile
            row = (i - 1) // 4
            col = (i - 1) % 4
            relay_layout.addWidget(tile, row, col)

        ops = QHBoxLayout()
        off_btn = QPushButton(TXT["all_off"])
        off_btn.setMinimumHeight(44)
        off_btn.clicked.connect(self.all_relays_off)
        ops.addWidget(off_btn)
        ops.addStretch(1)
        outer.addLayout(ops)

    def _build_ai_page(self):
        outer = QVBoxLayout(self.ai_page)
        outer.setContentsMargins(22, 16, 22, 18)
        outer.setSpacing(10)
        self._page_header(outer, TXT["menu_ai"])

        self.ai_scroll = QScrollArea()
        self.ai_scroll.setObjectName("aiScroll")
        self.ai_scroll.setWidgetResizable(True)
        self.ai_scroll.setFrameShape(QFrame.NoFrame)
        self._enable_touch_scroll(self.ai_scroll)
        self.ai_messages_widget = QWidget()
        self.ai_messages_widget.setObjectName("aiMessages")
        self.ai_messages_layout = QVBoxLayout(self.ai_messages_widget)
        self.ai_messages_layout.setContentsMargins(90, 22, 90, 22)
        self.ai_messages_layout.setSpacing(14)
        self.ai_messages_layout.addStretch(1)
        self.ai_scroll.setWidget(self.ai_messages_widget)
        outer.addWidget(self.ai_scroll, 1)
        self.ai_pending_label = None
        self.add_ai_message("assistant", "你好，我是 AI 助手。可以问我设备运行、数据分析或日常问题。")

        control_row = QHBoxLayout()
        self.ai_camera_btn = QPushButton(TXT["ai_with_camera"])
        self.ai_camera_btn.setCheckable(True)
        self.ai_search_btn = QPushButton(TXT["ai_with_search"])
        self.ai_search_btn.setCheckable(True)
        self.ai_search_btn.setChecked(os.getenv("AQUA_LLM_ENABLE_SEARCH", "0").strip().lower() in {"1", "true", "yes", "on"})
        self.ai_keyboard_btn = QPushButton(TXT["ai_keyboard"])
        self.ai_lang_btn = QPushButton(TXT["ai_lang_zh"])
        self.ai_keyboard_btn.clicked.connect(self.show_virtual_keyboard)
        self.ai_lang_btn.clicked.connect(self.toggle_ai_input_language)
        control_row.addStretch(1)
        control_row.addWidget(self.ai_camera_btn)
        control_row.addWidget(self.ai_search_btn)
        control_row.addWidget(self.ai_keyboard_btn)
        control_row.addWidget(self.ai_lang_btn)
        outer.addLayout(control_row)

        input_row = QHBoxLayout()
        input_row.setSpacing(10)
        self.ai_question_edit = QLineEdit()
        self.ai_question_edit.setObjectName("aiQuestionEdit")
        self.ai_question_edit.setPlaceholderText(TXT["ai_input_placeholder"])
        self.ai_question_edit.setAttribute(Qt.WA_InputMethodEnabled, False)
        self.ai_question_edit.setInputMethodHints(Qt.ImhLatinOnly | Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase)
        self.ai_question_edit.returnPressed.connect(self.ask_ai_text)
        self.ai_question_edit.textEdited.connect(self.on_ai_question_text_edited)
        self.ai_question_edit.installEventFilter(self)
        self.ai_send_btn = QPushButton(TXT["ai_send"])
        self.ai_send_btn.setObjectName("aiSendBtn")
        self.ai_send_btn.setMinimumHeight(46)
        self.ai_send_btn.clicked.connect(self.ask_ai_text)
        input_row.addWidget(self.ai_question_edit, 1)
        input_row.addWidget(self.ai_send_btn)
        outer.addLayout(input_row)
        self._build_ai_keyboard_panel(outer)

    def _build_ai_keyboard_panel(self, parent_layout):
        self.ai_keyboard_panel = QFrame()
        self.ai_keyboard_panel.setObjectName("aiKeyboardPanel")
        keyboard_layout = QVBoxLayout(self.ai_keyboard_panel)
        keyboard_layout.setContentsMargins(10, 10, 10, 10)
        keyboard_layout.setSpacing(6)

        self.ai_candidate_bar = QFrame()
        self.ai_candidate_bar.setObjectName("aiCandidateBar")
        self.ai_candidate_layout = QHBoxLayout(self.ai_candidate_bar)
        self.ai_candidate_layout.setContentsMargins(8, 4, 8, 4)
        self.ai_candidate_layout.setSpacing(8)
        self.ai_candidate_bar.hide()
        keyboard_layout.addWidget(self.ai_candidate_bar)

        for keys in ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]:
            row = QHBoxLayout()
            row.setSpacing(6)
            row.addStretch(1)
            for key in keys:
                row.addWidget(self._make_ai_key_button(key))
            row.addStretch(1)
            keyboard_layout.addLayout(row)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        for label, action, stretch in [
            (TXT["ai_lang_zh"], "lang", 0),
            ("空格", "space", 1),
            ("退格", "backspace", 0),
            ("清空", "clear", 0),
            (TXT["ai_send"], "send", 0),
            ("收起", "hide", 0),
        ]:
            btn = QPushButton(label)
            btn.setObjectName("aiKeyWide")
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setMinimumHeight(46)
            if action == "space":
                btn.clicked.connect(lambda: self.handle_ai_keyboard_action("space"))
            elif action == "backspace":
                btn.clicked.connect(lambda: self.handle_ai_keyboard_action("backspace"))
            elif action == "clear":
                btn.clicked.connect(self.clear_ai_question_text)
            elif action == "send":
                btn.clicked.connect(self.ask_ai_text)
            elif action == "hide":
                btn.clicked.connect(lambda: self.ai_keyboard_panel.hide())
            elif action == "lang":
                self.ai_keyboard_lang_btn = btn
                btn.clicked.connect(self.toggle_ai_input_language)
            bottom.addWidget(btn, stretch)
        keyboard_layout.addLayout(bottom)
        self.ai_keyboard_panel.hide()
        parent_layout.addWidget(self.ai_keyboard_panel)

    def _make_ai_key_button(self, key):
        btn = QPushButton(key)
        btn.setObjectName("aiKeyBtn")
        btn.setFocusPolicy(Qt.NoFocus)
        btn.setFixedSize(50, 44)
        btn.clicked.connect(lambda _, k=key: self.handle_ai_keyboard_action("key", k))
        return btn

    def _build_log_page(self):
        outer = QVBoxLayout(self.log_page)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)
        self._page_header(outer, TXT["menu_log"])

        group = QGroupBox(TXT["log_title"])
        layout = QVBoxLayout(group)
        self.full_log_view = QPlainTextEdit()
        self.full_log_view.setReadOnly(True)
        layout.addWidget(self.full_log_view)
        outer.addWidget(group, 1)

    def _build_alert_page(self):
        outer = QVBoxLayout(self.alert_page)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)
        self._page_header(outer, TXT["alert_center"])

        summary = QHBoxLayout()
        summary.setSpacing(12)
        self.alert_active_label = QLabel("0")
        self.alert_sensor_label = QLabel("0")
        self.alert_comm_label = QLabel("0")
        self.alert_remote_label = QLabel("0")
        for title, label in [
            (TXT["alert_active"], self.alert_active_label),
            (TXT["sensor_anomaly"], self.alert_sensor_label),
            (TXT["comm_anomaly"], self.alert_comm_label),
            (TXT["remote_control"], self.alert_remote_label),
        ]:
            card = QFrame()
            card.setObjectName("alertSummaryCard")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(14, 12, 14, 12)
            t = QLabel(title)
            t.setObjectName("alertSummaryTitle")
            label.setObjectName("alertSummaryValue")
            layout.addWidget(t)
            layout.addWidget(label)
            summary.addWidget(card)
        outer.addLayout(summary)

        group = QGroupBox(TXT["alert_history"])
        layout = QVBoxLayout(group)
        self.alert_view = QPlainTextEdit()
        self.alert_view.setReadOnly(True)
        self.alert_view.setObjectName("alertView")
        self.alert_view.setPlainText(TXT["alert_empty"])
        layout.addWidget(self.alert_view)
        outer.addWidget(group, 1)

    def _build_data_page(self):
        outer = QVBoxLayout(self.data_page)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)
        self._page_header(outer, TXT["menu_data"])

        action_row = QHBoxLayout()
        self.data_refresh_btn = QPushButton(TXT["data_refresh"])
        self.data_refresh_btn.clicked.connect(self.refresh_data_page)
        self.data_clear_btn = QPushButton(TXT["data_clear"])
        self.data_clear_btn.clicked.connect(self.clear_database_with_warning)
        action_row.addWidget(self.data_refresh_btn)
        action_row.addWidget(self.data_clear_btn)
        action_row.addStretch(1)
        outer.addLayout(action_row)

        group = QGroupBox(TXT["data_title"])
        layout = QVBoxLayout(group)
        self.data_view = QPlainTextEdit()
        self.data_view.setReadOnly(True)
        layout.addWidget(self.data_view)
        outer.addWidget(group, 1)

    def _build_camera_page(self):
        outer = QVBoxLayout(self.camera_page)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)
        self._page_header(outer, TXT["menu_camera"])
        group = QGroupBox(TXT["camera_title"])
        layout = QVBoxLayout(group)
        self.camera_view = QLabel(TXT["camera_wait"])
        self.camera_view.setObjectName("cameraWait")
        self.camera_view.setAlignment(Qt.AlignCenter)
        self.camera_view.setMinimumSize(640, 360)
        self.camera_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(self.camera_view, 1)
        outer.addWidget(group, 1)

    def _build_setting_page(self):
        outer = QVBoxLayout(self.setting_page)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)
        self._page_header(outer, TXT["menu_setting"])
        group = QGroupBox(TXT["setting_title"])
        layout = QVBoxLayout(group)
        layout.addWidget(QLabel(TXT["setting_home_title_hint"]))
        title_row = QHBoxLayout()
        title_row.addWidget(QLabel(TXT["setting_home_title"]))
        self.home_title_edit = QLineEdit(self.home_title_text)
        self.home_title_edit.setMaxLength(40)
        title_row.addWidget(self.home_title_edit, 1)
        self.save_title_btn = QPushButton(TXT["save"])
        self.save_title_btn.setMinimumHeight(36)
        self.save_title_btn.clicked.connect(self.save_home_title)
        title_row.addWidget(self.save_title_btn)
        layout.addLayout(title_row)
        layout.addWidget(QLabel(f"{TXT['db_path']}{self.db_path}"))
        self.ports_label = QLabel(f"{TXT['ports']} {LEVEL_PORT or '--'}, {TEMP_PORT or '--'}, {RELAY_PORT or '--'}")
        layout.addWidget(self.ports_label)
        self.remote_api_label = QLabel("远程 API：未启动")
        self.remote_api_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.remote_api_label)
        layout.addStretch(1)
        outer.addWidget(group, 1)

    def _build_trend_page(self):
        outer = QVBoxLayout(self.trend_page)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        top = QHBoxLayout()
        home_btn = QPushButton(TXT["home_btn"])
        home_btn.setMinimumHeight(40)
        home_btn.clicked.connect(lambda: self.goto_page(PAGE_HOME))
        self.trend_title = QLabel("")
        self.trend_title.setObjectName("trendTitle")
        top.addWidget(home_btn, 0)
        top.addWidget(self.trend_title, 1)
        outer.addLayout(top)

        range_row = QHBoxLayout()
        range_row.addWidget(QLabel("\u65f6\u95f4\u7a97\u53e3\uff1a"))
        self.btn_10m = QPushButton(TXT["trend_10m"])
        self.btn_1h = QPushButton(TXT["trend_1h"])
        self.btn_1d = QPushButton(TXT["trend_1d"])
        for b in [self.btn_10m, self.btn_1h, self.btn_1d]:
            b.setCheckable(True)
            b.setMinimumHeight(36)
            range_row.addWidget(b)
        self.window_group = QButtonGroup(self)
        self.window_group.setExclusive(True)
        self.window_group.addButton(self.btn_10m, 10)
        self.window_group.addButton(self.btn_1h, 60)
        self.window_group.addButton(self.btn_1d, 1440)
        self.btn_1h.setChecked(True)
        self.window_group.buttonClicked[int].connect(self.change_window_minutes)
        range_row.addStretch(1)
        outer.addLayout(range_row)

        self.trend_chart = TrendChartWidget()
        outer.addWidget(self.trend_chart, 1)
        hint = QLabel(TXT["trend_hint"])
        hint.setObjectName("trendHint")
        outer.addWidget(hint)

    def toggle_sidebar(self):
        self.sidebar.setFixedWidth(240)

    def toggle_nav_group(self):
        self.nav_sub_wrap.show()

    def _sync_sidebar_mode(self):
        self.sidebar.setFixedWidth(240)
        self.nav_sub_wrap.show()
        for btn in self.nav_buttons.values():
            btn.show()

    def goto_page(self, idx):
        self.stack.setCurrentIndex(idx)
        if idx != PAGE_AI:
            self.hide_ai_keyboard()
        if idx == PAGE_DATA:
            self.refresh_data_page()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "ai_question_edit", None) and event.type() in {QEvent.FocusIn, QEvent.MouseButtonPress}:
            QTimer.singleShot(0, self.show_virtual_keyboard)
            return super().eventFilter(obj, event)
        if event.type() == QEvent.MouseButtonPress and self._should_hide_ai_keyboard(obj, event):
            self.hide_ai_keyboard()
        return super().eventFilter(obj, event)

    def _is_child_of(self, obj, parent):
        current = obj
        while current is not None:
            if current is parent:
                return True
            try:
                current = current.parent()
            except Exception:
                return False
        return False

    def _point_inside_widget(self, event, widget):
        try:
            point = widget.mapFromGlobal(event.globalPos())
            return widget.rect().contains(point)
        except Exception:
            return False

    def _should_hide_ai_keyboard(self, obj, event):
        if not hasattr(self, "ai_keyboard_panel") or not self.ai_keyboard_panel.isVisible():
            return False
        if obj is getattr(self, "ai_question_edit", None):
            return False
        if self._point_inside_widget(event, self.ai_keyboard_panel):
            return False
        if self._point_inside_widget(event, self.ai_question_edit):
            return False
        if self._is_child_of(obj, self.ai_keyboard_panel):
            return False
        return True

    def hide_ai_keyboard(self):
        if hasattr(self, "ai_keyboard_panel"):
            self.ai_keyboard_panel.hide()
        if hasattr(self, "ai_question_edit"):
            self.ai_question_edit.clearFocus()
        self.ai_pinyin_buffer = ""
        self.ai_pinyin_suffix = ""
        self.ai_candidate_page = 0
        self._update_ai_candidates()

    def on_ai_question_text_edited(self, text):
        if self.ai_input_language != "zh":
            self.ai_pinyin_buffer = ""
            self.ai_pinyin_suffix = ""
            self._update_ai_candidates()
            return
        match = re.search(r"([A-Za-z][A-Za-z ]{0,63})$", text)
        self.ai_pinyin_suffix = match.group(1) if match else ""
        self.ai_pinyin_buffer = self.ai_pinyin_suffix.lower() if match else ""
        self.ai_candidate_page = 0
        self._update_ai_candidates()

    def _desktop_env(self):
        env = os.environ.copy()
        env.setdefault("DISPLAY", ":0")
        env.setdefault("XAUTHORITY", "/home/rasp666/.Xauthority")
        uid = os.getuid() if hasattr(os, "getuid") else 1000
        env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
        env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus")
        return env

    def _set_system_input_language(self, language):
        try:
            env = self._desktop_env()
            if shutil.which("ibus"):
                engine = "libpinyin" if language == "zh" else "xkb:us::eng"
                subprocess.run(["ibus", "engine", engine], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, timeout=2)
                return True
            if shutil.which("fcitx5-remote"):
                subprocess.run(["fcitx5-remote", "-o" if language == "zh" else "-c"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, timeout=2)
                return True
            if shutil.which("fcitx-remote"):
                subprocess.run(["fcitx-remote", "-o" if language == "zh" else "-c"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, timeout=2)
                return True
        except Exception as exc:
            self.append_log(f"输入法切换失败：{exc}")
        return False

    def _send_system_key(self, key):
        if not shutil.which("xdotool"):
            return False
        try:
            self.ai_question_edit.setFocus()
            subprocess.run(
                ["xdotool", "key", "--clearmodifiers", key],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=self._desktop_env(),
                timeout=2,
            )
            return True
        except Exception as exc:
            self.append_log(f"屏幕键盘按键失败：{exc}")
            return False

    def _lazy_pinyin_engine(self):
        if hasattr(self, "_pinyin_engine_checked"):
            return getattr(self, "_pinyin_engine", None)
        self._pinyin_engine_checked = True
        self._pinyin_engine = None
        try:
            from Pinyin2Hanzi import DefaultDagParams, dag

            self._pinyin_engine = (DefaultDagParams(), dag)
        except Exception:
            self._pinyin_engine = None
        return self._pinyin_engine

    def _split_pinyin_syllables(self, raw):
        pinyin = re.sub(r"[^a-z]", "", (raw or "").lower())
        if not pinyin:
            return []
        syllables = [
            "zhuang", "chuang", "shuang", "zhang", "chang", "shang", "zhong", "chong", "sheng", "cheng",
            "uang", "iang", "iong", "ang", "eng", "ing", "ong",
            "zhai", "chai", "shai", "zhao", "chao", "shao", "zhou", "chou", "shou", "zhan", "chan", "shan",
            "zhen", "chen", "shen", "zhu", "chu", "shu", "zhi", "chi", "shi", "zhe", "che", "she",
            "bai", "bei", "bao", "ban", "ben", "bang", "beng", "bian", "biao", "bie", "bin", "bing", "bo", "bu",
            "cai", "cao", "can", "cen", "cang", "ceng", "cong", "cou", "cu", "cuan", "cui", "cun", "cuo",
            "dai", "dei", "dao", "dan", "den", "dang", "deng", "dian", "diao", "die", "ding", "diu", "dong", "dou", "du", "duan", "dui", "dun", "duo",
            "gai", "gei", "gao", "gan", "gen", "gang", "geng", "gong", "gou", "gua", "guai", "guan", "guang", "gui", "gun", "guo",
            "hai", "hei", "hao", "han", "hen", "hang", "heng", "hong", "hou", "hua", "huai", "huan", "huang", "hui", "hun", "huo",
            "jia", "jian", "jiang", "jiao", "jie", "jin", "jing", "jiong", "jiu", "juan", "jue", "jun",
            "kai", "kei", "kao", "kan", "ken", "kang", "keng", "kong", "kou", "kua", "kuai", "kuan", "kuang", "kui", "kun", "kuo",
            "lai", "lei", "lao", "lan", "lang", "leng", "lia", "lian", "liang", "liao", "lie", "lin", "ling", "liu", "long", "lou", "luan", "lue", "lun", "luo",
            "mai", "mei", "mao", "man", "men", "mang", "meng", "mian", "miao", "mie", "min", "ming", "miu", "mo", "mou", "mu",
            "nai", "nei", "nao", "nan", "nen", "nang", "neng", "nian", "niang", "niao", "nie", "nin", "ning", "niu", "nong", "nuan", "nue", "nuo",
            "pai", "pei", "pao", "pan", "pen", "pang", "peng", "pian", "piao", "pie", "pin", "ping", "po", "pou", "pu",
            "qia", "qian", "qiang", "qiao", "qie", "qin", "qing", "qiong", "qiu", "quan", "que", "qun",
            "ran", "ren", "rang", "reng", "rong", "rou", "ruan", "rui", "run", "ruo",
            "sai", "sao", "san", "sen", "sang", "seng", "song", "sou", "suan", "sui", "sun", "suo",
            "tai", "tei", "tao", "tan", "tang", "teng", "tian", "tiao", "tie", "ting", "tong", "tou", "tuan", "tui", "tun", "tuo",
            "wai", "wei", "wan", "wen", "wang", "weng", "wo", "wu",
            "xia", "xian", "xiang", "xiao", "xie", "xin", "xing", "xiong", "xiu", "xuan", "xue", "xun",
            "yan", "yang", "yao", "ye", "yin", "ying", "yong", "you", "yuan", "yue", "yun",
            "zan", "zen", "zang", "zeng", "zong", "zou", "zuan", "zui", "zun", "zuo",
            "ai", "an", "ao", "ba", "bo", "bi", "bu", "ca", "ce", "ci", "cu", "da", "de", "di", "du", "fa", "fo", "fu",
            "ga", "ge", "gu", "ha", "he", "hu", "ji", "ju", "ka", "ke", "ku", "la", "le", "li", "lu", "lv",
            "ma", "me", "mi", "mu", "na", "ne", "ni", "nu", "nv", "ou", "pa", "po", "pi", "pu", "qi", "qu",
            "re", "ri", "ru", "sa", "se", "si", "su", "ta", "te", "ti", "tu", "wa", "xi", "xu", "ya", "yi", "yo", "yu",
            "za", "ze", "zi", "zu", "a", "e", "o",
        ]
        idx = 0
        result = []
        while idx < len(pinyin):
            matched = None
            for syllable in syllables:
                if pinyin.startswith(syllable, idx):
                    matched = syllable
                    break
            if not matched:
                return []
            result.append("v" if matched == "lv" else matched)
            idx += len(matched)
        return result

    def clear_ai_question_text(self):
        self.ai_pinyin_buffer = ""
        self.ai_pinyin_suffix = ""
        self.ai_candidate_page = 0
        self.ai_question_edit.clear()
        self._update_ai_candidates()

    def _replace_ai_text_suffix(self, suffix, replacement):
        text = self.ai_question_edit.text()
        if suffix and text.endswith(suffix):
            self.ai_question_edit.setText(text[: -len(suffix)] + replacement)
        else:
            self.ai_question_edit.insert(replacement)

    def _domain_lexicon(self):
        return [
            ("一亩通", "yimutong", 1000),
            ("晨旭农业", "chenxunongye", 990),
            ("湖南晨旭农业科技有限公司", "hunanchenxunongyekejiyouxiangongsi", 980),
            ("鱼菜共生", "yucaigongsheng", 970),
            ("鱼菜共生系统", "yucaigongshengxitong", 965),
            ("智慧农业", "zhihuinongye", 950),
            ("智能农业", "zhinengnongye", 940),
            ("生态鲈鱼", "shengtailuyu", 930),
            ("加州鲈", "jiazhoulu", 920),
            ("鸭嘴鱼", "yazuiyu", 910),
            ("吊水鱼", "diaoshuiyu", 900),
            ("循环水养殖", "xunhuanshuiyangzhi", 890),
            ("立体种植", "litizhongzhi", 880),
            ("水质监测", "shuizhijiance", 870),
            ("溶氧", "rongyang", 860),
            ("氨氮", "andan", 850),
            ("亚硝酸盐", "yaxiaosuanyan", 840),
            ("pH值", "phzhi", 830),
            ("电导率", "diandaolv", 820),
            ("水温", "shuiwen", 810),
            ("水位", "shuiwei", 805),
            ("液位", "yewei", 800),
            ("流速", "liusu", 795),
            ("流量", "liuliang", 790),
            ("累计流量", "leijiliuliang", 785),
            ("水泵", "shuibeng", 780),
            ("增氧泵", "zengyangbeng", 775),
            ("增氧", "zengyang", 770),
            ("补光灯", "buguangdeng", 760),
            ("投喂机", "touweiji", 750),
            ("继电器", "jidianqi", 740),
            ("水位传感器", "shuiweichuanganqi", 730),
            ("水温传感器", "shuiwenchuanganqi", 720),
            ("流量传感器", "liuliangchuanganqi", 710),
            ("树莓派", "shumeipai", 700),
            ("输入法", "shurufa", 690),
            ("Modbus", "modbus", 680),
            ("RS485", "rs485", 670),
            ("设备状态", "shebeizhuangtai", 660),
            ("系统状态", "xitongzhuangtai", 650),
            ("告警中心", "gaojingzhongxin", 640),
            ("报警中心", "baojingzhongxin", 635),
            ("开始采集", "kaishicaiji", 630),
            ("停止采集", "tingzhicaiji", 620),
            ("紧急停机", "jinjitingji", 610),
            ("初始化所有设备", "chushihuasuoyoushebei", 600),
            ("零农残", "lingnongcan", 590),
            ("零重金属", "lingzhongjinshu", 580),
            ("零抗生素", "lingkangshengsu", 570),
            ("国家级食品安全追溯认证", "guojiajishipinanquanzhuisurenzheng", 560),
            ("生态循环种养系统", "shengtaixunhuanzhongyangxitong", 550),
            ("高密度循环水养殖", "gaomiduxunhuanshuiyangzhi", 540),
        ]

    def _lexicon_keys(self, pinyin):
        full = re.sub(r"[^a-z0-9]", "", (pinyin or "").lower())
        syllables = self._split_pinyin_syllables(full)
        initials = "".join(s[0] for s in syllables) if syllables else full
        mixed = []
        if syllables:
            mixed.append(syllables[0] + "".join(s[0] for s in syllables[1:]))
            if len(syllables) > 2:
                mixed.append("".join(syllables[:2]) + "".join(s[0] for s in syllables[2:]))
        return {full, initials, *mixed}

    def _fuzzy_pinyin_key(self, value):
        value = re.sub(r"[^a-z0-9]", "", (value or "").lower())
        value = value.replace("zh", "z").replace("ch", "c").replace("sh", "s")
        value = value.replace("l", "n").replace("f", "h")
        return value

    def _learned_lexicon(self):
        items = []
        for word, meta in self.user_lexicon.items():
            if isinstance(meta, dict):
                pinyin = meta.get("pinyin", "")
                weight = int(meta.get("weight", 1))
            else:
                pinyin = ""
                weight = int(meta or 1)
            if pinyin:
                items.append((word, pinyin, 1200 + weight))
        return items

    def _lexicon_candidates(self, raw):
        query = re.sub(r"[^a-z0-9]", "", (raw or "").lower())
        if not query:
            return []
        query_fuzzy = self._fuzzy_pinyin_key(query)
        scored = {}
        for word, pinyin, base_weight in [*self._domain_lexicon(), *self._learned_lexicon()]:
            keys = self._lexicon_keys(pinyin)
            fuzzy_keys = {self._fuzzy_pinyin_key(k) for k in keys}
            score = 0
            if query in keys:
                score = base_weight + 500
            elif any(k.startswith(query) for k in keys):
                score = base_weight + 260
            elif query_fuzzy in fuzzy_keys:
                score = base_weight + 210
            elif any(k.startswith(query_fuzzy) for k in fuzzy_keys):
                score = base_weight + 130
            if score:
                scored[word] = max(scored.get(word, 0), score)
        return [word for word, _ in sorted(scored.items(), key=lambda item: (-item[1], item[0]))]

    def _pinyin_candidates(self, raw):
        pinyin = re.sub(r"[^a-z]", "", (raw or "").lower())
        if not pinyin:
            return []
        candidates = self._lexicon_candidates(raw)
        domain_map = {
            "kankan": ["看看"],
            "bangwo": ["帮我"],
            "qingbangwo": ["请帮我"],
            "chakan": ["查看", "察看"],
            "dakai": ["打开"],
            "guanbi": ["关闭"],
            "quanbuguanbi": ["全部关闭"],
            "quanbukaishebei": ["全部开设备"],
            "shuiwen": ["水温"],
            "shuiwei": ["水位"],
            "yewei": ["液位"],
            "liusu": ["流速"],
            "liuliang": ["流量"],
            "leijiliuliang": ["累计流量"],
            "shebei": ["设备"],
            "xitong": ["系统"],
            "zhuangtai": ["状态"],
            "baojing": ["报警"],
            "gaojing": ["告警"],
            "zhongxin": ["中心"],
            "yunxingrizhi": ["运行日志"],
            "shuju": ["数据"],
            "shexiangtou": ["摄像头"],
            "huamian": ["画面"],
            "kaishicaiji": ["开始采集"],
            "tingzhicaiji": ["停止采集"],
            "zengyang": ["增氧"],
            "shuibeng": ["水泵"],
            "jinjitingji": ["紧急停机"],
            "chushihua": ["初始化"],
            "suoyoushebei": ["所有设备"],
            "anquanhusuo": ["安全互锁"],
            "wifipeizhi": ["WiFi配置"],
            "lianjiewifi": ["连接WiFi"],
            "duankailianjie": ["断开连接"],
        }
        for word in domain_map.get(pinyin, []):
            if word not in candidates:
                candidates.append(word)
        engine = self._lazy_pinyin_engine()
        syllables = self._split_pinyin_syllables(pinyin)
        if engine and syllables:
            params, dag_func = engine
            try:
                for item in dag_func(params, tuple(syllables), path_num=8, log=True):
                    word = "".join(item.path)
                    if word and word not in candidates:
                        candidates.append(word)
            except Exception:
                pass
        candidate_map = {
            "ni": ["你", "拟", "呢", "尼"],
            "hao": ["好", "号", "耗", "浩"],
            "nihao": ["你好", "你号", "拟好", "倪浩"],
            "wo": ["我", "握", "窝"],
            "yao": ["要", "药", "摇"],
            "woyao": ["我要", "我药", "握要"],
            "qing": ["请", "清", "轻", "情"],
            "wen": ["问", "温", "文"],
            "qingwen": ["请问", "清温", "请稳"],
            "bangwo": ["帮我", "邦我"],
            "qingbangwo": ["请帮我", "请帮沃"],
            "chakan": ["查看", "察看", "查勘"],
            "kankan": ["看看", "坎坎"],
            "dakai": ["打开", "大开"],
            "guanbi": ["关闭", "管壁"],
            "quanbuguanbi": ["全部关闭"],
            "shuiwen": ["水温", "水文"],
            "shuiwei": ["水位", "水围"],
            "yewei": ["液位", "夜位"],
            "liusu": ["流速"],
            "liuliang": ["流量"],
            "leijiliuliang": ["累计流量"],
            "shebei": ["设备"],
            "xitong": ["系统"],
            "zhuangtai": ["状态"],
            "baojing": ["报警", "保警"],
            "gaojing": ["告警", "高警"],
            "zhongxin": ["中心"],
            "yunxingrizhi": ["运行日志"],
            "shuju": ["数据"],
            "shexiangtou": ["摄像头"],
            "kaishicaiji": ["开始采集"],
            "tingzhicaiji": ["停止采集"],
            "zengyang": ["增氧"],
            "shuibeng": ["水泵"],
            "jinjitingji": ["紧急停机"],
            "chushihua": ["初始化"],
            "suoyoushebei": ["所有设备"],
            "anquanhusuo": ["安全互锁"],
        }
        for word in candidate_map.get(pinyin, []):
            if word not in candidates:
                candidates.append(word)
        if not candidates:
            fallback = self._convert_pinyin_buffer(pinyin)
            if fallback and fallback != pinyin:
                candidates.append(fallback)
        return candidates[:9]

    def _update_ai_candidates(self):
        if not hasattr(self, "ai_candidate_bar"):
            return
        while self.ai_candidate_layout.count():
            item = self.ai_candidate_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        candidates = self._pinyin_candidates(self.ai_pinyin_buffer) if self.ai_input_language == "zh" else []
        self.ai_candidate_cache = candidates
        if not candidates:
            self.ai_candidate_bar.hide()
            return
        page_size = 5
        max_page = max(0, (len(candidates) - 1) // page_size)
        self.ai_candidate_page = max(0, min(self.ai_candidate_page, max_page))
        start = self.ai_candidate_page * page_size
        shown = candidates[start : start + page_size]
        pinyin_label = QLabel(self.ai_pinyin_buffer.strip())
        pinyin_label.setObjectName("aiCandidatePinyin")
        self.ai_candidate_layout.addWidget(pinyin_label)
        for offset, candidate in enumerate(shown, start=1):
            number = offset if self.ai_candidate_page == 0 else start + offset
            btn = QPushButton(f"{number} {candidate}")
            btn.setObjectName("aiCandidateBtn")
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setMinimumHeight(30)
            btn.clicked.connect(lambda _, text=candidate: self._commit_ai_candidate(text))
            self.ai_candidate_layout.addWidget(btn)
        if self.ai_candidate_page > 0:
            prev_btn = QPushButton("上一页")
            prev_btn.setObjectName("aiCandidateNavBtn")
            prev_btn.setFocusPolicy(Qt.NoFocus)
            prev_btn.clicked.connect(lambda: self.flip_ai_candidate_page(-1))
            self.ai_candidate_layout.addWidget(prev_btn)
        if self.ai_candidate_page < max_page:
            next_btn = QPushButton("下一页")
            next_btn.setObjectName("aiCandidateNavBtn")
            next_btn.setFocusPolicy(Qt.NoFocus)
            next_btn.clicked.connect(lambda: self.flip_ai_candidate_page(1))
            self.ai_candidate_layout.addWidget(next_btn)
        self.ai_candidate_layout.addStretch(1)
        self.ai_candidate_bar.show()

    def flip_ai_candidate_page(self, direction):
        self.ai_candidate_page += direction
        self._update_ai_candidates()

    def _commit_ai_candidate(self, candidate):
        if not candidate:
            return
        self._replace_ai_text_suffix(self.ai_pinyin_suffix or self.ai_pinyin_buffer, candidate)
        self._remember_user_word(candidate, self.ai_pinyin_buffer)
        self.ai_pinyin_buffer = ""
        self.ai_pinyin_suffix = ""
        self.ai_candidate_page = 0
        self._update_ai_candidates()
        self.ai_question_edit.setFocus()

    def _convert_pinyin_buffer(self, raw):
        pinyin = re.sub(r"[^a-z]", "", (raw or "").lower())
        if not pinyin:
            return ""
        phrase_map = {
            "nihao": "你好",
            "woyao": "我要",
            "qingwen": "请问",
            "qingbangwo": "请帮我",
            "bangwo": "帮我",
            "chakan": "查看",
            "kankan": "看看",
            "dakai": "打开",
            "guanbi": "关闭",
            "quanbuguanbi": "全部关闭",
            "quanbukaishebei": "全部开设备",
            "shuiwen": "水温",
            "shuiwei": "水位",
            "yewei": "液位",
            "liusu": "流速",
            "liuliang": "流量",
            "leijiliuliang": "累计流量",
            "shebei": "设备",
            "xitong": "系统",
            "zhuangtai": "状态",
            "baojing": "报警",
            "gaojing": "告警",
            "zhongxin": "中心",
            "yunxingrizhi": "运行日志",
            "shuju": "数据",
            "shexiangtou": "摄像头",
            "huamian": "画面",
            "kaishicaiji": "开始采集",
            "tingzhicaiji": "停止采集",
            "zengyang": "增氧",
            "shuibeng": "水泵",
            "jinjitingji": "紧急停机",
            "chushihua": "初始化",
            "suoyoushebei": "所有设备",
            "anquanhusuo": "安全互锁",
        }
        if pinyin in phrase_map:
            return phrase_map[pinyin]
        syllable_map = {
            "a": "啊", "ai": "爱", "an": "安", "ang": "昂", "ao": "奥",
            "ba": "把", "bai": "白", "ban": "办", "bang": "帮", "bao": "报", "bei": "备", "beng": "泵", "bi": "闭", "bu": "部",
            "cai": "采", "cha": "查", "chan": "传", "chang": "常", "che": "车", "cheng": "成", "chi": "吃", "chong": "充", "chu": "初", "chuan": "传", "ci": "次",
            "da": "打", "dai": "带", "dan": "单", "dao": "到", "de": "的", "deng": "等", "di": "第", "dian": "电", "dong": "动", "du": "读",
            "fa": "发", "fan": "返", "fang": "放", "fei": "非", "fen": "分", "feng": "风", "fu": "复",
            "gai": "改", "gao": "告", "ge": "个", "gen": "根", "gong": "共", "guan": "关", "guang": "光", "gui": "规",
            "hao": "好", "he": "和", "hei": "黑", "hen": "很", "hou": "后", "hua": "画", "huan": "换", "hui": "回",
            "ji": "计", "jia": "加", "jian": "检", "jiang": "降", "jiao": "叫", "jie": "接", "jin": "紧", "jing": "警", "ju": "据",
            "kai": "开", "kan": "看", "kong": "空",
            "la": "拉", "lai": "来", "lan": "览", "lei": "累", "li": "理", "lian": "连", "liang": "量", "liu": "流", "lu": "路",
            "ma": "吗", "mei": "没", "men": "们", "mian": "面",
            "ni": "你", "neng": "能",
            "pai": "排", "pan": "盘", "pei": "配", "pin": "拼",
            "qi": "器", "qing": "请", "qu": "去", "quan": "全",
            "ri": "日", "ru": "入", "ruan": "软", "run": "润",
            "san": "三", "se": "色", "she": "设", "shen": "深", "sheng": "声", "shi": "始", "shu": "数", "shui": "水", "shuo": "说", "su": "速", "suo": "所",
            "ta": "它", "tai": "态", "ti": "提", "ting": "停", "tong": "统", "tou": "头",
            "wei": "位", "wen": "温", "wo": "我",
            "xi": "系", "xiang": "像", "xiao": "小", "xin": "心", "xing": "行",
            "yao": "要", "ye": "液", "yi": "一", "you": "有", "yun": "运", "yang": "氧",
            "zai": "在", "zeng": "增", "zha": "查", "zhang": "常", "zhe": "这", "zhi": "志", "zhong": "中", "zhuang": "状",
        }
        syllables = sorted(syllable_map, key=len, reverse=True)
        result = []
        idx = 0
        while idx < len(pinyin):
            matched = None
            for syllable in syllables:
                if pinyin.startswith(syllable, idx):
                    matched = syllable
                    break
            if matched:
                result.append(syllable_map[matched])
                idx += len(matched)
            else:
                result.append(pinyin[idx])
                idx += 1
        return "".join(result)

    def handle_ai_keyboard_action(self, action, key=""):
        self.ai_question_edit.setFocus()
        if action == "key":
            if self.ai_input_language == "zh" and key.isdigit() and self.ai_pinyin_buffer:
                candidates = self._pinyin_candidates(self.ai_pinyin_buffer)
                idx = self.ai_candidate_page * 5 + int(key) - 1
                if 0 <= idx < len(candidates):
                    self._commit_ai_candidate(candidates[idx])
                    return
            if self.ai_input_language == "zh" and key.isalpha():
                self.ai_pinyin_buffer += key.lower()
                self.ai_pinyin_suffix += key.lower()
                self.ai_candidate_page = 0
                self.ai_question_edit.insert(key.lower())
                self._update_ai_candidates()
                return
            self.ai_pinyin_buffer = ""
            self.ai_pinyin_suffix = ""
            self.ai_candidate_page = 0
            self._update_ai_candidates()
            self.ai_question_edit.insert(key)
            return
        if action == "space":
            if self.ai_input_language == "zh" and self.ai_pinyin_buffer:
                candidates = self._pinyin_candidates(self.ai_pinyin_buffer)
                self._commit_ai_candidate(candidates[0] if candidates else self._convert_pinyin_buffer(self.ai_pinyin_buffer))
                return
            self.ai_pinyin_buffer = ""
            self.ai_pinyin_suffix = ""
            self.ai_candidate_page = 0
            self._update_ai_candidates()
            self.ai_question_edit.insert(" ")
            return
        if action == "backspace":
            if self.ai_pinyin_buffer:
                self.ai_pinyin_buffer = self.ai_pinyin_buffer[:-1]
            if self.ai_pinyin_suffix:
                self.ai_pinyin_suffix = self.ai_pinyin_suffix[:-1]
            self.ai_candidate_page = 0
            self.ai_question_edit.backspace()
            self._update_ai_candidates()

    def show_virtual_keyboard(self):
        if hasattr(self, "ai_keyboard_panel"):
            self.ai_keyboard_panel.show()
            self.ai_question_edit.setFocus()
            return

    def toggle_ai_input_language(self):
        target_zh = self.ai_input_language != "zh"
        self.ai_input_language = "zh" if target_zh else "en"
        if self.ai_input_language != "zh":
            self.ai_pinyin_buffer = ""
            self._update_ai_candidates()
        changed = True
        if hasattr(self, "ai_lang_btn"):
            self.ai_lang_btn.setText(TXT["ai_lang_zh"] if self.ai_input_language == "zh" else TXT["ai_lang_en"])
        if hasattr(self, "ai_keyboard_lang_btn"):
            self.ai_keyboard_lang_btn.setText(TXT["ai_lang_zh"] if self.ai_input_language == "zh" else TXT["ai_lang_en"])
        if not changed:
            self.append_log("未发现可切换的中文输入法：请安装并启用 IBus libpinyin 或 Fcitx5")
        self.show_virtual_keyboard()

    def open_wifi_config_dialog(self):
        self.wifi_dialog = QDialog(self)
        self.wifi_dialog.setWindowTitle("WLAN")
        self.wifi_dialog.setModal(True)
        self.wifi_dialog.resize(560, 520)
        self.wifi_dialog.setMaximumHeight(540)
        root = QVBoxLayout(self.wifi_dialog)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QHBoxLayout()
        header.setContentsMargins(10, 10, 10, 10)
        back_btn = QPushButton("<")
        back_btn.setObjectName("wifiBackBtn")
        back_btn.setFixedSize(60, 52)
        title = QLabel("WLAN")
        title.setObjectName("wifiTitle")
        self.wifi_radio_btn = QPushButton("开启")
        self.wifi_radio_btn.setObjectName("wifiToggleBtn")
        self.wifi_radio_btn.setCheckable(True)
        self.wifi_radio_btn.setChecked(self._wifi_radio_enabled())
        self.wifi_radio_btn.clicked.connect(lambda: self.toggle_wifi_radio())
        back_btn.clicked.connect(self.wifi_dialog.reject)
        header.addWidget(back_btn)
        header.addWidget(title, 1)
        header.addWidget(self.wifi_radio_btn)
        root.addLayout(header)

        self.wifi_list_scroll = QScrollArea()
        self.wifi_list_scroll.setObjectName("wifiListScroll")
        self.wifi_list_scroll.setWidgetResizable(True)
        self.wifi_list_scroll.setFrameShape(QFrame.NoFrame)
        self._enable_touch_scroll(self.wifi_list_scroll)
        self.wifi_list_widget = QWidget()
        self.wifi_list_layout = QVBoxLayout(self.wifi_list_widget)
        self.wifi_list_layout.setContentsMargins(0, 0, 0, 0)
        self.wifi_list_layout.setSpacing(0)
        self.wifi_list_scroll.setWidget(self.wifi_list_widget)
        root.addWidget(self.wifi_list_scroll, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(18, 10, 18, 10)
        more_btn = QPushButton(TXT["wifi_more_settings"])
        more_btn.setObjectName("wifiTextBtn")
        refresh_btn = QPushButton(TXT["wifi_refresh"])
        refresh_btn.setObjectName("wifiIconBtn")
        refresh_btn.clicked.connect(lambda: self.refresh_wifi_network_list(False))
        more_btn.clicked.connect(lambda: (self.wifi_dialog.accept(), self.goto_page(PAGE_SETTING)))
        footer.addWidget(more_btn, 1)
        footer.addWidget(refresh_btn)
        root.addLayout(footer)

        self.refresh_wifi_network_list()
        self.wifi_dialog.exec_()

    def _split_nmcli_fields(self, line):
        fields = []
        current = []
        escaped = False
        for ch in line.rstrip("\n"):
            if escaped:
                current.append(ch)
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == ":":
                fields.append("".join(current))
                current = []
            else:
                current.append(ch)
        fields.append("".join(current))
        return fields

    def _wifi_device(self):
        try:
            out = subprocess.check_output(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "dev", "status"], stderr=subprocess.DEVNULL, text=True)
            for line in out.splitlines():
                parts = self._split_nmcli_fields(line)
                if len(parts) >= 2 and parts[1] == "wifi":
                    return parts[0]
        except Exception:
            pass
        return "wlan0"

    def _wifi_radio_enabled(self):
        try:
            out = subprocess.check_output(["nmcli", "radio", "wifi"], stderr=subprocess.DEVNULL, text=True).strip().lower()
            return out in {"enabled", "on", "yes"}
        except Exception:
            return True

    def _network_control_requires_auth(self):
        try:
            out = subprocess.check_output(["nmcli", "general", "permissions"], stderr=subprocess.DEVNULL, text=True)
            for line in out.splitlines():
                if "org.freedesktop.NetworkManager.network-control" in line:
                    return line.split()[-1] == "auth"
        except Exception:
            pass
        return False

    def _ensure_wifi_auth_password(self):
        if self.wifi_scan_password:
            return True
        if not self._network_control_requires_auth():
            return True
        password, ok = QInputDialog.getText(
            self,
            TXT["wifi_auth_refresh"],
            TXT["wifi_system_password"],
            QLineEdit.Password,
        )
        if not ok:
            return False
        self.wifi_scan_password = password
        return True

    def toggle_wifi_radio(self):
        enabled = bool(self.wifi_radio_btn.isChecked()) if hasattr(self, "wifi_radio_btn") else True
        state = "on" if enabled else "off"
        try:
            subprocess.run(["nmcli", "radio", "wifi", state], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
        except Exception as exc:
            self.append_log(f"WiFi开关失败：{exc}")
        self.refresh_wifi_network_list()

    def refresh_wifi_network_list(self, force_auth=False):
        password = self.wifi_scan_password
        if force_auth:
            password, ok = QInputDialog.getText(
                self,
                TXT["wifi_auth_refresh"],
                TXT["wifi_system_password"],
                QLineEdit.Password,
            )
            if not ok:
                return
            self.wifi_scan_password = password
        if hasattr(self, "wifi_list_layout"):
            while self.wifi_list_layout.count():
                item = self.wifi_list_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
            loading = QLabel("正在搜索 WiFi...")
            loading.setObjectName("wifiLoading")
            loading.setAlignment(Qt.AlignCenter)
            self.wifi_list_layout.addWidget(loading)

        def worker():
            try:
                networks = self.scan_wifi_networks(password=password)
                self.wifi_scan_ready.emit(networks, "")
            except Exception as exc:
                try:
                    networks = self.scan_wifi_networks(password="", rescan_mode="auto")
                except Exception:
                    networks = []
                self.wifi_scan_ready.emit(networks, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def scan_wifi_networks(self, password="", rescan_mode="yes"):
        if not shutil.which("nmcli"):
            raise RuntimeError("未安装 nmcli")
        list_rescan_mode = rescan_mode
        if rescan_mode == "yes":
            scan = subprocess.run(
                ["nmcli", "device", "wifi", "rescan"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=15,
            )
            if scan.returncode != 0:
                message = (scan.stderr or scan.stdout or "").strip()
                if password:
                    sudo_scan = subprocess.run(
                        ["sudo", "-S", "nmcli", "device", "wifi", "rescan"],
                        input=password + "\n",
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        timeout=20,
                    )
                    if sudo_scan.returncode != 0:
                        raise RuntimeError((sudo_scan.stderr or sudo_scan.stdout or message).strip())
                else:
                    raise RuntimeError(message or TXT["wifi_auth_hint"])
            time.sleep(3)
            list_rescan_mode = "no"
        out = subprocess.check_output(
            ["nmcli", "-t", "-f", "IN-USE,SSID,SECURITY,SIGNAL", "device", "wifi", "list", "--rescan", list_rescan_mode],
            stderr=subprocess.STDOUT,
            text=True,
            timeout=15,
        )
        networks = []
        seen = set()
        for line in out.splitlines():
            parts = self._split_nmcli_fields(line)
            if len(parts) < 4:
                continue
            in_use, ssid, security, signal = parts[:4]
            ssid = ssid.strip()
            if not ssid:
                continue
            key = (ssid, security)
            if key in seen and in_use.strip() != "*":
                continue
            seen.add(key)
            try:
                strength = int(signal)
            except ValueError:
                strength = 0
            networks.append({
                "ssid": ssid,
                "security": security.strip(),
                "signal": strength,
                "connected": in_use.strip() == "*",
            })
        networks.sort(key=lambda item: (not item["connected"], -item["signal"], item["ssid"]))
        return networks

    def render_wifi_networks(self, networks, error):
        if not hasattr(self, "wifi_list_layout"):
            return
        while self.wifi_list_layout.count():
            item = self.wifi_list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        if error:
            label = QLabel(f"{TXT['wifi_scan_failed']}：{error}\n{TXT['wifi_auth_hint']}")
            label.setObjectName("wifiLoading")
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignCenter)
            self.wifi_list_layout.addWidget(label)
            auth_btn = QPushButton(TXT["wifi_auth_refresh"])
            auth_btn.setObjectName("wifiConnectBtn")
            auth_btn.setMinimumHeight(46)
            auth_btn.clicked.connect(lambda: self.refresh_wifi_network_list(True))
            self.wifi_list_layout.addWidget(auth_btn, 0, Qt.AlignCenter)
            if not networks:
                self.wifi_list_layout.addStretch(1)
                return
        if not networks:
            label = QLabel("未发现 WiFi")
            label.setObjectName("wifiLoading")
            label.setAlignment(Qt.AlignCenter)
            self.wifi_list_layout.addWidget(label)
            self.wifi_list_layout.addStretch(1)
            return
        for network in networks:
            self.wifi_list_layout.addWidget(self._make_wifi_network_row(network))
        self.wifi_list_layout.addStretch(1)

    def _make_wifi_network_row(self, network):
        row = QFrame()
        row.setObjectName("wifiNetworkRowActive" if network["connected"] else "wifiNetworkRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(22, 14, 22, 14)
        layout.setSpacing(14)
        icon = QLabel()
        icon.setPixmap(self._make_wifi_icon().pixmap(34, 34))
        layout.addWidget(icon, 0, Qt.AlignTop)

        text_col = QVBoxLayout()
        name = QLabel(network["ssid"])
        name.setObjectName("wifiNetworkName")
        status = TXT["wifi_connected_secure"] if network["connected"] else (TXT["wifi_secured"] if network["security"] else TXT["wifi_open"])
        detail = QLabel(f"{status}  {network['signal']}%")
        detail.setObjectName("wifiNetworkDetail")
        text_col.addWidget(name)
        text_col.addWidget(detail)
        layout.addLayout(text_col, 1)

        btn = QPushButton(TXT["wifi_disconnect"] if network["connected"] else TXT["wifi_connect"])
        btn.setObjectName("wifiDisconnectBtn" if network["connected"] else "wifiConnectBtn")
        btn.setMinimumHeight(40)
        if network["connected"]:
            btn.clicked.connect(self.disconnect_wifi)
        else:
            btn.clicked.connect(lambda _, n=network: self.connect_wifi_from_network(n))
        layout.addWidget(btn, 0, Qt.AlignVCenter)
        return row

    def connect_wifi_from_network(self, network):
        password = ""
        if network.get("security"):
            password, ok = QInputDialog.getText(
                self,
                TXT["wifi_connect"],
                f"{network['ssid']}\n{TXT['wifi_password']}",
                QLineEdit.Password,
            )
            if not ok:
                return
        self.connect_wifi(network["ssid"], password)

    def disconnect_wifi(self):
        if not shutil.which("nmcli"):
            QMessageBox.warning(self, TXT["tip"], "未安装 nmcli，无法在界面内配置 WiFi")
            return
        if not self._ensure_wifi_auth_password():
            return
        device = self._wifi_device()
        auth_password = self.wifi_scan_password
        self.append_log(f"正在断开 WiFi：{device}")

        def worker():
            try:
                result = subprocess.run(["nmcli", "device", "disconnect", device], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
                if result.returncode != 0 and auth_password:
                    result = subprocess.run(
                        ["sudo", "-S", "nmcli", "device", "disconnect", device],
                        input=auth_password + "\n",
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        timeout=20,
                    )
                output = (result.stdout or result.stderr or "").strip()
                self.wifi_configured.emit(result.returncode == 0, output or device)
            except Exception as exc:
                self.wifi_configured.emit(False, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def connect_wifi(self, ssid, password):
        if not shutil.which("nmcli"):
            QMessageBox.warning(self, TXT["tip"], "未安装 nmcli，无法在界面内配置 WiFi")
            return
        if not self._ensure_wifi_auth_password():
            return
        auth_password = self.wifi_scan_password
        self.append_log(f"{TXT['wifi_connecting']} {ssid}")

        def worker():
            cmd = ["nmcli", "device", "wifi", "connect", ssid]
            if password:
                cmd.extend(["password", password])
            try:
                result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
                if result.returncode != 0 and auth_password:
                    sudo_cmd = ["sudo", "-S", "nmcli", "device", "wifi", "connect", ssid]
                    if password:
                        sudo_cmd.extend(["password", password])
                    result = subprocess.run(
                        sudo_cmd,
                        input=auth_password + "\n",
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        timeout=35,
                    )
                output = (result.stdout or result.stderr or "").strip()
                self.wifi_configured.emit(result.returncode == 0, output or ssid)
            except Exception as exc:
                self.wifi_configured.emit(False, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def on_wifi_configured(self, ok, message):
        self.update_system_status()
        if hasattr(self, "wifi_list_layout"):
            self.refresh_wifi_network_list()
        if ok:
            self.append_log(f"{TXT['wifi_connected']}：{message}")
            QMessageBox.information(self, TXT["tip"], f"{TXT['wifi_connected']}\n{message}")
        else:
            self.append_log(f"{TXT['wifi_failed']}：{message}")
            QMessageBox.warning(self, TXT["tip"], f"{TXT['wifi_failed']}\n{message}")

    def _find_logo_path(self):
        base = os.path.dirname(os.path.abspath(__file__))
        for rel in LOGO_CANDIDATES:
            p = os.path.join(base, rel)
            if os.path.exists(p):
                return p
        return None

    def _load_ui_config(self):
        try:
            if os.path.exists(self.ui_config_path):
                with open(self.ui_config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {}

    def _load_user_lexicon(self):
        try:
            if os.path.exists(self.user_lexicon_path):
                with open(self.user_lexicon_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {}

    def _save_user_lexicon(self):
        try:
            with open(self.user_lexicon_path, "w", encoding="utf-8") as f:
                json.dump(self.user_lexicon, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _word_to_pinyin(self, word):
        try:
            from pypinyin import lazy_pinyin

            return "".join(lazy_pinyin(word))
        except Exception:
            return ""

    def _remember_user_word(self, word, pinyin=""):
        if not word or not re.search(r"[\u4e00-\u9fff]", word):
            return
        pinyin = re.sub(r"[^a-z]", "", (pinyin or "").lower()) or self._word_to_pinyin(word)
        if not pinyin:
            return
        meta = self.user_lexicon.get(word, {})
        if not isinstance(meta, dict):
            meta = {"weight": int(meta or 1)}
        meta["pinyin"] = pinyin
        meta["weight"] = int(meta.get("weight", 0)) + 1
        self.user_lexicon[word] = meta
        self._save_user_lexicon()

    def _learn_words_from_text(self, text):
        for match in re.finditer(r"[\u4e00-\u9fff]{2,20}", text or ""):
            self._remember_user_word(match.group(0))

    def _save_ui_config(self):
        try:
            with open(self.ui_config_path, "w", encoding="utf-8") as f:
                json.dump(self.ui_config, f, ensure_ascii=False, indent=2)
            return True
        except Exception:
            return False

    def _build_llm_provider(self):
        base_url = os.getenv("AQUA_LLM_BASE_URL", "").strip() or DEFAULT_QWEN_BASE_URL
        api_key = (
            os.getenv("AQUA_LLM_API_KEY", "").strip()
            or os.getenv("QWEN_API_KEY", "").strip()
            or os.getenv("DASHSCOPE_API_KEY", "").strip()
        )
        model = (
            os.getenv("AQUA_LLM_MODEL", "").strip()
            or os.getenv("QWEN_MODEL", "").strip()
            or DEFAULT_QWEN_MODEL
        )
        if base_url and api_key and model:
            timeout_sec = int(os.getenv("AQUA_LLM_TIMEOUT_SEC", "18"))
            max_tokens = int(os.getenv("AQUA_LLM_MAX_TOKENS", "120"))
            return OpenAICompatibleProvider(base_url, api_key, model, timeout_sec=timeout_sec, max_tokens=max_tokens)
        return None

    def start_remote_api(self):
        enabled = os.getenv("AQUA_REMOTE_API_ENABLE", "1").strip().lower() not in {"0", "false", "no", "off"}
        if not enabled:
            self.append_log("远程 API 未启用")
            return
        try:
            self.remote_api = RemoteApiServer(self)
            self.remote_api.start()
            self.append_log(f"远程 API 已启动：http://{self.remote_api.host}:{self.remote_api.port}")
            self.append_log(f"远程 API Token：{self.remote_api.token}")
            if hasattr(self, "remote_api_label"):
                self.remote_api_label.setText(
                    f"远程 API：http://{self.remote_api.host}:{self.remote_api.port}    Token：{self.remote_api.token}"
                )
        except Exception as exc:
            self.remote_api = None
            self.append_log(f"远程 API 启动失败：{exc}")
            if hasattr(self, "remote_api_label"):
                self.remote_api_label.setText(f"远程 API：启动失败：{exc}")

    def remote_status_snapshot(self):
        return {
            "ts": int(time.time()),
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "monitoring": self.monitoring,
            "sensors": {
                "level": self.latest_data.get("level"),
                "temp": self.latest_data.get("temp"),
                "flow": self.latest_data.get("flow"),
                "total_flow": self.latest_data.get("total_flow"),
                "last_update": self.latest_data.get("ts_text", "--"),
            },
            "relay": {str(ch): self.relay_states.get(ch, False) for ch in range(1, 9)},
            "alerts": self.alert_events[:20],
            "safety": {
                "pump_channel": PUMP_RELAY_CHANNEL,
                "min_pump_level": MIN_PUMP_LEVEL,
                "pump_locked": self._pump_locked_by_level(),
            },
            "system": {
                "network": self.net_status_val.text() if hasattr(self, "net_status_val") else "",
                "signal": self.signal_strength_val.text() if hasattr(self, "signal_strength_val") else "",
                "cpu": self.cpu_usage_val.text() if hasattr(self, "cpu_usage_val") else "",
                "memory": self.mem_used_val.text() if hasattr(self, "mem_used_val") else "",
                "disk": self.mem_free_val.text() if hasattr(self, "mem_free_val") else "",
                "camera": self.camera_status_val.text() if hasattr(self, "camera_status_val") else "",
            },
            "ports": {
                "level": LEVEL_PORT or "",
                "temp": TEMP_PORT or "",
                "relay": RELAY_PORT or "",
            },
        }

    def remote_camera_snapshot_path(self):
        if self.camera_snapshot_path and os.path.exists(self.camera_snapshot_path):
            return self.camera_snapshot_path
        return ""

    def _apply_logo_icon(self):
        logo_path = self._find_logo_path()
        if logo_path is None:
            return
        pm = QPixmap(logo_path)
        if pm.isNull():
            return
        img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
        h = img.height()
        w = img.width()
        for y in range(h):
            for x in range(w):
                c = img.pixelColor(x, y)
                # Make white/near-white background transparent.
                if c.red() > 235 and c.green() > 235 and c.blue() > 235:
                    c.setAlpha(0)
                    img.setPixelColor(x, y, c)
        scaled = QPixmap.fromImage(img).scaled(34, 34, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.logo_btn.setText("")
        self.logo_btn.setIconSize(scaled.size())
        self.logo_btn.setIcon(QIcon(scaled))

    def open_voice_overlay(self):
        if self.voice_overlay is not None and self.voice_overlay.isVisible():
            return
        self.voice_overlay = VoiceEffectOverlay(self)
        w = min(680, int(self.width() * 0.66))
        h = min(360, int(self.height() * 0.54))
        x = (self.width() - w) // 2
        y = (self.height() - h) // 2
        self.voice_overlay.setGeometry(x, y, w, h)
        self.voice_overlay.closed.connect(self.on_voice_overlay_closed)
        self.voice_overlay.show()
        self.voice_controller.start(timeout_sec=15)

    def on_voice_overlay_closed(self):
        self.voice_controller.stop()
        self.voice_overlay = None

    def on_voice_status(self, text):
        if self.voice_overlay is not None and self.voice_overlay.isVisible():
            self.voice_overlay.set_status(text)
        self.append_log(f"AI语音：{text}")

    def on_voice_partial_recognized(self, text):
        if self.voice_overlay is not None and self.voice_overlay.isVisible():
            self.voice_overlay.set_result(f"正在听：{text}")

    def on_voice_recognized(self, text):
        self.last_voice_text = text
        if self.voice_overlay is not None and self.voice_overlay.isVisible():
            self.voice_overlay.set_result(f"我听到：{text}")
        self.append_log(f"语音识别：{text}")

    def on_voice_answered(self, text):
        if self.voice_overlay is not None and self.voice_overlay.isVisible():
            self.voice_overlay.set_result(text)
        self.append_log(f"AI回答：{text}")

    def on_voice_level_changed(self, level):
        if self.voice_overlay is not None and self.voice_overlay.isVisible():
            self.voice_overlay.set_level(level)

    def on_voice_command(self, cmd):
        action = cmd.get("action")
        if action == "relay":
            ch = int(cmd.get("channel", 0))
            state = bool(cmd.get("state", False))
            if RELAY_CHANNEL_MIN <= ch <= RELAY_CHANNEL_MAX:
                self.set_relay(ch, state)
        elif action == "all_off":
            self.all_relays_off()
        if self.voice_overlay is not None and self.voice_overlay.isVisible():
            heard = f"我听到：{self.last_voice_text}\n" if self.last_voice_text else ""
            if action == "relay":
                ch = int(cmd.get("channel", 0))
                state = bool(cmd.get("state", False))
                self.voice_overlay.set_result(f"{heard}已执行：CH{ch} {'开启' if state else '关闭'}")
            elif action == "all_off":
                self.voice_overlay.set_result(f"{heard}已执行：全部继电器关闭")

    def save_home_title(self):
        new_title = self.home_title_edit.text().strip()
        if not new_title:
            new_title = TXT["header_title"]
        self.home_title_text = new_title
        if hasattr(self, "global_title_label"):
            self.global_title_label.setText(new_title)
        if hasattr(self, "home_title_label"):
            self.home_title_label.setText(new_title)
        self.ui_config["home_title"] = new_title
        if self._save_ui_config():
            self.append_log(f"{TXT['save_ok']}：{new_title}")
        else:
            QMessageBox.warning(self, TXT["tip"], TXT["save_fail"])

    def _apply_style(self):
        QApplication.instance().setFont(QFont("Noto Sans CJK SC", 11))
        self.setStyleSheet(
            """
            QMainWindow { background-color: #e9f1f6; }
            QFrame#globalHeader {
                background: #ffffff;
                border-bottom: 1px solid #d9e2ec;
            }
            QLabel#globalTitle {
                font-size: 28px;
                font-weight: 800;
                color: #102a43;
            }
            QPushButton#globalAlertBtn {
                background: #e6f4f6;
                color: #0f5f6b;
                border: none;
                border-radius: 18px;
                min-height: 38px;
                padding: 0 16px;
                font-size: 15px;
                font-weight: 800;
            }
            QPushButton#globalAlertBtn:hover { background: #c9e8eb; }
            QPushButton#globalAlertBtn[state="active"] {
                background: #fef3c7;
                color: #b45309;
            }
            QPushButton#globalAlertBtn[state="active"]:hover { background: #fde68a; }
            QPushButton#globalWifiBtn {
                background: #eef6f7;
                color: #0f5f6b;
                border: none;
                border-radius: 18px;
                min-height: 38px;
                padding: 0 14px;
                font-size: 14px;
                font-weight: 800;
            }
            QPushButton#globalWifiBtn:hover { background: #d9eef1; }
            QDialog {
                background: #f8fafc;
                color: #111827;
            }
            QPushButton#wifiBackBtn {
                background: #eef2f7;
                color: #111827;
                border: none;
                border-radius: 8px;
                font-size: 26px;
                font-weight: 400;
                padding: 0;
            }
            QLabel#wifiTitle {
                color: #111827;
                font-size: 22px;
                font-weight: 500;
            }
            QPushButton#wifiToggleBtn {
                background: #0a7bd3;
                color: #ffffff;
                border: none;
                border-radius: 20px;
                min-width: 68px;
                min-height: 38px;
                padding: 0 14px;
                font-size: 14px;
                font-weight: 800;
            }
            QPushButton#wifiToggleBtn:!checked {
                background: #cbd5e1;
                color: #334155;
            }
            QScrollArea#wifiListScroll {
                background: #ffffff;
                border-top: 1px solid #e5e7eb;
                border-bottom: 1px solid #e5e7eb;
            }
            QFrame#wifiNetworkRow, QFrame#wifiNetworkRowActive {
                background: #ffffff;
                border-bottom: 1px solid #e5e7eb;
            }
            QFrame#wifiNetworkRowActive {
                border-left: 5px solid #0a7bd3;
            }
            QLabel#wifiNetworkName {
                color: #111827;
                font-size: 20px;
                font-weight: 500;
            }
            QLabel#wifiNetworkDetail {
                color: #6b7280;
                font-size: 16px;
            }
            QLabel#wifiLoading {
                color: #6b7280;
                font-size: 18px;
                padding: 40px;
            }
            QPushButton#wifiConnectBtn, QPushButton#wifiDisconnectBtn {
                background: #ffffff;
                color: #111827;
                border: 1px solid #d1d5db;
                border-radius: 8px;
                min-width: 116px;
                padding: 8px 16px;
                font-size: 16px;
                font-weight: 500;
            }
            QPushButton#wifiConnectBtn {
                background: #0b7285;
                color: #ffffff;
                border: none;
            }
            QPushButton#wifiTextBtn {
                background: transparent;
                color: #6b7280;
                border: none;
                text-align: left;
                font-size: 15px;
                font-weight: 500;
            }
            QPushButton#wifiIconBtn {
                background: transparent;
                color: #111827;
                border: 1px solid #d1d5db;
                border-radius: 18px;
                min-width: 88px;
                min-height: 36px;
                font-size: 15px;
                font-weight: 600;
            }
            QFrame#sidebar {
                background: #101b3a;
                border-top-right-radius: 14px;
                border-bottom-right-radius: 14px;
            }
            QPushButton#logoBtn {
                background: transparent;
                color: #ffffff;
                font-size: 20px;
                font-weight: 800;
                border-radius: 22px;
                border: 1px solid rgba(255,255,255,0.15);
                text-align: center;
            }
            QPushButton#logoBtn:hover { background: rgba(255,255,255,0.08); }
            QPushButton#collapseBtn {
                background: #ecf2ff;
                color: #12203f;
                border: none;
                border-radius: 8px;
                font-size: 14px;
                font-weight: 700;
            }
            QPushButton#exitBtn {
                background: #e53935;
                color: #ffffff;
                border-radius: 10px;
                font-size: 20px;
                font-weight: 700;
                border: none;
                padding: 0;
            }
            QPushButton#exitBtn:hover { background: #d92d20; }
            QPushButton#minBtn {
                background: #64748b;
                color: #ffffff;
                border-radius: 10px;
                font-size: 20px;
                font-weight: 700;
                border: none;
                padding: 0;
            }
            QPushButton#minBtn:hover { background: #475569; }
            QPushButton#navGroupBtn, QPushButton#navSubBtn, QPushButton#quickNavBtn {
                background: transparent;
                color: #f3f7ff;
                border: none;
                border-radius: 8px;
                text-align: left;
                padding: 8px 10px;
                font-size: 15px;
            }
            QPushButton#navGroupBtn:hover, QPushButton#navSubBtn:hover, QPushButton#quickNavBtn:hover {
                background: #e6ebf7;
                color: #132247;
            }
            QPushButton#navSubBtn {
                min-height: 36px;
                font-weight: 700;
            }
            QPushButton#navSubBtn {
                text-align: left;
                padding-left: 14px;
            }
            QPushButton#quickNavBtn {
                text-align: center;
                font-size: 18px;
                padding: 0;
            }
            QLabel#pageTitle {
                font-size: 28px;
                font-weight: 700;
                color: #102a43;
            }
            QLabel#trendTitle {
                font-size: 24px;
                font-weight: 700;
                color: #102a43;
            }
            QLabel#trendHint { color: #486581; font-size: 13px; }
            QLabel#cameraWait { font-size: 22px; color: #486581; padding: 30px; }
            QFrame#metricCard { background: #ffffff; border: 1px solid #d9e2ec; border-radius: 12px; }
            QFrame#metricCard:hover { border: 2px solid #0b7285; }
            QLabel#cardTitle { color: #486581; font-size: 16px; font-weight: 600; }
            QLabel#cardValue { color: #102a43; font-size: 32px; font-weight: 700; }
            QLabel#cardUnit { color: #627d98; font-size: 14px; }
            QLabel#cardStatus { color: #334e68; font-size: 13px; }
            QLabel#cardHint { color: #0b7285; font-size: 12px; }
            QStackedWidget#statusStack {
                background: #ffffff;
                border: none;
            }
            QScrollArea#statusScroll {
                background: #ffffff;
                border: none;
            }
            QScrollArea#statusScroll QWidget {
                background: #ffffff;
            }
            QLabel#statusPageLabel {
                color: #102a43;
                font-size: 15px;
                font-weight: 800;
            }
            QLabel#statusTitle {
                color: #486581;
                font-size: 14px;
                font-weight: 700;
            }
            QLabel#statusValue {
                color: #102a43;
                font-size: 14px;
                font-weight: 600;
            }
            QFrame#relayTile { border: 1px solid #d9e2ec; border-radius: 10px; background: #f9fbfc; }
            QLabel#relayChannel { font-size: 15px; font-weight: 700; color: #102a43; }
            QLabel#relayStatusOff { font-size: 14px; color: #9f1239; font-weight: 700; }
            QLabel#relayStatusOn { font-size: 14px; color: #166534; font-weight: 700; }
            QGroupBox {
                font-size: 16px; font-weight: 600; color: #102a43;
                border: 1px solid #bcccdc; border-radius: 12px; margin-top: 8px; background: #ffffff;
            }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; }
            QPushButton {
                background-color: #0b7285; color: #ffffff; border: none; border-radius: 10px;
                font-size: 15px; font-weight: 700; padding: 8px 12px;
            }
            QPushButton:checked { background-color: #0f5f6b; }
            QPushButton:pressed { background-color: #0f5f6b; }
            QPushButton#warningBtn {
                background-color: #b45309;
            }
            QPushButton#warningBtn:hover {
                background-color: #92400e;
            }
            QPushButton#dangerBtn {
                background-color: #b91c1c;
            }
            QPushButton#dangerBtn:hover {
                background-color: #991b1b;
            }
            QPushButton#pagerBtn {
                min-width: 34px;
                min-height: 30px;
                border-radius: 8px;
                padding: 0;
                background-color: #e6f4f6;
                color: #0f5f6b;
                font-size: 16px;
                font-weight: 900;
            }
            QPushButton#pagerBtn:hover {
                background-color: #c9e8eb;
            }
            QLabel#safetyPill {
                background: #eef6f7;
                color: #0f5f6b;
                border: 1px solid #c9e8eb;
                border-radius: 8px;
                padding: 8px 10px;
                font-size: 12px;
                font-weight: 700;
            }
            QLabel#safetyTitle {
                color: #334155;
                font-size: 14px;
                font-weight: 800;
                margin-bottom: 2px;
            }
            QLabel#safetyPill[state="warn"] {
                background: #fff7ed;
                color: #b45309;
                border-color: #fed7aa;
            }
            QFrame#alertSummaryCard {
                background: #ffffff;
                border: 1px solid #d9e2ec;
                border-radius: 10px;
            }
            QLabel#alertSummaryTitle {
                color: #486581;
                font-size: 13px;
                font-weight: 700;
            }
            QLabel#alertSummaryValue {
                color: #102a43;
                font-size: 28px;
                font-weight: 800;
            }
            QPlainTextEdit {
                background: #0f172a; color: #e2e8f0; border-radius: 8px;
                font-family: "Consolas"; font-size: 12px;
            }
            QPlainTextEdit#alertView {
                background: #ffffff;
                color: #102a43;
                border: 1px solid #d9e2ec;
                border-radius: 10px;
                font-family: "Consolas";
                font-size: 13px;
            }
            QLabel#homeAlertHint {
                color: #334155;
                font-size: 13px;
                font-weight: 700;
            }
            QPlainTextEdit#homeAlertView {
                background: #ffffff;
                color: #111827;
                border: 1px solid #d9e2ec;
                border-radius: 10px;
                font-family: "Noto Sans CJK SC";
                font-size: 13px;
                padding: 8px;
            }
            QPlainTextEdit#aiChatView {
                background: #ffffff;
                color: #102a43;
                border: 1px solid #d9e2ec;
                border-radius: 10px;
                padding: 14px;
                font-family: "Noto Sans CJK SC";
                font-size: 15px;
            }
            QScrollArea#aiScroll {
                background: #ffffff;
                border: 1px solid #d9e2ec;
                border-radius: 14px;
            }
            QWidget#aiMessages { background: #ffffff; }
            QLabel#aiBubbleUser {
                background: #dbeafe;
                color: #0f172a;
                border: 1px solid #bfdbfe;
                border-radius: 14px;
                padding: 12px 14px;
                font-size: 15px;
                line-height: 1.45;
            }
            QLabel#aiBubbleAssistant {
                background: #f8fafc;
                color: #0f172a;
                border: 1px solid #e2e8f0;
                border-radius: 14px;
                padding: 12px 14px;
                font-size: 15px;
                line-height: 1.45;
            }
            QLineEdit#aiQuestionEdit {
                background: #ffffff;
                color: #102a43;
                border: 1px solid #bcccdc;
                border-radius: 18px;
                min-height: 48px;
                padding: 0 18px;
                font-size: 15px;
            }
            QPushButton#aiSendBtn {
                min-width: 86px;
                min-height: 48px;
                border-radius: 18px;
            }
            QFrame#aiKeyboardPanel {
                background: #eef6f7;
                border: 1px solid #c9e8eb;
                border-radius: 12px;
            }
            QFrame#aiCandidateBar {
                background: #ffffff;
                border: 1px solid #cbd5e1;
                border-radius: 8px;
            }
            QLabel#aiCandidatePinyin {
                color: #64748b;
                font-size: 14px;
                font-weight: 700;
                padding: 6px 8px;
            }
            QPushButton#aiCandidateBtn {
                background: transparent;
                color: #102a43;
                border: none;
                border-radius: 6px;
                font-size: 15px;
                font-weight: 600;
                min-height: 34px;
                padding: 6px 12px;
                text-align: left;
            }
            QPushButton#aiCandidateBtn:hover, QPushButton#aiCandidateBtn:pressed {
                background: #dbeafe;
                color: #0f5f6b;
            }
            QPushButton#aiCandidateNavBtn {
                background: #eef6f7;
                color: #0f5f6b;
                border: 1px solid #c9e8eb;
                border-radius: 8px;
                min-height: 34px;
                padding: 6px 10px;
                font-size: 14px;
                font-weight: 800;
            }
            QPushButton#aiKeyBtn {
                background: #ffffff;
                color: #102a43;
                border: 1px solid #cbd5e1;
                border-radius: 10px;
                font-size: 17px;
                font-weight: 800;
                padding: 0;
            }
            QPushButton#aiKeyWide {
                background: #ffffff;
                color: #102a43;
                border: 1px solid #cbd5e1;
                border-radius: 10px;
                font-size: 16px;
                font-weight: 800;
                padding: 0 10px;
            }
            QPushButton#aiKeyBtn:pressed, QPushButton#aiKeyWide:pressed {
                background: #dbeafe;
            }
            """
        )

    def add_ai_message(self, role, text):
        if not hasattr(self, "ai_messages_layout"):
            return None
        bubble = QLabel(text)
        bubble.setWordWrap(True)
        bubble.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bubble.setObjectName("aiBubbleUser" if role == "user" else "aiBubbleAssistant")
        bubble.setMaximumWidth(760)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if role == "user":
            row.addStretch(1)
            row.addWidget(bubble, 0, Qt.AlignRight)
        else:
            row.addWidget(bubble, 0, Qt.AlignLeft)
            row.addStretch(1)
        holder = QWidget()
        holder.setLayout(row)
        insert_at = max(0, self.ai_messages_layout.count() - 1)
        self.ai_messages_layout.insertWidget(insert_at, holder)
        QTimer.singleShot(0, lambda: self.ai_scroll.verticalScrollBar().setValue(self.ai_scroll.verticalScrollBar().maximum()))
        return bubble

    def append_log(self, text):
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {text}"
        self.full_log_view.appendPlainText(line)
        self.capture_alert_event(text)
        if ("失败" in text) or ("错误" in text) or ("告警" in text):
            if ("初始化失败" in text) or ("读取失败" in text):
                return
            key = text.split("：")[0]
            if key not in self.warned_alert_keys:
                self.warned_alert_keys.add(key)
                QMessageBox.warning(self, TXT["tip"], text)

    def capture_alert_event(self, text):
        category = None
        severity = "info"
        sensor_keys = ("传感器", "读取失败", "水位", "水温", "流速")
        comm_keys = ("继电器", "Modbus", "485", "串口", "通信")
        if any(key in text for key in sensor_keys) and any(key in text for key in ("失败", "错误", "告警")):
            category = TXT["sensor_anomaly"]
            severity = "warning"
        if any(key in text for key in comm_keys) and any(key in text for key in ("失败", "错误", "未发现", "不存在")):
            category = TXT["comm_anomaly"]
            severity = "warning"
        if "远程" in text and any(key in text for key in ("CH", "继电器", "命令", "控制", "全部")):
            category = TXT["remote_control"]
            severity = "info" if not any(key in text for key in ("失败", "错误", "阻止")) else "warning"
        if category is None:
            return
        self.add_alert_event(category, severity, text)

    def add_alert_event(self, category, severity, message):
        event = {
            "time": datetime.now().strftime("%H:%M:%S"),
            "category": category,
            "severity": severity,
            "message": message,
        }
        self.alert_events.insert(0, event)
        self.alert_events = self.alert_events[:120]
        self.refresh_alert_center()

    def refresh_alert_center(self):
        if not hasattr(self, "alert_view") and not hasattr(self, "home_alert_view"):
            return
        active = sum(1 for e in self.alert_events if e["severity"] in {"warning", "critical"})
        sensor = sum(1 for e in self.alert_events if e["category"] == TXT["sensor_anomaly"])
        comm = sum(1 for e in self.alert_events if e["category"] == TXT["comm_anomaly"])
        remote = sum(1 for e in self.alert_events if e["category"] == TXT["remote_control"])
        if hasattr(self, "global_alert_btn"):
            self.global_alert_btn.setText(TXT["alert_count"].format(active) if active else TXT["alert_none"])
            self.global_alert_btn.setProperty("state", "active" if active else "ok")
            self.global_alert_btn.style().unpolish(self.global_alert_btn)
            self.global_alert_btn.style().polish(self.global_alert_btn)
        if hasattr(self, "alert_active_label"):
            self.alert_active_label.setText(str(active))
            self.alert_sensor_label.setText(str(sensor))
            self.alert_comm_label.setText(str(comm))
            self.alert_remote_label.setText(str(remote))
        if not self.alert_events:
            if hasattr(self, "alert_view"):
                self.alert_view.setPlainText(TXT["alert_empty"])
            if hasattr(self, "home_alert_view"):
                self.home_alert_view.setPlainText(TXT["alert_empty"])
            return
        lines = []
        for event in self.alert_events:
            tag = "!" if event["severity"] in {"warning", "critical"} else "i"
            lines.append(f"[{event['time']}] [{tag}] {event['category']}  {event['message']}")
        text = "\n".join(lines)
        if hasattr(self, "alert_view"):
            self.alert_view.setPlainText(text)
        if hasattr(self, "home_alert_view"):
            self.home_alert_view.setPlainText("\n".join(lines[:8]))

    def ask_ai_text(self):
        if self.ai_input_language == "zh" and self.ai_pinyin_buffer:
            candidates = self._pinyin_candidates(self.ai_pinyin_buffer)
            self._commit_ai_candidate(candidates[0] if candidates else self._convert_pinyin_buffer(self.ai_pinyin_buffer))
        question = self.ai_question_edit.text().strip()
        if not question:
            self.add_ai_message("assistant", TXT["ai_answer_empty"])
            return
        self._learn_words_from_text(question)
        if self.llm_provider is None:
            self.add_ai_message("assistant", TXT["ai_answer_no_provider"])
            return
        include_camera = self.ai_camera_btn.isChecked()
        enable_search = self.ai_search_btn.isChecked() and not include_camera
        self.ai_send_btn.setEnabled(False)
        self.clear_ai_question_text()
        self.add_ai_message("user", question)
        self.ai_pending_label = self.add_ai_message("assistant", TXT["ai_answer_wait"])
        self.append_log(f"AI文字提问：{question}")

        def worker():
            image_path = None
            try:
                if include_camera:
                    image_path = self.capture_camera_snapshot_for_ai()
                answer = self.llm_provider.chat(question, image_path=image_path, enable_search=enable_search)
                if not answer:
                    detail = getattr(self.llm_provider, "last_error", "") or "API未返回有效内容"
                    raise RuntimeError(detail)
                self.ai_answer_ready.emit(question, answer)
            except Exception as exc:
                self.ai_answer_error.emit(str(exc))
            finally:
                if image_path:
                    try:
                        os.remove(image_path)
                    except Exception:
                        pass

        threading.Thread(target=worker, daemon=True).start()

    def on_ai_answer_ready(self, question, answer):
        self.ai_send_btn.setEnabled(True)
        if self.ai_pending_label is not None:
            self.ai_pending_label.setText(answer)
            self.ai_pending_label = None
        else:
            self.add_ai_message("assistant", answer)
        self.ai_scroll.verticalScrollBar().setValue(self.ai_scroll.verticalScrollBar().maximum())
        self.append_log(f"AI文字回答：{answer[:120]}")

    def on_ai_answer_error(self, message):
        self.ai_send_btn.setEnabled(True)
        text = f"AI请求失败：{message}"
        if self.ai_pending_label is not None:
            self.ai_pending_label.setText(text)
            self.ai_pending_label = None
        else:
            self.add_ai_message("assistant", text)
        self.ai_scroll.verticalScrollBar().setValue(self.ai_scroll.verticalScrollBar().maximum())
        self.append_log(f"AI文字请求失败：{message}")

    def _init_devices(self):
        global LEVEL_PORT, TEMP_PORT, RELAY_PORT
        candidates = list_modbus_ports()
        try:
            setup_flow_sensor()
            self.flow_card.status.setText(TXT["online"])
            self.append_log(f"{TXT['flow_init_ok']}，GPIO={FLOW_PIN}，后端={flow_backend}，边沿={FLOW_EDGE}，轮询={FLOW_POLL_INTERVAL_SEC}s")
        except Exception as exc:
            self.flow_card.status.setText(TXT["init_failed"])
            self.append_log(f"{TXT['flow_init_fail']}：{exc}")

        try:
            LEVEL_PORT, level_value = detect_level_port(candidates)
            self.level_sensor = create_level_sensor()
            self.level_card.value.setText(f"{level_value:.2f}")
            self.level_card.status.setText(TXT["online"])
            self.append_log(f"{TXT['level_init_ok']}，{LEVEL_PORT}，{TXT['addr']}={LEVEL_ADDR}")
        except Exception as exc:
            self.level_card.status.setText(TXT["init_failed"])
            self.append_log(f"{TXT['level_init_fail']}：{exc}")

        try:
            TEMP_PORT, temp_value = detect_temp_port(candidates, prefer_not=LEVEL_PORT)
            self.temp_sensor = create_temp_sensor()
            self.temp_card.value.setText(f"{temp_value:.1f}")
            self.temp_card.status.setText(TXT["online"])
            self.append_log(f"{TXT['temp_init_ok']}，{TEMP_PORT}，{TXT['addr']}={TEMP_ADDR}")
        except Exception as exc:
            self.temp_card.status.setText(TXT["init_failed"])
            self.append_log(f"{TXT['temp_init_fail']}：{exc}")

        try:
            RELAY_PORT = resolve_relay_port([LEVEL_PORT, TEMP_PORT])
            self.relay = create_relay()
            self.append_log(f"{TXT['relay_init_ok']}，{RELAY_PORT}，{TXT['addr']}={RELAY_ADDR}")
        except Exception as exc:
            self.append_log(f"{TXT['relay_init_fail']}：{exc}")

        if hasattr(self, "ports_label"):
            self.ports_label.setText(f"{TXT['ports']} {LEVEL_PORT or '--'}, {TEMP_PORT or '--'}, {RELAY_PORT or '--'}")
        self.refresh_relay_labels()
        self.refresh_monitor_buttons()
        self.refresh_safety_labels()

    def start_monitor(self):
        if self.monitoring:
            self.append_log(TXT["already_running"])
            return
        self.monitoring = True
        self.refresh_monitor_buttons()
        self.worker_thread = QThread()
        self.worker = SensorWorker(self.level_sensor, self.temp_sensor)
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.run)
        self.worker.data_updated.connect(self.on_data_updated)
        self.worker.log.connect(self.append_log)
        self.worker.finished.connect(self.worker_thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker_thread.finished.connect(self.worker_thread.deleteLater)
        self.worker_thread.start()
        self.append_log(TXT["started"])

    def stop_monitor(self):
        if not self.monitoring:
            self.refresh_monitor_buttons()
            return
        self.monitoring = False
        self.refresh_monitor_buttons()
        if self.worker is not None:
            self.worker.stop()
        if self.worker_thread is not None:
            self.worker_thread.quit()
            self.worker_thread.wait(2000)
        self.worker = None
        self.worker_thread = None
        self.append_log(TXT["stopped"])

    def on_data_updated(self, data):
        self.latest_data = dict(data)
        self.store.insert(data["ts_unix"], data["level"], data["temp"], data["flow"], data["total_flow"])

        if data["level"] is not None:
            self.level_card.value.setText(f"{data['level']:.2f}")
            self.level_card.status.setText(TXT["ok"] if data["level_ok"] else TXT["err"])
        else:
            self.level_card.value.setText("--")
            if self.level_sensor is not None:
                self.level_card.status.setText(TXT["err"])
        if data["temp"] is not None:
            self.temp_card.value.setText(f"{data['temp']:.1f}")
            self.temp_card.status.setText(TXT["ok"] if data["temp_ok"] else TXT["err"])
        else:
            self.temp_card.value.setText("--")
            if self.temp_sensor is not None:
                self.temp_card.status.setText(TXT["err"])
        if data["flow"] is not None:
            self.flow_card.value.setText(f"{data['flow']:.2f}")
            self.flow_card.status.setText(TXT["ok"] if data["flow_ok"] else TXT["err"])
        if data["total_flow"] is not None:
            self.total_flow_card.value.setText(f"{data['total_flow']:.3f}")
            self.total_flow_card.status.setText(TXT["acc"])

        self.footer_info.setText(TXT["last_update"] + data["ts_text"])
        self.refresh_safety_labels()
        if self.stack.currentIndex() == PAGE_TREND:
            self.refresh_trend_chart()

    def refresh_relay_labels(self):
        for ch in range(1, 9):
            state = self.relay_states[ch]
            txt = TXT["on"] if state else TXT["off"]
            obj = "relayStatusOn" if state else "relayStatusOff"

            if ch in self.relay_tiles:
                tile = self.relay_tiles[ch]
                tile.status_label.setText(txt)
                tile.status_label.setObjectName(obj)
                tile.switch.setChecked(state)
                tile.status_label.style().unpolish(tile.status_label)
                tile.status_label.style().polish(tile.status_label)

            if ch in self.relay_status_summary:
                lb = self.relay_status_summary[ch]
                lb.setText(txt)
                lb.setObjectName(obj)
                lb.style().unpolish(lb)
                lb.style().polish(lb)

    def refresh_monitor_buttons(self):
        if hasattr(self, "btn_start"):
            self.btn_start.setEnabled(not self.monitoring)
        if hasattr(self, "btn_stop"):
            self.btn_stop.setEnabled(self.monitoring)

    def refresh_safety_labels(self):
        if not hasattr(self, "safety_low_level"):
            return
        level = self.latest_data.get("level")
        if level is None:
            low_level_text = f"{TXT['low_level_pump_lock']}：{TXT['enabled']}（等待水位）"
            level_ok = True
        else:
            level_ok = float(level) >= MIN_PUMP_LEVEL
            low_level_text = f"{TXT['low_level_pump_lock']}：{'正常' if level_ok else TXT['blocked']} ({float(level):.2f}/{MIN_PUMP_LEVEL:.2f})"
        self.safety_low_level.setText(low_level_text)
        self.safety_low_level.setProperty("state", "ok" if level_ok else "warn")
        self.safety_flow_stop.setText(f"{TXT['no_flow_stop']}：{TXT['enabled']}")
        self.safety_flow_stop.setProperty("state", "ok")
        self.safety_remote_confirm.setText(f"{TXT['remote_second_confirm']}：{TXT['enabled']}")
        self.safety_remote_confirm.setProperty("state", "ok")
        for label in [self.safety_low_level, self.safety_flow_stop, self.safety_remote_confirm]:
            label.style().unpolish(label)
            label.style().polish(label)

    def _is_pump_channel(self, channel):
        return int(channel) == PUMP_RELAY_CHANNEL

    def _pump_locked_by_level(self):
        level = self.latest_data.get("level")
        if level is None:
            return False
        try:
            return float(level) < MIN_PUMP_LEVEL
        except Exception:
            return False

    def _can_turn_relay_on(self, channel):
        if not self._is_pump_channel(channel):
            return True, ""
        level = self.latest_data.get("level")
        if level is None:
            return True, ""
        try:
            if float(level) < MIN_PUMP_LEVEL:
                return False, f"{TXT['low_level_pump_lock']}：当前水位 {float(level):.2f} 低于阈值 {MIN_PUMP_LEVEL:.2f}"
        except Exception:
            return True, ""
        return True, ""

    def one_key_pump(self):
        self.set_relay(PUMP_RELAY_CHANNEL, True)

    def one_key_aerator(self):
        self.set_relay(AERATOR_RELAY_CHANNEL, True)

    def emergency_stop(self):
        self.all_relays_off()
        self.stop_monitor()
        self.append_log("紧急停机：已关闭全部继电器并停止采集")

    def initialize_all_devices(self):
        was_monitoring = self.monitoring
        self.stop_monitor()
        self.append_log("开始初始化所有设备")
        self._init_devices()
        if was_monitoring:
            self.start_monitor()
        self.append_log("初始化所有设备完成")

    def set_relay(self, channel, state, source="local", show_errors=True):
        if self.relay is None:
            if show_errors:
                QMessageBox.critical(self, TXT["relay_err"], TXT["relay_not_init"])
            if channel in self.relay_tiles:
                self.relay_tiles[channel].switch.setChecked(self.relay_states[channel])
            return
        if state:
            allowed, reason = self._can_turn_relay_on(channel)
            if not allowed:
                self.append_log(f"{'远程' if source == 'remote' else ''}CH{channel} {TXT['blocked']}：{reason}")
                self.add_alert_event(TXT["sensor_anomaly"], "warning", reason)
                if channel in self.relay_tiles:
                    self.relay_tiles[channel].switch.setChecked(self.relay_states[channel])
                if show_errors:
                    QMessageBox.warning(self, TXT["safety_interlock"], reason)
                self.refresh_safety_labels()
                return
        try:
            relay_set(self.relay, channel, state)
            self.relay_states[channel] = state
            self.refresh_relay_labels()
            prefix = "远程" if source == "remote" else ""
            self.append_log(f"{prefix}CH{channel} {TXT['on'] if state else TXT['off']}")
            self.refresh_safety_labels()
        except Exception as exc:
            if channel in self.relay_tiles:
                self.relay_tiles[channel].switch.setChecked(self.relay_states[channel])
            self.append_log(f"CH{channel} {TXT['err']}：{exc}")
            if show_errors:
                QMessageBox.critical(self, TXT["relay_err"], str(exc))

    def all_relays_off(self, source="local", show_errors=True):
        if self.relay is None:
            if show_errors:
                QMessageBox.critical(self, TXT["relay_err"], TXT["relay_not_init"])
            return
        failed = []
        for ch in range(1, 9):
            try:
                relay_off(self.relay, ch)
                self.relay_states[ch] = False
            except Exception:
                failed.append(ch)
        self.refresh_relay_labels()
        self.refresh_safety_labels()
        if failed:
            self.append_log(f"{TXT['part_fail']}：{failed}")
            if show_errors:
                QMessageBox.warning(self, TXT["tip"], f"{TXT['failed_list']}：{failed}")
        else:
            prefix = "远程" if source == "remote" else ""
            self.append_log(prefix + TXT["all_off_ok"])

    def open_trend_page(self, metric_key):
        self.current_trend_key = metric_key
        self.trend_title.setText(f"{self.metric_titles[metric_key]} {TXT['trend_title_suffix']}")
        self.refresh_trend_chart()
        self.goto_page(PAGE_TREND)

    def change_window_minutes(self, minutes):
        self.current_window_minutes = minutes
        self.refresh_trend_chart()

    def refresh_trend_chart(self):
        points = self.store.query_metric(self.current_trend_key, self.current_window_minutes)
        self.trend_chart.set_data(points)

    def refresh_data_page(self):
        rows = self.store.query_recent(300)
        if not rows:
            self.data_view.setPlainText(TXT["data_empty"])
            return
        lines = []
        header = "time                | level    | temp     | flow     | total_flow"
        lines.append(header)
        lines.append("-" * len(header))
        for ts, level, temp, flow, total_flow in rows:
            ts_txt = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
            lv = "--" if level is None else f"{level:8.3f}"
            tv = "--" if temp is None else f"{temp:8.3f}"
            fv = "--" if flow is None else f"{flow:8.3f}"
            tf = "--" if total_flow is None else f"{total_flow:10.3f}"
            lines.append(f"{ts_txt} | {lv} | {tv} | {fv} | {tf}")
        self.data_view.setPlainText("\n".join(lines))

    def clear_database_with_warning(self):
        ret = QMessageBox.warning(
            self,
            TXT["tip"],
            TXT["data_clear_confirm"],
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ret != QMessageBox.Yes:
            return
        self.store.clear_all()
        self.refresh_data_page()
        if self.stack.currentIndex() == PAGE_TREND:
            self.refresh_trend_chart()
        self.append_log(TXT["data_clear"])

    def _find_camera_device(self):
        env_camera = os.getenv("AQUA_CAMERA_DEVICE", "").strip()
        if env_camera and os.path.exists(env_camera):
            return env_camera
        usb_video = []
        for dev in sorted(glob.glob("/dev/video*")):
            name_path = f"/sys/class/video4linux/{os.path.basename(dev)}/name"
            try:
                with open(name_path, "r", encoding="utf-8") as f:
                    name = f.read().strip().lower()
            except Exception:
                name = ""
            if "camera" in name or "usb" in name:
                usb_video.append(dev)
        if usb_video:
            return usb_video[0]
        return "/dev/video0" if os.path.exists("/dev/video0") else None

    def start_camera(self):
        device = self._find_camera_device()
        if not device:
            if hasattr(self, "camera_view"):
                self.camera_view.setText(TXT["camera_wait"])
            return
        if shutil.which("ffmpeg"):
            self.start_ffmpeg_camera(device)
            return
        if cv2 is None:
            if not shutil.which("fswebcam"):
                if hasattr(self, "camera_view"):
                    self.camera_view.setText("未安装 OpenCV/fswebcam，无法显示 USB 摄像头")
                return
            self.camera_device = device
            self.camera_timer = QTimer(self)
            self.camera_timer.timeout.connect(self.update_camera_snapshot)
            self.camera_timer.start(1000)
            self.append_log(f"USB 摄像头初始化成功，{device}（fswebcam）")
            return
        try:
            index = int(os.path.basename(device).replace("video", ""))
        except ValueError:
            index = 0
        cap = cv2.VideoCapture(index, cv2.CAP_V4L2)
        if not cap.isOpened():
            cap.release()
            if hasattr(self, "camera_view"):
                self.camera_view.setText(f"摄像头打开失败：{device}")
            return
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        self.camera_capture = cap
        self.camera_device = device
        self.camera_timer = QTimer(self)
        self.camera_timer.timeout.connect(self.update_camera_frame)
        self.camera_timer.start(80)
        self.append_log(f"USB 摄像头初始化成功，{device}")

    def start_ffmpeg_camera(self, device):
        self.camera_device = device
        self.camera_frame_buffer = bytearray()
        self.camera_frame_size = CAMERA_WIDTH * CAMERA_HEIGHT * 3
        self.camera_process = QProcess(self)
        self.camera_process.setProcessChannelMode(QProcess.SeparateChannels)
        self.camera_process.readyReadStandardOutput.connect(self.read_camera_frames)
        self.camera_process.readyReadStandardError.connect(self.read_camera_errors)
        args = [
            "-loglevel",
            "warning",
            "-f",
            "v4l2",
            "-input_format",
            "mjpeg",
            "-video_size",
            f"{CAMERA_WIDTH}x{CAMERA_HEIGHT}",
            "-framerate",
            str(CAMERA_FPS),
            "-i",
            device,
            "-an",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ]
        self.camera_process.start("ffmpeg", args)
        if not self.camera_process.waitForStarted(1500):
            self.camera_view.setText(f"摄像头启动失败：{device}")
            self.camera_process = None
            return
        self.append_log(f"USB 摄像头实时画面启动成功，{device}，{CAMERA_WIDTH}x{CAMERA_HEIGHT}@{CAMERA_FPS}")

    def read_camera_frames(self):
        if self.camera_process is None:
            return
        self.camera_frame_buffer.extend(bytes(self.camera_process.readAllStandardOutput()))
        while len(self.camera_frame_buffer) >= self.camera_frame_size:
            frame = bytes(self.camera_frame_buffer[: self.camera_frame_size])
            del self.camera_frame_buffer[: self.camera_frame_size]
            image = QImage(frame, CAMERA_WIDTH, CAMERA_HEIGHT, CAMERA_WIDTH * 3, QImage.Format_RGB888).copy()
            pixmap = QPixmap.fromImage(image)
            self.camera_view.setPixmap(
                pixmap.scaled(self.camera_view.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )

    def read_camera_errors(self):
        # Keep stderr drained so ffmpeg cannot block on a full pipe.
        if self.camera_process is not None:
            _ = self.camera_process.readAllStandardError()

    def update_camera_snapshot(self):
        if not self.camera_device:
            return
        cmd = [
            "fswebcam",
            "-q",
            "-d",
            self.camera_device,
            "-r",
            "640x480",
            "--no-banner",
            self.camera_snapshot_path,
        ]
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        except Exception:
            return
        pixmap = QPixmap(self.camera_snapshot_path)
        if pixmap.isNull():
            return
        self.camera_view.setPixmap(
            pixmap.scaled(self.camera_view.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )

    def update_camera_frame(self):
        if self.camera_capture is None:
            return
        ok, frame = self.camera_capture.read()
        if not ok or frame is None:
            return
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        image = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888).copy()
        pixmap = QPixmap.fromImage(image)
        self.camera_view.setPixmap(
            pixmap.scaled(self.camera_view.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )

    def capture_camera_snapshot_for_ai(self):
        fd, path = tempfile.mkstemp(prefix="aqua_camera_ai_", suffix=".jpg")
        os.close(fd)
        if self.camera_capture is not None and cv2 is not None:
            ok, frame = self.camera_capture.read()
            if ok:
                cv2.imwrite(path, frame)
                return path
        if hasattr(self, "camera_view"):
            pixmap = self.camera_view.pixmap()
            if pixmap is not None and not pixmap.isNull():
                pixmap.save(path, "JPG", 88)
                return path
        if self.camera_device and shutil.which("ffmpeg"):
            cmd = [
                "ffmpeg", "-y", "-loglevel", "error", "-f", "v4l2", "-i", self.camera_device,
                "-frames:v", "1", "-q:v", "3", path,
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
            if os.path.exists(path) and os.path.getsize(path) > 0:
                return path
        try:
            os.remove(path)
        except Exception:
            pass
        return None

    def stop_camera(self):
        if self.camera_process is not None:
            try:
                self.camera_process.kill()
                self.camera_process.waitForFinished(1000)
            except Exception:
                pass
            self.camera_process = None
        if self.camera_timer is not None:
            self.camera_timer.stop()
            self.camera_timer = None
        if self.camera_capture is not None:
            try:
                self.camera_capture.release()
            except Exception:
                pass
            self.camera_capture = None

    def update_system_status(self):
        self.net_status_val.setText(self._get_network_status())
        self.signal_strength_val.setText(self._get_signal_strength())
        self.cpu_usage_val.setText(self._get_cpu_usage())
        mem_used, mem_free = self._get_memory_stats()
        disk_used, disk_free = self._get_disk_stats()
        self.mem_used_val.setText(f"{mem_used} / {mem_free}")
        self.mem_free_val.setText(f"{disk_used} / {disk_free}")
        self.camera_status_val.setText(self._get_camera_status())
        if hasattr(self, "global_wifi_btn"):
            ssid = self._get_wifi_name()
            self.global_wifi_btn.setText(ssid[:10] + "..." if len(ssid) > 12 else (ssid if ssid not in ("--", TXT["unknown"]) else "WiFi"))

    def _get_network_status(self):
        state = TXT["disconnected"]
        if os.path.exists("/sys/class/net/wlan0/operstate"):
            try:
                with open("/sys/class/net/wlan0/operstate", "r", encoding="utf-8") as f:
                    s = f.read().strip()
                state = TXT["connected"] if s == "up" else TXT["disconnected"]
            except Exception:
                state = TXT["unknown"]
        ssid = self._get_wifi_name()
        if state == TXT["connected"] and ssid not in ("--", TXT["unknown"]):
            return f"{state} ({ssid})"
        return state

    def _get_wifi_name(self):
        try:
            out = subprocess.check_output(["iwgetid", "-r"], stderr=subprocess.DEVNULL, text=True).strip()
            if out:
                return out
        except Exception:
            pass
        try:
            out = subprocess.check_output(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"], stderr=subprocess.DEVNULL, text=True)
            for line in out.splitlines():
                if line.startswith("yes:"):
                    ssid = line.split(":", 1)[1].strip()
                    if ssid:
                        return ssid
        except Exception:
            pass
        return "--"

    def _get_signal_strength(self):
        try:
            with open("/proc/net/wireless", "r", encoding="utf-8") as f:
                lines = f.readlines()
            for line in lines:
                if "wlan0" in line:
                    parts = line.replace(":", " ").split()
                    if len(parts) >= 4:
                        quality = float(parts[2].strip("."))
                        percent = max(0.0, min(100.0, quality * 100.0 / 70.0))
                        return f"{percent:.0f}%"
        except Exception:
            pass
        return "--"

    def _get_cpu_usage(self):
        if psutil is not None:
            try:
                return f"{psutil.cpu_percent(interval=0.0):.1f}%"
            except Exception:
                pass
        try:
            load1 = os.getloadavg()[0]
            return f"load {load1:.2f}"
        except Exception:
            return "--"

    def _get_memory_stats(self):
        if psutil is not None:
            try:
                mem = psutil.virtual_memory()
                used = mem.total - mem.available
                return self._fmt_bytes(used), self._fmt_bytes(mem.available)
            except Exception:
                return "--", "--"
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                lines = f.readlines()
            vals = {}
            for line in lines:
                parts = line.split(":")
                if len(parts) >= 2:
                    key = parts[0].strip()
                    num = parts[1].strip().split()[0]
                    if num.isdigit():
                        vals[key] = int(num) * 1024
            total = vals.get("MemTotal")
            avail = vals.get("MemAvailable")
            if total and avail is not None:
                return self._fmt_bytes(total - avail), self._fmt_bytes(avail)
        except Exception:
            pass
        return "--", "--"

    def _get_disk_stats(self):
        path = os.path.abspath(os.sep)
        if psutil is not None:
            try:
                disk = psutil.disk_usage(path)
                return self._fmt_bytes(disk.used), self._fmt_bytes(disk.free)
            except Exception:
                pass
        try:
            usage = shutil.disk_usage(path)
            return self._fmt_bytes(usage.used), self._fmt_bytes(usage.free)
        except Exception:
            return "--", "--"

    @staticmethod
    def _fmt_bytes(v):
        units = ["B", "KB", "MB", "GB", "TB"]
        n = float(v)
        idx = 0
        while n >= 1024 and idx < len(units) - 1:
            n /= 1024.0
            idx += 1
        return f"{n:.1f} {units[idx]}"

    def _get_camera_status(self):
        if os.path.exists("/dev/video0"):
            return TXT["connected"]
        try:
            out = subprocess.check_output(["vcgencmd", "get_camera"], stderr=subprocess.DEVNULL, text=True)
            if "detected=1" in out:
                return TXT["connected"]
        except Exception:
            pass
        return TXT["disconnected"]

    def confirm_close(self):
        box = QMessageBox(self)
        box.setWindowTitle(TXT["tip"])
        box.setText(TXT["close_confirm"])
        yes_btn = box.addButton("\u786e\u8ba4\u5173\u95ed", QMessageBox.YesRole)
        no_btn = box.addButton("\u53d6\u6d88", QMessageBox.NoRole)
        box.setDefaultButton(no_btn)
        box.exec_()
        return box.clickedButton() == yes_btn

    def request_close(self):
        if self.confirm_close():
            self._close_confirmed = True
            self.close()

    def closeEvent(self, event):
        if not getattr(self, "_close_confirmed", False):
            if not self.confirm_close():
                event.ignore()
                return
            self._close_confirmed = True
        self.voice_controller.stop()
        if self.remote_api is not None:
            self.remote_api.stop()
        self.stop_camera()
        self.stop_monitor()
        try:
            self.all_relays_off()
        except Exception:
            pass
        cleanup_flow_sensor()
        self.store.close()
        event.accept()


def parse_args():
    parser = argparse.ArgumentParser(description=TXT["ui_desc"])
    parser.add_argument("--fullscreen", action="store_true", help=TXT["fullscreen_help"])
    return parser.parse_args()


def main():
    args = parse_args()
    play_startup_music_async()
    app = QApplication(sys.argv)
    win = AquaponicsQtWindow(fullscreen=args.fullscreen)
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
