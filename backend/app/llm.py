"""LLM pool: Claude, Gemini and a set of NVIDIA-hosted models (one OpenAI-compatible key serves them all).

* `complete()` RACES a few providers at once and returns the first good answer, so one slow or dead provider no longer
  stalls the workflow (a Gemini timeout used to cost 25 s per call).
* `tier="fast"` (extraction, scoring) prefers small quick models; `tier="strong"` (requirements, negotiation, summaries)
  prefers large ones.
* `complete_json_many()` asks several DIFFERENT models the same question so callers can cross-check (e.g. a quoted price).
* Every caller must still have a deterministic fallback for when no provider works.
"""
import json
import logging
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx

from .config import get_settings

log = logging.getLogger(__name__)
_client = None
_tl = threading.local()  # token usage of the call running on this thread (set by providers that report it)
_calls: deque = deque(maxlen=1000)  # recent calls, newest last: for the usage summary (in memory; resets on restart)
_calls_lock = threading.Lock()
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"


def now() -> float:
    return time.perf_counter()


def record(provider: str, tier: str, started: float, chars_in: int, chars_out: int, ok: bool, tokens_in: int = 0, tokens_out: int = 0) -> None:
    """One line per model call: who answered, how long it took, how much text, and tokens when the provider reports them."""
    with _calls_lock:
        _calls.append({"at": time.time(), "provider": provider, "tier": tier, "seconds": round(time.perf_counter() - started, 2), "ok": ok,
                       "chars_in": chars_in, "chars_out": chars_out, "tokens_in": tokens_in, "tokens_out": tokens_out})


def usage_summary(last: int = 1000) -> dict:
    """Per provider: calls, failures, average seconds and tokens. Never contains prompt text."""
    with _calls_lock:
        rows = list(_calls)[-last:]
    out: dict[str, dict] = {}
    for r in rows:
        s = out.setdefault(r["provider"], {"calls": 0, "failed": 0, "seconds": 0.0, "tokens_in": 0, "tokens_out": 0, "chars_in": 0, "chars_out": 0})
        s["calls"] += 1
        s["failed"] += 0 if r["ok"] else 1
        s["seconds"] += r["seconds"]
        for k in ("tokens_in", "tokens_out", "chars_in", "chars_out"):
            s[k] += r[k]
    for s in out.values():
        s["avg_seconds"] = round(s.pop("seconds") / s["calls"], 2)
    return {"calls": len(rows), "providers": out, "down": sorted(n for n, t in _down.items() if t > time.time())}


def _models(csv: str) -> list[str]:
    return [m.strip() for m in csv.split(",") if m.strip()]


def providers(tier: str = "fast") -> list[str]:
    """Provider names in preference order for this tier: 'anthropic', 'gemini', 'nvidia:<model>'."""
    s = get_settings()
    nv_list = _models(s.nvidia_fast_models if tier == "fast" else s.nvidia_strong_models)
    if s.nvidia_model and s.nvidia_model not in nv_list:
        nv_list.append(s.nvidia_model)
    nv = [f"nvidia:{m}" for m in nv_list] if s.nvidia_api_key else []
    out: list[str] = []
    if s.anthropic_api_key:
        out.append("anthropic")
    # strong work: Gemini is a good second opinion early; fast work: small NVIDIA models answer first
    if s.gemini_api_key:
        out = out + (["gemini"] + nv if tier == "strong" else nv + ["gemini"])
    else:
        out += nv
    return list(dict.fromkeys(out))


def available() -> bool:
    return bool(providers())


def _anthropic(system: str, prompt: str, max_tokens: int, timeout: float) -> str:
    global _client
    import anthropic

    s = get_settings()
    _client = _client or anthropic.Anthropic(api_key=s.anthropic_api_key)
    msg = _client.messages.create(model=s.llm_model, max_tokens=max_tokens, system=system,
                                  messages=[{"role": "user", "content": prompt}], timeout=timeout)
    u = getattr(msg, "usage", None)
    _tl.usage = (getattr(u, "input_tokens", 0) or 0, getattr(u, "output_tokens", 0) or 0)
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


