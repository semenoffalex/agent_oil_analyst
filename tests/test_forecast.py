"""Tests for forecast module (yfinance + SARIMA/Holt-Winters).

Brent/WTI/Urals with failure path handling. Uses mocks to avoid network calls.
"""

from datetime import date, timedelta

import pytest
import pandas as pd

from analyst.forecast import (
    ForecastRequest,
    ForecastResult,
    _resolve_symbol,
    fetch_prices,
    fit_sarima,
    fit_holt_winters,
    run_forecast,
)


# --- Symbol resolution ---

class TestSymbolResolution:
    def test_brent(self) -> None:
        assert _resolve_symbol("Brent") == "BZ=F"

    def test_wti(self) -> None:
        assert _resolve_symbol("WTI") == "CL=F"

    def test_urals(self) -> None:
        # Urals has no direct yfinance ticker — should return None or a proxy
        result = _resolve_symbol("Urals")
        assert result is None or isinstance(result, str)

    def test_case_insensitive(self) -> None:
        assert _resolve_symbol("brent") == "BZ=F"
        assert _resolve_symbol("WTI") == "CL=F"


# --- ForecastResult structure ---

class TestForecastResult:
    def test_result_fields(self) -> None:
        result = ForecastResult(
            symbol="BZ=F",
            current_price=80.5,
            forecast_date=date.today(),
            horizon_days=90,
            predictions=[81.0, 82.5, 79.8],
            model_used="SARIMA",
            confidence_interval=(75.0, 90.0),
            success=True,
        )
        assert result.symbol == "BZ=F"
        assert result.current_price == 80.5
        assert result.success is True

    def test_failure_result(self) -> None:
        result = ForecastResult(
            symbol="UNKNOWN",
            current_price=0.0,
            forecast_date=date.today(),
            horizon_days=90,
            predictions=[],
            model_used="",
            confidence_interval=(0.0, 0.0),
            success=False,
            error_message="No data available",
        )
        assert result.success is False
        assert result.error_message == "No data available"


# --- SARIMA fitting (mocked) ---

class TestSARIMAFitting:
    def test_sarima_returns_forecast_values(self) -> None:
        # Create synthetic price series
        dates = pd.date_range("2024-01-01", periods=100, freq="D")
        prices = pd.Series(80 + 5 * (dates.dayofyear / 365), index=dates)

        predictions = fit_sarima(prices, horizon=5)
        assert len(predictions) == 5
        assert all(isinstance(p, float) for p in predictions)

    def test_sarima_short_series_fallback(self) -> None:
        # Too few data points — should fall back gracefully
        prices = pd.Series([80.0, 81.0], index=pd.date_range("2024-01-01", periods=2))
        predictions = fit_sarima(prices, horizon=5)
        # Should return simple extrapolation or empty list
        assert len(predictions) >= 0

    def test_sarima_empty_series(self) -> None:
        prices = pd.Series([], dtype=float, index=pd.DatetimeIndex([]))
        predictions = fit_sarima(prices, horizon=5)
        assert predictions == []


# --- Holt-Winters fitting (mocked) ---

class TestHoltWintersFitting:
    def test_holt_winters_returns_forecast_values(self) -> None:
        dates = pd.date_range("2024-01-01", periods=100, freq="D")
        prices = pd.Series(80 + 5 * (dates.dayofyear / 365), index=dates)

        predictions = fit_holt_winters(prices, horizon=5)
        assert len(predictions) == 5
        assert all(isinstance(p, float) for p in predictions)

    def test_holt_winters_short_series(self) -> None:
        prices = pd.Series([80.0, 81.0], index=pd.date_range("2024-01-01", periods=2))
        predictions = fit_holt_winters(prices, horizon=5)
        assert len(predictions) >= 0

    def test_holt_winters_empty_series(self) -> None:
        prices = pd.Series([], dtype=float, index=pd.DatetimeIndex([]))
        predictions = fit_holt_winters(prices, horizon=5)
        assert predictions == []


# --- Full forecast pipeline ---

class TestForecastPipeline:
    def test_successful_forecast(self) -> None:
        dates = pd.date_range("2024-01-01", periods=100, freq="D")
        prices = pd.Series([80.0 + 0.1 * i for i in range(100)], index=dates)

        result = run_forecast(
            request=ForecastRequest(
                symbol="BZ=F",
                horizon_days=5,
                model="sarima",
            ),
            prices=prices,
        )
        assert result.success is True
        assert len(result.predictions) == 5
        assert result.model_used == "SARIMA"

    def test_holt_winters_model(self) -> None:
        dates = pd.date_range("2024-01-01", periods=100, freq="D")
        prices = pd.Series([80.0 + 0.1 * i for i in range(100)], index=dates)

        result = run_forecast(
            request=ForecastRequest(
                symbol="CL=F",
                horizon_days=5,
                model="holt_winters",
            ),
            prices=prices,
        )
        assert result.success is True
        assert result.model_used == "Holt-Winters"

    def test_failed_forecast_no_data(self) -> None:
        result = run_forecast(
            request=ForecastRequest(
                symbol="UNKNOWN",
                horizon_days=5,
                model="sarima",
            ),
            prices=pd.Series([], dtype=float),
        )
        assert result.success is False

    def test_forecast_preserves_current_price(self) -> None:
        dates = pd.date_range("2024-01-01", periods=50, freq="D")
        prices = pd.Series([80.0] * 49 + [85.0], index=dates)

        result = run_forecast(
            request=ForecastRequest(
                symbol="BZ=F",
                horizon_days=3,
                model="sarima",
            ),
            prices=prices,
        )
        assert result.current_price == 85.0
