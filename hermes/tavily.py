"""Tavily — live web search & page extraction behind the agent's web tools.

Why this source: Hermes' web browsing used to ride on Anthropic's server-side
web_search/web_fetch tools, which only exist on the Anthropic API — on the
OpenAI/NIM/Gemini path they were dropped wholesale (`_to_openai_tools` skips
tool defs without an input_schema), so a NIM-model chat simply had no web.
Tavily is a plain HTTPS API called LOCALLY from here: the tool defs carry a
real input_schema, translate cleanly to every wire protocol, and get billed
against Tavily's free tier (1,000 credits/month) instead of Anthropic's
per-search fee. It returns clean, LLM-ready snippets + URLs, not raw HTML.

When TAVILY_API_KEY is set, `web_search` / `web_fetch` are offered as local
tools (hermes.tools.build_tools) and dispatched here. Without a key,
build_tools falls back to the Anthropic server-side tools, so behaviour only
ever upgrades, never breaks.

Endpoints (via the official `tavily-python` SDK):
    search(query, ...)  -> {query, results: [{title, url, content, score}], ...}
    extract(urls, ...)  -> {results: [{url, raw_content}], failed_results: [...]}
"""
from __future__ import annotations

import logging
from typing import Any

from .config import Config

log = logging.getLogger("hermes.tavily")

# Snippet cap handed to the model per result — mirrors
# tools._search_business_knowledge's 500-char snippets. Tavily's own chunks run
# ~500 chars already; this is the guard against an outlier bloating the prompt.
_MAX_SNIPPET_CHARS = 500
# Cap on a fetched page's text. A full article is plenty for reading and
# citing; a whole site dump would eat the context window for nothing.
_MAX_FETCH_CHARS = 8_000
_MAX_SEARCH_RESULTS = 10

_VALID_TOPICS = ("general", "news", "finance")
_VALID_TIME_RANGES = ("day", "week", "month", "year")
_VALID_DEPTHS = ("basic", "advanced")


def enabled() -> bool:
    """Whether Tavily-backed web tools are usable (a key is configured)."""
    return Config.tavily_enabled()


def _client():
    """A TavilyClient built from the configured key.

    The SDK import is lazy so a deploy that hasn't pulled `tavily-python` yet
    degrades to the clean "not configured" error at dispatch time instead of
    taking down every module that imports this one at boot.
    """
    try:
        from tavily import TavilyClient
    except ImportError as exc:  # pragma: no cover - packaging guard
        raise RuntimeError(
            "The tavily-python package isn't installed — run "
            "`pip install tavily-python` to enable web search."
        ) from exc
    return TavilyClient(api_key=Config.TAVILY_API_KEY)


def web_search(
    query: str,
    *,
    max_results: int | None = None,
    topic: str | None = None,
    time_range: str | None = None,
    search_depth: str | None = None,
    include_domains: list[str] | None = None,
    exclude_domains: list[str] | None = None,
) -> dict[str, Any]:
    """Search the live web and return a compact, model-friendly result dict.

    Args:
        query: what to look for.
        max_results: 1-10 (Tavily's API allows 20; Hermes caps lower to keep
            the prompt lean). Defaults to 5.
        topic: general | news | finance. 'news' ranks recency.
        time_range: day | week | month | year — freshness filter on publish
            date, for "latest"-style questions.
        search_depth: basic (1 credit) | advanced (2 credits, stronger
            evidence). Defaults to basic — the free tier is 1,000
            credits/month and the agent re-queries anyway when a snippet is
            thin (that's what web_fetch is for).
        include_domains / exclude_domains: restrict or drop results by domain.

    Returns {ok, query, results: [{title, url, snippet, score}], ...}.
    Raises RuntimeError with a user-relayable message on failure.
    """
    if not enabled():
        raise RuntimeError(
            "Web search isn't configured — set TAVILY_API_KEY in .env to enable it."
        )
    query = (query or "").strip()
    if not query:
        raise RuntimeError("`query` is required.")

    max_results = max(1, min(int(max_results or 5), _MAX_SEARCH_RESULTS))
    topic = (topic or "general").strip().lower()
    if topic not in _VALID_TOPICS:
        topic = "general"
    time_range = (time_range or "").strip().lower() or None
    if time_range and time_range not in _VALID_TIME_RANGES:
        time_range = None
    search_depth = (search_depth or "basic").strip().lower()
    if search_depth not in _VALID_DEPTHS:
        search_depth = "basic"

    kwargs: dict[str, Any] = {
        "search_depth": search_depth,
        "topic": topic,
        "max_results": max_results,
    }
    if time_range:
        kwargs["time_range"] = time_range
    if include_domains:
        kwargs["include_domains"] = [d.strip() for d in include_domains if d.strip()]
    if exclude_domains:
        kwargs["exclude_domains"] = [d.strip() for d in exclude_domains if d.strip()]

    try:
        response = _client().search(query, **kwargs)
    except Exception as exc:  # noqa: BLE001 — surface as a clean tool error
        log.warning("Tavily search failed for %r: %s", query, exc)
        raise RuntimeError(f"Web search failed: {exc}") from exc

    results = [
        {
            "title": r.get("title") or "untitled",
            "url": r.get("url"),
            "snippet": (r.get("content") or "").strip()[:_MAX_SNIPPET_CHARS],
            "score": r.get("score"),
        }
        for r in (response.get("results") or [])
    ]
    out: dict[str, Any] = {
        "ok": True,
        "query": query,
        "results": results,
        "result_count": len(results),
        "message": (
            "Cite the source URLs in your answer. If these results are thin, "
            "fetch a specific page with web_fetch for the full text."
        ),
    }
    if not results:
        out["message"] = "No results found for this query. Try rephrasing or broadening it."
    return out


def web_fetch(url: str, *, extract_depth: str | None = None) -> dict[str, Any]:
    """Extract a page's clean text (markdown) so the model can read it directly.

    Returns {ok, url, content, truncated}. Raises RuntimeError on failure.
    """
    if not enabled():
        raise RuntimeError(
            "Web page reading isn't configured — set TAVILY_API_KEY in .env to enable it."
        )
    url = (url or "").strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        raise RuntimeError("`url` must be a full http(s) URL.")

    extract_depth = (extract_depth or "basic").strip().lower()
    if extract_depth not in _VALID_DEPTHS:
        extract_depth = "basic"

    try:
        response = _client().extract([url], extract_depth=extract_depth)
    except Exception as exc:  # noqa: BLE001 — surface as a clean tool error
        log.warning("Tavily extract failed for %r: %s", url, exc)
        raise RuntimeError(f"Couldn't read that page: {exc}") from exc

    results = response.get("results") or []
    failed = response.get("failed_results") or []
    if not results:
        reason = (failed[0].get("error") if failed else None) or "the page couldn't be extracted"
        return {
            "ok": False,
            "url": url,
            "error": f"Couldn't read that page ({reason}). Try a different URL or a search instead.",
        }

    content = (results[0].get("raw_content") or "").strip()
    truncated = len(content) > _MAX_FETCH_CHARS
    if truncated:
        content = content[:_MAX_FETCH_CHARS]
    return {
        "ok": True,
        "url": url,
        "truncated": truncated,
        "content": content,
    }
