"""Web search with DuckDuckGo + yellow-press denylist filter (ADR 0007).

Filters results by domain against a configured denylist. Returns clean results.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from ddgs import DDGS

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WebSearchRequest:
    """Parameters for a web search."""

    query: str
    max_results: int = 10


@dataclass(frozen=True)
class WebSearchResult:
    """Result of a web search with filtering applied."""

    query: str
    results: list[dict[str, str]] = field(default_factory=list)
    sources_used: list[str] = field(default_factory=lambda: ["duckduckgo"])


def _is_denylisted(url: str, denylist: set[str] | None = None) -> bool:
    """Check if a URL's domain matches any entry in the denylist."""
    if denylist is None:
        from analyst.config import load_denylist
        denylist = load_denylist()

    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        # Remove www. prefix for matching
        domain = domain.replace("www.", "")
        for blocked in denylist:
            blocked_clean = blocked.lower().replace("www.", "")
            if domain == blocked_clean or domain.endswith("." + blocked_clean):
                return True
    except Exception as e:
        logger.warning(f"Failed to parse URL {url} for denylist check: {e}")
        return False

    return False


def _filter_results(
    results: list[dict[str, str]],
    denylist: set[str] | None = None,
) -> list[dict[str, str]]:
    """Filter out denylisted URLs from search results."""
    return [r for r in results if not _is_denylisted(r.get("url", ""), denylist)]


def ddg_search(query: str, max_results: int = 10) -> list[dict[str, str]]:
    """Search DuckDuckGo and return raw results."""
    try:
        with DDGS() as ddgs:
            responses = list(ddgs.text(query, max_results=max_results))
            return [
                {
                    "title": r.get("title", ""),
                    "url": r.get("href", ""),
                    "snippet": r.get("body", ""),
                }
                for r in responses
            ]
    except Exception as e:
        logger.error(f"DuckDuckGo search failed for '{query}': {e}")
        return []


def search_web(
    request: WebSearchRequest,
) -> WebSearchResult:
    """Run a web search with denylist filtering.

    Args:
        request: Search parameters (query, max_results).

    Returns:
        WebSearchResult with filtered results from DuckDuckGo.
    """
    raw_results = ddg_search(request.query, request.max_results)
    filtered = _filter_results(raw_results)

    return WebSearchResult(
        query=request.query,
        results=filtered,
        sources_used=["duckduckgo"],
    )