def _gemini(system: str, prompt: str, max_tokens: int, timeout: float) -> str:
    s = get_settings()
    last = None
    for model in dict.fromkeys([s.gemini_model, "gemini-flash-latest"]):
        r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                       headers={"x-goog-api-key": s.gemini_api_key}, timeout=timeout,
                       json={"systemInstruction": {"parts": [{"text": system}]},
                             "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                             "generationConfig": {"maxOutputTokens": max_tokens + 1500, "temperature": 0.2}})
        if r.status_code == 200:
            parts = r.json()["candidates"][0]["content"].get("parts", [])
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        last = f"{model}: {r.status_code}"
    raise RuntimeError(f"all Gemini models failed ({last})")


def _nvidia(model: str, system: str, prompt: str, max_tokens: int, timeout: float) -> str:
    s = get_settings()
    r = httpx.post(NVIDIA_URL, headers={"Authorization": f"Bearer {s.nvidia_api_key}"}, timeout=timeout,
                   json={"model": model, "max_tokens": max_tokens + 1500, "temperature": 0.2,
                         "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
    r.raise_for_status()
    return r.json()["choices"][0]["message"].get("content") or ""


def _timeout(tier: str, prompt: str) -> float:
    """Long documents and long answers legitimately take longer: strong tier and big prompts get more time."""
    s = get_settings()
    base = s.llm_timeout if tier == "fast" else max(s.llm_timeout, 120.0)
    return base + len(prompt) / 400  # ~+30 s for a 12k-character specification


def _call(name: str, system: str, prompt: str, max_tokens: int, timeout: float) -> str:
    if name == "anthropic":
        return _anthropic(system, prompt, max_tokens, timeout)
    if name == "gemini":
        return _gemini(system, prompt, max_tokens, timeout)
    return _nvidia(name.split(":", 1)[1], system, prompt, max_tokens, timeout)


_down: dict[str, float] = {}  # circuit breaker: provider -> time until which it is skipped


def _live(tier: str) -> list[str]:
    names = providers(tier)
    return [n for n in names if _down.get(n, 0) < time.time()] or names


def _try(name: str, system: str, prompt: str, max_tokens: int, timeout: float) -> tuple[str, str | None]:
    t0, _tl.usage = now(), (0, 0)
    try:
        out = _call(name, system, prompt, max_tokens, timeout)
        if out and out.strip():
            record(name, "text", t0, len(system) + len(prompt), len(out), True, *_tl.usage)
            return name, out
        record(name, "text", t0, len(system) + len(prompt), 0, False, *_tl.usage)
    except Exception as exc:
        record(name, "text", t0, len(system) + len(prompt), 0, False)
        _down[name] = time.time() + 180
        log.warning("LLM %s failed (skipped for 3 min): %s", name, str(exc)[:160])
    return name, None


def _race(names: list[str], system: str, prompt: str, max_tokens: int, timeout: float, accept=lambda t: True) -> tuple[str, str] | None:
    """Ask `names` at the same time; first answer that passes `accept` wins."""
    if not names:
        return None
    ex = ThreadPoolExecutor(max_workers=len(names))
    try:
        futs = [ex.submit(_try, n, system, prompt, max_tokens, timeout) for n in names]
        for f in as_completed(futs):
            name, out = f.result()
            if out and accept(out):
                return name, out
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return None


def complete(system: str, prompt: str, max_tokens: int = 2000, tier: str = "fast", accept=lambda t: True) -> str | None:
    names = _live(tier)
    width = max(1, get_settings().llm_race)
    for i in range(0, len(names), width):  # race the next best few; only widen the search if they all failed
        got = _race(names[i:i + width], system, prompt, max_tokens, _timeout(tier, prompt), accept)
        if got:
            return got[1]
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
    except ValueError:  # JSONDecodeError is a ValueError; fall through to the embedded-JSON search
        pass
    m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except ValueError:
            return None
    return None


def complete_json(system: str, prompt: str, max_tokens: int = 4000, tier: str = "fast"):
    """First provider whose answer actually parses as JSON wins (a model that rambles does not block the others)."""
    return parse_json(complete(system + "\nRespond with valid JSON only, no commentary.", prompt, max_tokens, tier,
                               accept=lambda t: parse_json(t) is not None))


def complete_json_many(system: str, prompt: str, n: int = 3, max_tokens: int = 2000, tier: str = "fast") -> list[tuple[str, object]]:
    """Ask up to `n` different providers the same question in parallel; returns [(provider, parsed_json)] that parsed."""
    names = _live(tier)[:max(1, n)]
    if not names:
        return []
    sys2 = system + "\nRespond with valid JSON only, no commentary."
    out: list[tuple[str, object]] = []
    with ThreadPoolExecutor(max_workers=len(names)) as ex:
        for f in as_completed([ex.submit(_try, nm, sys2, prompt, max_tokens, _timeout(tier, prompt)) for nm in names]):
            name, text = f.result()
            parsed = parse_json(text)
            if parsed is not None:
                out.append((name, parsed))
    return out
