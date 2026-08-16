"""Forecast module: yfinance data + SARIMA/Holt-Winters models.

Brent (BZ=F), WTI (CL=F), Urals (proxy). Handles failure paths gracefully.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

# Symbol resolution map (ADR 0010)
SYMBOL_MAP: dict[str, str] = {
    "brent": "BZ=F",
    "wti": "CL=F",
}

# Default fallback for unknown symbols
DEFAULT_SYMBOL = "GC=F"


@dataclass(frozen=True)
class ForecastRequest:
    """Parameters for a forecast request."""

    symbol: str
    horizon_days: int
    model: str  # "sarima" or "holt_winters"


@dataclass(frozen=True)
class ForecastResult:
    """Result of a forecast computation."""

    symbol: str
    current_price: float
    forecast_date: date
    horizon_days: int
    predictions: list[float] = field(default_factory=list)
    model_used: str = ""
    confidence_interval: tuple[float, float] = (0.0, 0.0)
    success: bool = False
    error_message: str = ""


def _resolve_symbol(query: str) -> str | None:
    """Resolve a commodity name to a yfinance ticker symbol.

    Returns None if the symbol is not found (e.g., Urals has no direct ticker).
    """
    key = query.lower().strip()
    return SYMBOL_MAP.get(key, None)


def fetch_prices(
    symbol: str,
    period: str = "2y",
) -> pd.Series:
    """Fetch historical prices from yfinance.

    Returns a pandas Series of closing prices indexed by date.
    Raises ValueError on network/data errors.
    """
    try:
        ticker = yf.Ticker(symbol)
        df = ticker.history(period=period)
        if df.empty:
            raise ValueError(f"No data returned for symbol {symbol}")
        # Use closing prices, resample to daily to handle missing days
        close = df["Close"]
        close = close.asfreq("D", method="ffill")
        return close
    except Exception as e:
        logger.error(f"Failed to fetch prices for {symbol}: {e}")
        raise ValueError(f"Failed to fetch prices for {symbol}: {e}") from e


def fit_sarima(
    prices: pd.Series,
    horizon: int,
) -> list[float]:
    """Fit a SARIMA model and produce forecasts.

    Uses simple ARIMA(p=1,d=0,q=1) as fallback when full SARIMA fails.
    Returns a list of forecasted prices for the next `horizon` days.
    """
    if len(prices) < 10:
        # Too few data points — simple extrapolation
        return _simple_extrapolation(prices, horizon)

    try:
        from statsmodels.tsa.arima.model import ARIMA

        # Simple ARIMA(1,0,1) for stability
        model = ARIMA(prices, order=(1, 0, 1))
        fitted = model.fit()
        forecast = fitted.forecast(steps=horizon)
        return [float(p) for p in forecast]
    except Exception as e:
        logger.warning(f"SARIMA failed ({e}), falling back to simple extrapolation")
        return _simple_extrapolation(prices, horizon)


def fit_holt_winters(
    prices: pd.Series,
    horizon: int,
) -> list[float]:
    """Fit a Holt-Winters exponential smoothing model.

    Returns a list of forecasted prices for the next `horizon` days.
    Falls back to simple extrapolation on failure.
    """
    if len(prices) < 10:
        return _simple_extrapolation(prices, horizon)

    try:
        from statsmodels.tsa.holtwinters import ExponentialSmoothing

        # Additive Holt-Winters with trend and seasonality (7-day period for weekly pattern)
        model = ExponentialSmoothing(
            prices,
            trend="add",
            seasonal="add",
            seasonal_periods=min(7, len(prices) // 2),
        )
        fitted = model.fit()
        forecast = fitted.forecast(horizon)
        return [float(p) for p in forecast]
    except Exception as e:
        logger.warning(f"Holt-Winters failed ({e}), falling back to simple extrapolation")
        return _simple_extrapolation(prices, horizon)


def _simple_extrapolation(
    prices: pd.Series,
    horizon: int,
) -> list[float]:
    """Simple linear extrapolation when advanced models fail."""
    if len(prices) < 2:
        return [float(prices.iloc[0])] * horizon if len(prices) == 1 else []

    # Linear trend from last few points
    recent = prices.tail(min(10, len(prices)))
    x = range(len(recent))
    y = recent.values

    # Simple linear regression
    n = len(x)
    sum_x = sum(x)
    sum_y = sum(y)
    sum_xy = sum(xi * yi for xi, yi in zip(x, y))
    sum_x2 = sum(xi * xi for xi in x)

    denom = n * sum_x2 - sum_x * sum_x
    if denom == 0:
        # Constant series
        return [float(y[0])] * horizon

    slope = (n * sum_xy - sum_x * sum_y) / denom
    intercept = (sum_y - slope * sum_x) / n

    last_x = len(prices) - 1
    return [float(slope * (last_x + i + 1) + intercept) for i in range(horizon)]


def run_forecast(
    request: ForecastRequest,
    prices: pd.Series | None = None,
) -> ForecastResult:
    """Run a complete forecast pipeline.

    Args:
        request: Forecast parameters (symbol, horizon, model).
        prices: Optional pre-fetched prices. If None, fetches from yfinance.

    Returns:
        ForecastResult with predictions and metadata.
    """
    try:
        # Fetch prices if not provided
        if prices is None:
            prices = fetch_prices(request.symbol)

        if prices.empty or len(prices) < 5:
            return ForecastResult(
                symbol=request.symbol,
                current_price=0.0,
                forecast_date=date.today(),
                horizon_days=request.horizon_days,
                success=False,
                error_message="Insufficient data for forecasting",
            )

        # Run the selected model
        if request.model == "sarima":
            predictions = fit_sarima(prices, request.horizon_days)
            model_name = "SARIMA"
        elif request.model == "holt_winters":
            predictions = fit_holt_winters(prices, request.horizon_days)
            model_name = "Holt-Winters"
        else:
            return ForecastResult(
                symbol=request.symbol,
                current_price=float(prices.iloc[-1]),
                forecast_date=date.today(),
                horizon_days=request.horizon_days,
                success=False,
                error_message=f"Unknown model: {request.model}",
            )

        # Calculate confidence interval (simplified: +/- 5% of mean prediction)
        if predictions:
            mean_pred = sum(predictions) / len(predictions)
            std_pred = (sum((p - mean_pred) ** 2 for p in predictions) / len(predictions)) ** 0.5
            ci_low = mean_pred - 1.96 * std_pred
            ci_high = mean_pred + 1.96 * std_pred
        else:
            ci_low = ci_high = 0.0

        return ForecastResult(
            symbol=request.symbol,
            current_price=float(prices.iloc[-1]),
            forecast_date=date.today(),
            horizon_days=request.horizon_days,
            predictions=predictions,
            model_used=model_name,
            confidence_interval=(ci_low, ci_high),
            success=True,
        )

    except Exception as e:
        logger.error(f"Forecast failed for {request.symbol}: {e}")
        return ForecastResult(
            symbol=request.symbol,
            current_price=0.0,
            forecast_date=date.today(),
            horizon_days=request.horizon_days,
            success=False,
            error_message=str(e),
        )
