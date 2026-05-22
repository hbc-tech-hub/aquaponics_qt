# -*- coding: utf-8 -*-
"""
Test Alibaba/Qwen OpenAI-compatible chat and optional camera-image calls.

Usage:
  python3 test_qwen_api.py
  python3 test_qwen_api.py --question "请用一句话介绍鱼菜共生"
  python3 test_qwen_api.py --image /tmp/camera.jpg --question "请描述画面"
"""

import argparse
import base64
import json
import os
import sys

try:
    import requests
except Exception as exc:
    requests = None
    REQUESTS_ERROR = exc
else:
    REQUESTS_ERROR = None


DEFAULT_BASE_URL = "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
DEFAULT_MODEL = "qwen3.6-plus"


def load_env(path=".env"):
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)


def image_part(path):
    if not path:
        return None
    with open(path, "rb") as f:
        encoded = base64.b64encode(f.read()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}


def main():
    parser = argparse.ArgumentParser(description="Test Qwen OpenAI-compatible API")
    parser.add_argument("--question", default="请只回答：API调用成功", help="Question to send")
    parser.add_argument("--image", default="", help="Optional local jpg/png image path")
    parser.add_argument("--search", action="store_true", help="Enable Alibaba Model Studio web search")
    parser.add_argument("--force-search", action="store_true", help="Force web search when --search is enabled")
    parser.add_argument("--timeout", type=int, default=20, help="Read timeout seconds")
    args = parser.parse_args()

    load_env()
    if requests is None:
        print(f"requests import failed: {REQUESTS_ERROR}")
        return 1

    base_url = os.getenv("AQUA_LLM_BASE_URL", "").strip() or DEFAULT_BASE_URL
    api_key = (
        os.getenv("AQUA_LLM_API_KEY", "").strip()
        or os.getenv("QWEN_API_KEY", "").strip()
        or os.getenv("DASHSCOPE_API_KEY", "").strip()
    )
    model = os.getenv("AQUA_LLM_MODEL", "").strip() or DEFAULT_MODEL
    if not api_key:
        print("API key missing. Set AQUA_LLM_API_KEY in .env")
        return 1

    content = args.question
    img = image_part(args.image) if args.image else None
    if img:
        content = [{"type": "text", "text": args.question}, img]

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a concise Chinese assistant."},
            {"role": "user", "content": content},
        ],
        "temperature": 0.2,
        "max_tokens": 180,
        "stream": False,
        "enable_thinking": False,
    }
    if args.search and not img:
        payload["enable_search"] = True
        payload["search_options"] = {
            "forced_search": bool(args.force_search),
            "enable_source": True,
        }
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": "Bearer " + api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    print(f"POST {url}")
    print(f"model={model}")
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=(5, args.timeout))
        print(f"status={resp.status_code}")
        if resp.status_code >= 400:
            print(resp.text[:1000])
            return 1
        data = resp.json()
        answer = data["choices"][0]["message"].get("content", "")
        if isinstance(answer, list):
            answer = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in answer)
        print("answer=" + str(answer).strip())
        return 0
    except Exception as exc:
        print(f"request failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
