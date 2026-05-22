from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from aliyun_client import AliyunVoiceAssistant
from audio_io import record_until_stopped
from config import load_settings


APP_DIR = Path(__file__).resolve().parent
TMP_DIR = Path(tempfile.gettempdir()) / "ai_voice_assistant"


class ChatWorker(QObject):
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, client: AliyunVoiceAssistant, text: str):
        super().__init__()
        self.client = client
        self.text = text

    def run(self) -> None:
        try:
            self.finished.emit(self.client.chat(self.text))
        except Exception as exc:
            self.failed.emit(str(exc))


class RecorderWorker(QObject):
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, client: AliyunVoiceAssistant, stop_event: Event, sample_rate: int, device: int | None):
        super().__init__()
        self.client = client
        self.stop_event = stop_event
        self.sample_rate = sample_rate
        self.device = device

    def run(self) -> None:
        try:
            wav_path = TMP_DIR / "recording.wav"
            record_until_stopped(wav_path, self.stop_event, self.sample_rate, self.device)
            text = self.client.transcribe(wav_path)
            if not text:
                raise RuntimeError("没有识别到语音内容")
            self.finished.emit(text)
        except Exception as exc:
            self.failed.emit(str(exc))


class TtsWorker(QObject):
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, client: AliyunVoiceAssistant, text: str):
        super().__init__()
        self.client = client
        self.text = text

    def run(self) -> None:
        try:
            audio_path = TMP_DIR / "reply.mp3"
            self.client.synthesize(self.text, audio_path)
            self.finished.emit(str(audio_path))
        except Exception as exc:
            self.failed.emit(str(exc))


