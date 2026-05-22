# 树莓派 AI 语音助手

一个轻量 Qt 桌面应用，面向树莓派触摸屏/桌面环境使用。界面参考“豆包”式布局，但只保留文字对话和语音对话。

## 方案合理性

这个方案合理，适合作为树莓派第一版：

- 文本对话：使用阿里云百炼 OpenAI 兼容接口，Python 侧只需要 `openai` SDK。
- 语音识别：使用 DashScope Paraformer，把本地录音 WAV 上传识别，避免在树莓派上部署本地大模型。
- 语音合成：使用 DashScope CosyVoice，把助手回复合成为音频，再用本机播放器播放。
- UI：使用 PySide6，代码简单，适合已有 Qt/Python 项目目录。

暂时不建议第一版直接做实时流式语音唤醒和打断：它会牵涉麦克风常驻采集、回声消除、唤醒词、流式 ASR、播放打断和权限自启动。等文字和“录音后识别”跑稳后再升级更稳。

## 目录

```text
ai_voice_assistant/
  app.py
  aliyun_client.py
  audio_io.py
  config.py
  requirements.txt
  .env.example
  install_raspberry_pi.sh
  start.sh
```

## 阿里云准备

1. 开通阿里云百炼 / DashScope。
2. 创建 API Key。
3. 复制 `.env.example` 为 `.env`，填入 `DASHSCOPE_API_KEY`。

```bash
cp .env.example .env
nano .env
```

常用配置：

```bash
DASHSCOPE_API_KEY=sk-你的密钥
QWEN_MODEL=qwen-plus
ASR_MODEL=paraformer-realtime-v2
TTS_MODEL=cosyvoice-v2
TTS_VOICE=longxiaochun_v2
ENABLE_TTS=true
```

## 树莓派部署

在树莓派上进入本目录：

```bash
cd /path/to/qt/ai_voice_assistant
chmod +x install_raspberry_pi.sh start.sh
./install_raspberry_pi.sh
cp .env.example .env
nano .env
./start.sh
```

如果麦克风没有声音，先检查设备：

```bash
arecord -l
arecord -D plughw:1,0 -f cd -d 3 test.wav
aplay test.wav
```

如果播放 TTS 没声音：

```bash
mpg123 /tmp/ai_voice_assistant/reply.mp3
```

## 使用

- 输入框输入文字后点“发送”。
- 点“录音”开始说话，再点“停止”提交识别。
- 识别出的文字会自动进入对话。
- 开启 `ENABLE_TTS=true` 时，助手回复后会自动朗读。

## 后续可升级

- 接入唤醒词。
- 流式 ASR + 流式 TTS。
- 长按录音按钮。
- 系统托盘 / 开机自启动。
- 本地保存会话记录。
