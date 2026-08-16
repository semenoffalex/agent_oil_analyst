"""Tests for web search with yellow-press denylist filter (ADR 0007).

DuckDuckGo integration + domain-based filtering. Uses mocks to avoid network calls.
"""

from unittest.mock import patch, MagicMock

import pytest

from analyst.web import (
    WebSearchRequest,
    WebSearchResult,
    search_web,
    _is_denylisted,
    _filter_results,
)


class TestDenylistFiltering:
    def test_known_yellow_press_domain(self) -> None:
        assert _is_denylisted("https://sputniknews.com/article") is True
        assert _is_denylisted("https://www.tass.ru/news/123") is True

    def test_legitimate_news_domain(self) -> None:
        assert _is_denylisted("https://reuters.com/markets/oil") is False
        assert _is_denylisted("https://bloomberg.com/news/opec") is False

    def test_unknown_domain_defaults_allowed(self) -> None:
        assert _is_denylisted("https://unknown-site.xyz/article") is False

    def test_partial_url_matching(self) -> None:
        # Domain matching should work on any part of the URL
        assert _is_denylisted("http://sputniknews.com/more/path") is True


class TestWebSearchResult:
    def test_result_structure(self) -> None:
        result = WebSearchResult(
            query="oil prices",
            results=[
                {"title": "Oil Price Update", "url": "https://reuters.com/oil", "snippet": "Prices rose..."},
            ],
            sources_used=["duckduckgo"],
        )
        assert result.query == "oil prices"
        assert len(result.results) == 1
        assert result.sources_used == ["duckduckgo"]


class TestWebSearchPipeline:
    def test_search_returns_filtered_results(self) -> None:
        mock_response = [
            {"title": "OPEC Meeting", "url": "https://reuters.com/opec", "snippet": "OPEC decides..."},
            {"title": "Fake Oil News", "url": "https://sputniknews.com/fake", "snippet": "Fake content"},
            {"title": "Brent Crude Update", "url": "https://bloomberg.com/brent", "snippet": "Brent rose..."},
        ]

        with patch("analyst.web.ddg_search", return_value=mock_response):
            result = search_web(WebSearchRequest(query="oil prices"))

        assert len(result.results) == 2  # Sputnik filtered out
        urls = [r["url"] for r in result.results]
        assert "https://sputniknews.com/fake" not in urls

    def test_search_empty_when_all_filtered(self) -> None:
        mock_response = [
            {"title": "Fake 1", "url": "https://tass.ru/fake1", "snippet": "Fake"},
            {"title": "Fake 2", "url": "https://sputniknews.com/fake2", "snippet": "Fake"},
        ]

        with patch("analyst.web.ddg_search", return_value=mock_response):
            result = search_web(WebSearchRequest(query="oil prices"))

        assert len(result.results) == 0

    def test_search_handles_empty_ddg_results(self) -> None:
        with patch("analyst.web.ddg_search", return_value=[]):
            result = search_web(WebSearchRequest(query="nonexistent topic xyz"))

        assert len(result.results) == 0
        assert result.sources_used == ["duckduckgo"]


class TestFilterResults:
    def test_removes_denylisted_domains(self) -> None:
        results = [
            {"title": "Good", "url": "https://reuters.com/oil", "snippet": "Good news"},
            {"title": "Bad", "url": "https://sputniknews.com/fake", "snippet": "Bad news"},
        ]
        filtered = _filter_results(results)
        assert len(filtered) == 1
        assert filtered[0]["title"] == "Good"

    def test_preserves_order(self) -> None:
        results = [
            {"title": "First", "url": "https://reuters.com/1", "snippet": "S"},
            {"title": "Bad", "url": "https://tass.ru/2", "snippet": "S"},
            {"title": "Third", "url": "https://bloomberg.com/3", "snippet": "S"},
        ]
        filtered = _filter_results(results)
        assert len(filtered) == 2
        assert filtered[0]["title"] == "First"
        assert filtered[1]["title"] == "Third"
