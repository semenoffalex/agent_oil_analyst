"""Tests for the closed Route lists (ADR 0005).

Pure matcher, no model. A miss is a miss — the Analyst does not infer intent.
"""

from pathlib import Path

import pytest

from analyst.routes import RouteMatcher

CONFIG = Path(__file__).resolve().parent.parent / "config" / "route_lists.yaml"


@pytest.fixture(scope="module")
def matcher() -> RouteMatcher:
    return RouteMatcher.load(CONFIG)


class TestForecastVerbs:
    def test_english_forecast_verb(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("Forecast Brent for Q4")

    def test_english_predict_verb(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("Predict the price of WTI next month")

    def test_english_range_verb(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("What range should I expect for Brent?")

    def test_english_estimate_verb(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("Estimate demand growth for 2027")

    def test_english_what_if_phrase(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("What if OPEC cuts production by two million barrels?")

    def test_russian_forecast_verb(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("Спрогнозируй цену Brent на квартал")

    def test_russian_prognoz(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("Дай прогноз по нефти на следующий год")

    def test_russian_range_phrase(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("Оцени диапазон цен на Urals")

    def test_russian_what_if_phrase(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("Что если санкции расширят?")

    def test_horizon_without_verb_is_not_forecast(self, matcher: RouteMatcher) -> None:
        # ADR 0004: "Brent in 3 months" without a verb is NOT a Forecast request.
        assert not matcher.is_forecast_request("Brent in 3 months")

    def test_bare_price_question_is_not_forecast(self, matcher: RouteMatcher) -> None:
        assert not matcher.is_forecast_request("What's Brent?")

    def test_word_boundary_no_substring_match(self, matcher: RouteMatcher) -> None:
        # "forecast" matches; "forecasts" is not on the closed list and the
        # word boundary keeps it from matching as a substring.
        assert matcher.is_forecast_request("forecast")
        assert not matcher.is_forecast_request("forecasts")

    def test_case_insensitive(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("FORECAST Brent")

    def test_verb_in_russian_case_insensitive(self, matcher: RouteMatcher) -> None:
        assert matcher.is_forecast_request("ПРОГНОЗ на год")


class TestTimeSensitive:
    def test_english_today(self, matcher: RouteMatcher) -> None:
        assert matcher.is_time_sensitive("What's the Brent price today?")

    def test_english_spot(self, matcher: RouteMatcher) -> None:
        assert matcher.is_time_sensitive("Spot price for WTI now")

    def test_english_latest(self, matcher: RouteMatcher) -> None:
        assert matcher.is_time_sensitive("Latest OPEC statement on output")

    def test_russian_segodnya(self, matcher: RouteMatcher) -> None:
        assert matcher.is_time_sensitive("Сколько стоит Brent сегодня?")

    def test_russian_seychas(self, matcher: RouteMatcher) -> None:
        assert matcher.is_time_sensitive("Какой сейчас спот по WTI?")

    def test_russian_zayavlenie(self, matcher: RouteMatcher) -> None:
        assert matcher.is_time_sensitive("Последнее заявление ОПЕК")

    def test_plain_historical_question_not_time_sensitive(
        self, matcher: RouteMatcher
    ) -> None:
        assert not matcher.is_time_sensitive("How did OPEC form in 1960?")

    def test_forecast_question_without_freshness_word(
        self, matcher: RouteMatcher
    ) -> None:
        # A Forecast request is not automatically Time-sensitive.
        assert not matcher.is_time_sensitive("Forecast Brent for next quarter")


class TestIndependence:
    def test_forecast_and_time_sensitive_are_separate_lists(
        self, matcher: RouteMatcher
    ) -> None:
        # A question can be both (forecast verb + today) — both flags must be
        # derivable independently.
        q = "Forecast Brent for today"
        assert matcher.is_forecast_request(q)
        assert matcher.is_time_sensitive(q)
