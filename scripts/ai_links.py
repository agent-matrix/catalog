#!/usr/bin/env python3
"""Print the "Open in ChatGPT / Claude" links for README.md.

The links carry docs/ai/link-prompt.txt as a URL parameter. These
parameters are not officially documented by OpenAI or Anthropic and may
change; the full copy-paste prompt (docs/ai/chat-prompt.txt) always works.
Re-run after editing the prompt and paste the output into README.md
(scripts/test_submission.py fails until they match).
"""
import urllib.parse
from pathlib import Path

PROMPT = Path(__file__).resolve().parents[1] / "docs" / "ai" / "link-prompt.txt"


def links() -> dict[str, str]:
    q = urllib.parse.quote(PROMPT.read_text(encoding="utf-8").strip(), safe="")
    return {"ChatGPT": f"https://chatgpt.com/?q={q}", "Claude": f"https://claude.ai/new?q={q}"}


if __name__ == "__main__":
    for name, url in links().items():
        print(f"{name}: {url}\n")
