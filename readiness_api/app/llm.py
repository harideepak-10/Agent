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

    def search_json(
        self,
        system: str,
        user: str,
        domains: list[str],
        max_uses: int = 10,
        location_country: str | None = None,
    ) -> dict:
        """Search the allowed shops, then reliably convert the result to one JSON object.

        Anthropic's web-search tool can return several assistant turns before it finishes.
        It can also finish with explanatory prose instead of the requested JSON. Keep the
        complete transcript and make one JSON-only repair request in that case; do not
        silently treat a formatting failure as "no products found".
        """
        tool = {
            "type": settings.anthropic_web_search_tool,
            "name": "web_search",
            "max_uses": max_uses,
            "user_location": {
                "type": "approximate",
                "country": (location_country or settings.market_country).upper(),
            },
        }
        if domains:
            tool["allowed_domains"] = domains

        messages = [{"role": "user", "content": user}]
        response = None
        max_search_rounds = min(12, max(6, (max_uses + 3) // 4))
        for _ in range(max_search_rounds):
            response = self._client.messages.create(
                model=self._model,
                max_tokens=6000,
                system=(
                    system
                    + "\nYou must finish with exactly one valid JSON object. "
                    "Do not use markdown fences or explanatory prose."
                ),
                messages=messages,
                tools=[tool],
            )
            messages.append({"role": "assistant", "content": response.content})
            stop_reason = getattr(response, "stop_reason", None)
            if stop_reason != "pause_turn":
                break
        else:
            raise ValueError(
                "The online search did not finish after several search steps. "
                "Please retry the price check."
            )

        stop_reason = getattr(response, "stop_reason", None)
        if stop_reason == "max_tokens":
            raise ValueError(
                "The online search response was truncated. Reduce the number of items "
                "or stores and retry."
            )

        text_blocks = [
            block.text
            for block in (getattr(response, "content", None) or [])
            if getattr(block, "type", "") == "text" and getattr(block, "text", "").strip()
        ]

        def parse_price_payload(text: str) -> dict:
            payload = _parse_json(text)
            if not isinstance(payload.get("items"), list):
                raise ValueError("AI JSON did not contain the required items list.")
            return payload

        for text_block in reversed(text_blocks):
            try:
                return parse_price_payload(text_block)
            except (ValueError, json.JSONDecodeError):
                continue
        if text_blocks:
            try:
                return parse_price_payload("\n".join(text_blocks))
            except (ValueError, json.JSONDecodeError):
                pass

        # Ask the model to format the search it has already completed. No new web
        # search is triggered here, so this repair is bounded and does not consume
        # additional search-tool uses.
        repair_messages = [*messages, {
            "role": "user",
            "content": (
                "Convert the online-shopping findings in the conversation into the "
                "required JSON object now. Return exactly this shape: "
                '{"items": [{"name": "exact input item name", "store": "store", '
                '"title": "listing title", "price": 123.45, "url": "https://...", '
                '"in_stock": true}]}. Use only findings actually returned by the search. '
                "Keep each name exactly equal to an input item name. If no valid listing "
                'was found, return {"items": []}. Do not return prose or markdown.'
            ),
        }]
        repaired = self._client.messages.create(
            model=self._model,
            max_tokens=4000,
            system=(
                "You are a strict JSON formatter. Use only the information already "
                "present in the conversation. Return one valid JSON object and nothing else."
            ),
            messages=repair_messages,
        )
        if getattr(repaired, "stop_reason", None) == "max_tokens":
            raise ValueError("The online price result was truncated while formatting. Please retry.")

        repaired_text = "\n".join(
            block.text
            for block in (getattr(repaired, "content", None) or [])
            if getattr(block, "type", "") == "text"
        )
        try:
            return parse_price_payload(repaired_text)
        except (ValueError, json.JSONDecodeError) as exc:
            raise ValueError(
                "The online search completed, but the AI could not format its findings "
                "as the required JSON items list after a retry. Please retry the price check."
            ) from exc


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
