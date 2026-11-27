"""One-shot verification of the Tavily web-search integration.

Checks, in order:
  1. The SDK works against the live API with the configured key.
  2. Config picks the key up and tavily_enabled() is True.
  3. build_tools() offers web_search/web_fetch WITH an input_schema
     (the property that keeps them alive on the OpenAI/NIM/Gemini path).
  4. build_tools() translated to OpenAI format keeps both tools.
  5. dispatch("web_search", ...) executes end-to-end.
  6. dispatch("web_fetch", ...) executes end-to-end.
  7. allowed_apps=["web"] restriction keeps the tools (Scheduled Tasks gating).
Run:  python _test_tavily.py
"""
import json
import os
import sys

# Load .env the same way the app does.
from dotenv import load_dotenv
load_dotenv(override=True)

failures = []


def check(label: str, cond: bool, detail: str = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))
    if not cond:
        failures.append(label)


print("== 1. Live Tavily API ==")
from tavily import TavilyClient
key = os.getenv("TAVILY_API_KEY", "")
check("TAVILY_API_KEY present in env", bool(key), f"{key[:12]}…" if key else "missing")
client = TavilyClient(api_key=key)
resp = client.search("current exchange rate USD to KES", max_results=3)
results = resp.get("results") or []
check("live search returned results", len(results) > 0, f"{len(results)} results, {resp.get('response_time')}s")
if results:
    print(f"        first: {results[0].get('title')!r} -> {results[0].get('url')}")

print("== 2. Config wiring ==")
from hermes.config import Config
check("Config.TAVILY_API_KEY set", bool(Config.TAVILY_API_KEY))
check("Config.tavily_enabled() is True", Config.tavily_enabled())

print("== 3. build_tools offers Tavily web tools ==")
from hermes.tools import build_tools, LOCAL_TOOLS, dispatch
tools = build_tools()
by_name = {t.get("name"): t for t in tools}
ws, wf = by_name.get("web_search"), by_name.get("web_fetch")
check("web_search offered", ws is not None)
check("web_fetch offered", wf is not None)
check("web_search has input_schema", bool(ws and ws.get("input_schema")))
check("web_search requires query", "query" in (ws or {}).get("input_schema", {}).get("properties", {}))
check("native server tool NOT offered alongside", not any(t.get("type", "").startswith("web_search_20") for t in tools))
check("web_search in LOCAL_TOOLS", "web_search" in LOCAL_TOOLS)
check("web_fetch in LOCAL_TOOLS", "web_fetch" in LOCAL_TOOLS)

print("== 4. OpenAI-path translation keeps them ==")
from hermes.agent import _to_openai_tools
oa = _to_openai_tools(tools)
oa_names = {t["function"]["name"] for t in oa}
check("web_search survives _to_openai_tools", "web_search" in oa_names)
check("web_fetch survives _to_openai_tools", "web_fetch" in oa_names)

print("== 5. dispatch web_search end-to-end ==")
content, is_error, media, blocks = dispatch(
    "web_search",
    {"query": "Nairobi weather today", "time_range": "day", "max_results": 3},
    active_business=None,
)
payload = json.loads(content)
check("dispatch web_search ok", (not is_error) and payload.get("ok"), payload.get("error", ""))
check("results shaped (title/url/snippet)", all(
    {"title", "url", "snippet"} <= set(r) for r in payload.get("results", [])
))
print(f"        {payload.get('result_count')} results")

print("== 6. dispatch web_fetch end-to-end ==")
if results:
    url = results[0].get("url")
else:
    url = "https://example.com"
content, is_error, media, blocks = dispatch("web_fetch", {"url": url}, active_business=None)
payload = json.loads(content)
check("dispatch web_fetch ok", (not is_error) and payload.get("ok"), payload.get("error", ""))
check("content returned", len(payload.get("content") or "") > 0, f"{len(payload.get('content') or '')} chars")

print("== 7. allowed_apps=['web'] keeps the tools ==")
restricted = build_tools(allowed_apps=["web"])
r_names = {t.get("name") for t in restricted}
check("web_search kept under 'web' allow-list", "web_search" in r_names)
check("send_email dropped under 'web' allow-list", "send_email" not in r_names)

print()
if failures:
    print(f"RESULT: {len(failures)} FAILURE(S): {failures}")
    sys.exit(1)
print("RESULT: ALL CHECKS PASSED")
