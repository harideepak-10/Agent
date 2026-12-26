"""Thin LLM wrapper — Anthropic or Groq — that returns parsed JSON."""
from __future__ import annotations

import base64
import json
import re
from typing import Optional, Protocol

from .config import settings


class LLMClient(Protocol):
    def complete_json(self, system: str, user: str) -> dict: ...
    def complete_text(self, system: str, user: str) -> str: ...


def _parse_json(text: str) -> dict:
    """Parse a JSON object, tolerating surrounding markdown/prose safely."""
    raw = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S | re.I)
    candidate = fence.group(1).strip() if fence else raw

    try:
        value = json.loads(candidate)
    except json.JSONDecodeError:
        # Find the first complete top-level JSON object while respecting
        # quoted strings, escaped quotes and braces embedded in string values.
        start = candidate.find("{")
        if start < 0:
            raise ValueError("AI response did not contain a JSON object.")
        depth = 0
        in_string = False
        escaped = False
        end = None
        for index in range(start, len(candidate)):
            char = candidate[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    end = index + 1
                    break
        if end is None:
            raise ValueError("AI response contained incomplete JSON. Try a smaller or clearer file.")
        try:
            value = json.loads(candidate[start:end])
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"AI returned invalid JSON near character {exc.pos}. "
                "Please retry the upload or split the document into smaller files."
            ) from exc

    if not isinstance(value, dict):
        raise ValueError("AI response must be a JSON object.")
    return value


Image = tuple[str, bytes, str]     # (media type, bytes, label shown just before the photo)


class AnthropicClient:
    supports_images = True

    def __init__(self, api_key: str, model: str):
        import anthropic

        self._client = anthropic.Anthropic(api_key=api_key)
        self._model = model

    def complete_text(self, system: str, user: str, images: Optional[list[Image]] = None) -> str:
        content: object = user
        if images:
            content = []
            for media_type, data, label in images:
                content.append({"type": "text", "text": label})
                content.append({"type": "image", "source": {"type": "base64", "media_type": media_type,
                                                            "data": base64.b64encode(data).decode()}})
            content.append({"type": "text", "text": user})
        resp = self._client.messages.create(
            model=self._model,
            max_tokens=8192,
            system=system,
            messages=[{"role": "user", "content": content}],
        )
        if getattr(resp, "stop_reason", None) == "max_tokens":
            raise ValueError("AI response was truncated because the output was too large. Split the attachment into smaller files and retry.")
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")

    def complete_json(self, system: str, user: str, images: Optional[list[Image]] = None) -> dict:
        return _parse_json(self.complete_text(system + "\nRespond with JSON only.", user, images))

    def search_json(self, system: str, user: str, domains: list[str], max_uses: int = 10) -> dict:
        """Let Claude search the web (only `domains`) and answer with JSON."""
        tool = {"type": settings.anthropic_web_search_tool, "name": "web_search", "max_uses": max_uses,
                "user_location": {"type": "approximate", "country": settings.market_country}}
        if domains:
            tool["allowed_domains"] = domains
        messages = [{"role": "user", "content": user}]
        for _ in range(4):        # a long search can pause part-way; send it back to carry on
            resp = self._client.messages.create(
                model=self._model, max_tokens=6000, system=system + "\nFinish with the JSON only.",
                messages=messages, tools=[tool],
            )
            if getattr(resp, "stop_reason", None) != "pause_turn":
                break
            messages = [messages[0], {"role": "assistant", "content": resp.content}]
        texts = [b.text for b in resp.content if getattr(b, "type", "") == "text"]
        for t in reversed(texts):                      # the JSON is usually the last text block
            try:
                return _parse_json(t)
            except (ValueError, json.JSONDecodeError):
                continue
        return _parse_json("".join(texts))


class GroqClient:
    def __init__(self, api_key: str, model: str):
        from groq import Groq

        self._client = Groq(api_key=api_key)
        self._model = model

    def _chat(self, system: str, user: str, json_mode: bool) -> str:
        kwargs = {"response_format": {"type": "json_object"}} if json_mode else {}
        resp = self._client.chat.completions.create(
            model=self._model,
            temperature=0,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            **kwargs,
        )
        return resp.choices[0].message.content or ""

    def complete_text(self, system: str, user: str) -> str:
        return self._chat(system, user, json_mode=False)

    def complete_json(self, system: str, user: str) -> dict:
        return _parse_json(self._chat(system + "\nRespond with JSON only.", user, json_mode=True))


def get_llm() -> Optional[LLMClient]:
    """Returns None when no provider/key is configured — analysis then runs on rules only."""
    provider = settings.llm_provider.lower()
    if provider == "anthropic" and settings.anthropic_api_key:
        return AnthropicClient(settings.anthropic_api_key, settings.anthropic_model)
    if provider == "groq" and settings.groq_api_key:
        return GroqClient(settings.groq_api_key, settings.groq_model)
    return None