class Bubble(QFrame):
    def __init__(self, role: str, text: str):
        super().__init__()
        self.setObjectName("bubbleUser" if role == "user" else "bubbleAssistant")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6)

        name = QLabel("你" if role == "user" else "助手")
        name.setObjectName("bubbleName")
        body = QLabel(text)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setObjectName("bubbleText")

        layout.addWidget(name)
        layout.addWidget(body)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = load_settings()
        self.client: AliyunVoiceAssistant | None = None
        self.chat_thread: QThread | None = None
        self.chat_worker: ChatWorker | None = None
        self.record_thread: QThread | None = None
        self.record_worker: RecorderWorker | None = None
        self.tts_thread: QThread | None = None
        self.tts_worker: TtsWorker | None = None
        self.stop_recording = Event()

        self.setWindowTitle("AI 语音助手")
        self.setMinimumSize(1000, 680)
        self._build_ui()
        self._apply_style()

        try:
            self.client = AliyunVoiceAssistant(self.settings)
        except Exception as exc:
            QMessageBox.warning(self, "配置提示", str(exc))
            self.status_label.setText("请先配置 .env 中的 DASHSCOPE_API_KEY")

    def _build_ui(self) -> None:
        root = QWidget()
        main = QHBoxLayout(root)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(230)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(18, 18, 18, 18)
        sidebar_layout.setSpacing(14)

        brand = QLabel("AI 语音助手")
        brand.setObjectName("brand")
        new_chat = QPushButton("新对话")
        new_chat.setObjectName("primaryNav")
        new_chat.clicked.connect(self.clear_chat)

        tip = QLabel("树莓派本地界面\n阿里云百炼能力")
        tip.setObjectName("sideTip")

        sidebar_layout.addWidget(brand)
        sidebar_layout.addWidget(new_chat)
        sidebar_layout.addWidget(tip)
        sidebar_layout.addStretch(1)
        footer = QLabel("文字 + 语音对话")
        footer.setObjectName("footer")
        sidebar_layout.addWidget(footer)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("header")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(24, 12, 24, 10)
        title = QLabel("新对话")
        title.setObjectName("title")
        self.status_label = QLabel("内容由阿里云 AI 生成，请仔细甄别")
        self.status_label.setObjectName("status")
        header_layout.addWidget(title, alignment=Qt.AlignmentFlag.AlignHCenter)
        header_layout.addWidget(self.status_label, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.chat_list = QListWidget()
        self.chat_list.setObjectName("chatList")
        self.chat_list.setSpacing(12)
        self.chat_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)

        composer = QFrame()
        composer.setObjectName("composer")
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(18, 12, 18, 12)
        composer_layout.setSpacing(10)
        self.input = QLineEdit()
        self.input.setPlaceholderText("发消息...")
        self.input.returnPressed.connect(self.send_text)
        self.record_btn = QPushButton("录音")
        self.record_btn.clicked.connect(self.toggle_recording)
        self.send_btn = QPushButton("发送")
        self.send_btn.clicked.connect(self.send_text)
        composer_layout.addWidget(self.input, 1)
        composer_layout.addWidget(self.record_btn)
        composer_layout.addWidget(self.send_btn)

        bottom = QFrame()
        bottom.setObjectName("bottom")
        bottom_layout = QVBoxLayout(bottom)
        bottom_layout.setContentsMargins(150, 18, 150, 22)
        bottom_layout.addWidget(composer)

        content_layout.addWidget(header)
        content_layout.addWidget(self.chat_list, 1)
        content_layout.addWidget(bottom)

        main.addWidget(sidebar)
        main.addWidget(content, 1)
        self.setCentralWidget(root)

        self.add_message("assistant", "你好，我是你的树莓派 AI 语音助手。可以直接打字，也可以点录音和我说话。")

    def _apply_style(self) -> None:
        QApplication.instance().setFont(QFont("Microsoft YaHei UI", 10))
        self.setStyleSheet(
            """
            QMainWindow { background: #fafafa; }
            #sidebar { background: #f7f8fb; border-right: 1px solid #e7e9ee; }
            #brand { font-size: 22px; font-weight: 700; color: #20242a; padding: 8px 4px 14px; }
            #primaryNav {
                background: #eaf2ff; color: #0b78ff; border: 1px solid #cfe0ff;
                border-radius: 8px; padding: 11px 14px; text-align: left; font-weight: 700;
            }
            #sideTip { color: #657083; line-height: 1.5; padding: 10px 4px; }
            #footer { color: #8c95a3; border-top: 1px solid #e3e6ec; padding-top: 16px; }
            #header { background: #ffffff; border-bottom: 1px solid #eceef2; min-height: 78px; }
            #title { font-size: 18px; font-weight: 700; color: #222831; }
            #status { font-size: 12px; color: #b4bac4; }
            #chatList { background: #ffffff; border: none; padding: 28px 18%; outline: none; }
            #chatList::item { border: none; }
            #bubbleUser {
                background: #eaf2ff; border: 1px solid #cfe0ff; border-radius: 8px;
            }
            #bubbleAssistant {
                background: #f4f5f7; border: 1px solid #eceef2; border-radius: 8px;
            }
            #bubbleName { color: #6c7480; font-size: 12px; font-weight: 700; }
            #bubbleText { color: #1f242d; font-size: 15px; line-height: 1.45; }
            #bottom { background: #ffffff; }
            #composer {
                background: #ffffff; border: 1px solid #bfd8ff; border-radius: 18px;
            }
            QLineEdit {
                border: none; background: transparent; font-size: 16px;
                padding: 8px 6px; color: #1f242d;
            }
            QPushButton {
                background: #f3f5f8; color: #20242a; border: none;
                border-radius: 8px; padding: 10px 16px; font-weight: 600;
            }
            QPushButton:hover { background: #e9edf4; }
            QPushButton:disabled { color: #aab1bd; background: #f4f5f7; }
            """
        )

    def add_message(self, role: str, text: str) -> None:
        item = QListWidgetItem()
        bubble = Bubble(role, text)
        item.setSizeHint(bubble.sizeHint())
        self.chat_list.addItem(item)
        self.chat_list.setItemWidget(item, bubble)
        self.chat_list.scrollToBottom()

    def clear_chat(self) -> None:
        self.chat_list.clear()
        if self.client:
            self.client.messages = self.client.messages[:1]
        self.add_message("assistant", "新对话已开始。")

    def send_text(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        if not self.client:
            QMessageBox.warning(self, "配置提示", "请先配置 DASHSCOPE_API_KEY")
            return
        self.input.clear()
        self.add_message("user", text)
        self._start_chat(text)

    def _start_chat(self, text: str) -> None:
        self._set_busy(True, "正在思考...")
        self.chat_thread = QThread()
        self.chat_worker = ChatWorker(self.client, text)
        self.chat_worker.moveToThread(self.chat_thread)
        self.chat_thread.started.connect(self.chat_worker.run)
        self.chat_worker.finished.connect(self._on_chat_finished)
        self.chat_worker.failed.connect(self._on_error)
        self.chat_worker.finished.connect(self.chat_thread.quit)
        self.chat_worker.failed.connect(self.chat_thread.quit)
        self.chat_worker.finished.connect(self.chat_worker.deleteLater)
        self.chat_worker.failed.connect(self.chat_worker.deleteLater)
        self.chat_thread.finished.connect(self.chat_thread.deleteLater)
        self.chat_thread.start()

    def _on_chat_finished(self, answer: str) -> None:
        self.add_message("assistant", answer)
        self._set_busy(False, "内容由阿里云 AI 生成，请仔细甄别")
        if self.settings.enable_tts:
            self._start_tts(answer)

    def toggle_recording(self) -> None:
        if self.record_thread and self.record_thread.isRunning():
            self.stop_recording.set()
            self.record_btn.setEnabled(False)
            self.record_btn.setText("识别中...")
            self.status_label.setText("正在识别语音...")
            return
        if not self.client:
            QMessageBox.warning(self, "配置提示", "请先配置 DASHSCOPE_API_KEY")
            return
        self.stop_recording.clear()
        self.record_thread = QThread()
        self.record_worker = RecorderWorker(
            self.client,
            self.stop_recording,
            self.settings.audio_sample_rate,
            self.settings.audio_input_device,
        )
        self.record_worker.moveToThread(self.record_thread)
        self.record_thread.started.connect(self.record_worker.run)
        self.record_worker.finished.connect(self._on_transcribed)
        self.record_worker.failed.connect(self._on_error)
        self.record_worker.finished.connect(self.record_thread.quit)
        self.record_worker.failed.connect(self.record_thread.quit)
        self.record_worker.finished.connect(self.record_worker.deleteLater)
        self.record_worker.failed.connect(self.record_worker.deleteLater)
        self.record_thread.finished.connect(self.record_thread.deleteLater)
        self.record_thread.start()
        self.record_btn.setText("停止")
        self.status_label.setText("正在录音...")

    def _on_transcribed(self, text: str) -> None:
        self.record_btn.setEnabled(True)
        self.record_btn.setText("录音")
        self.add_message("user", text)
        self._start_chat(text)

    def _start_tts(self, text: str) -> None:
        self.tts_thread = QThread()
        self.tts_worker = TtsWorker(self.client, text)
        self.tts_worker.moveToThread(self.tts_thread)
        self.tts_thread.started.connect(self.tts_worker.run)
        self.tts_worker.finished.connect(self._play_audio)
        self.tts_worker.failed.connect(lambda msg: self.status_label.setText(f"TTS 失败：{msg}"))
        self.tts_worker.finished.connect(self.tts_thread.quit)
        self.tts_worker.failed.connect(self.tts_thread.quit)
        self.tts_worker.finished.connect(self.tts_worker.deleteLater)
        self.tts_worker.failed.connect(self.tts_worker.deleteLater)
        self.tts_thread.finished.connect(self.tts_thread.deleteLater)
        self.tts_thread.start()

    def _play_audio(self, audio_path: str) -> None:
        commands = [
            ["mpg123", "-q", audio_path],
            ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", audio_path],
        ]
        for command in commands:
            try:
                subprocess.Popen(command)
                return
            except FileNotFoundError:
                continue
        self.status_label.setText("已生成语音，但未找到 mpg123 或 ffplay 播放器")

    def _on_error(self, message: str) -> None:
        self.record_btn.setEnabled(True)
        self.record_btn.setText("录音")
        self._set_busy(False, f"出错：{message}")
        QMessageBox.warning(self, "运行出错", message)

    def _set_busy(self, busy: bool, status: str) -> None:
        self.send_btn.setDisabled(busy)
        self.input.setDisabled(busy)
        self.record_btn.setDisabled(busy)
        self.status_label.setText(status)


def main() -> int:
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(APP_DIR / "icon.png")))
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
