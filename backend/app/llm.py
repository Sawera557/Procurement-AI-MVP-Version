"""LLM wrapper: Claude -> Gemini -> NVIDIA (OpenAI-compatible), first configured provider that answers wins.
Every caller must still have a deterministic fallback for when no provider works."""
import json
import logging
import re
import time

import httpx

from .config import get_settings

log = logging.getLogger(__name__)
_client = None


def providers() -> list[str]:
    s = get_settings()
    return [n for n, k in (("gemini", s.gemini_api_key), ("anthropic", s.anthropic_api_key), ("nvidia", s.nvidia_api_key)) if k]


def available() -> bool:
    return bool(providers())


def _anthropic(system: str, prompt: str, max_tokens: int) -> str:
    global _client
    import anthropic

    s = get_settings()
    _client = _client or anthropic.Anthropic(api_key=s.anthropic_api_key)
    msg = _client.messages.create(model=s.llm_model, max_tokens=max_tokens, system=system,
                                  messages=[{"role": "user", "content": prompt}])
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


def _gemini(system: str, prompt: str, max_tokens: int) -> str:
    s = get_settings()
    last = None
    for model in dict.fromkeys([s.gemini_model, "gemini-flash-latest"]):
        for attempt in range(1):  # a 503 "high demand" moves straight on to the next model
            r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                           headers={"x-goog-api-key": s.gemini_api_key}, timeout=25,
                           json={"systemInstruction": {"parts": [{"text": system}]},
                                 "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                                 "generationConfig": {"maxOutputTokens": max_tokens + 1500, "temperature": 0.2}})
            if r.status_code == 200:
                parts = r.json()["candidates"][0]["content"].get("parts", [])
                return "".join(p.get("text", "") for p in parts if not p.get("thought"))
            last = f"{model}: {r.status_code}"
            if r.status_code == 503 and attempt == 0:
                time.sleep(2)
                continue
            break
    raise RuntimeError(f"all Gemini models failed ({last})")


def _nvidia(system: str, prompt: str, max_tokens: int) -> str:
    s = get_settings()
    r = httpx.post("https://integrate.api.nvidia.com/v1/chat/completions",
                   headers={"Authorization": f"Bearer {s.nvidia_api_key}"}, timeout=60,
                   json={"model": s.nvidia_model, "max_tokens": max_tokens + 1500, "temperature": 0.2,
                         "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"] or ""


_IMPL = {"anthropic": _anthropic, "gemini": _gemini, "nvidia": _nvidia}


_down: dict[str, float] = {}  # circuit breaker: provider -> time until which it is skipped


def complete(system: str, prompt: str, max_tokens: int = 2000) -> str | None:
    names = providers()
    live = [n for n in names if _down.get(n, 0) < time.time()] or names
    for name in live:
        try:
            out = _IMPL[name](system, prompt, max_tokens)
            if out and out.strip():
                return out
        except Exception as exc:
            _down[name] = time.time() + 180
            log.warning("LLM provider %s failed (skipped for 3 min): %s", name, str(exc)[:200])
    return None


def parse_json(text: str | None):
    if not text:
        return None
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            return None
    return None


def complete_json(system: str, prompt: str, max_tokens: int = 4000):
    return parse_json(complete(system + "\nRespond with valid JSON only, no commentary.", prompt, max_tokens))
