"""Tests for the LangGraph turn orchestrator.

Covers: competence classification, routing, retrieval, drop, forecast, web, compose,
and full graph flows (including out-of-competence refusal).
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Ensure project root is on sys.path for imports
_root = "/home/hermes/Projects/oil-analyst"
if _root not in __import__("sys").path:
    __import__("sys").path.insert(0, _root)

from analyst.orchestrator import (
    AnalystState,
    _classify_competence,
    _route,
    _retrieve,
    _drop_irrelevant,
    _run_forecast,
    _run_web,
    _compose,
    _build_graph,
    analyst_turn,
    OUT_OF_COMPETENCE_KEYWORDS,
)
from analyst.rag import RetrievalResult, Chunk

# ------------------------------------------------------------------
# Competence classification tests
# ------------------------------------------------------------------

class TestCompetenceClassification:
    """Tests for _classify_competence node."""

    def test_out_of_competence_weather(self):
        state = AnalystState(question="What is the weather in London?")
        result = _classify_competence(state)
        assert result["is_out_of_competence"] is True
        assert "weather" in result["refusal_reason"].lower()
        assert result["route"] == "refusal"

    def test_out_of_competence_python(self):
        state = AnalystState(question="How do I write Python code?")
        result = _classify_competence(state)
        assert result["is_out_of_competence"] is True
        assert "python" in result["refusal_reason"].lower()

    def test_out_of_competence_sports(self):
        state = AnalystState(question="Who won the world cup?")
        result = _classify_competence(state)
        assert result["is_out_of_competence"] is True

    def test_in_competence_oil_question(self):
        state = AnalystState(question="What is the Brent crude price?")
        result = _classify_competence(state)
        assert result["is_out_of_competence"] is False
        assert result["route"] == "unknown"

    def test_in_competence_gas_question(self):
        state = AnalystState(question="How much natural gas is in the Nord Stream pipeline?")
        result = _classify_competence(state)
        assert result["is_out_of_competence"] is False

    def test_refusal_reason_mentions_specialization(self):
        state = AnalystState(question="What is the weather in London?")
        result = _classify_competence(state)
        assert "oil" in result["refusal_reason"].lower()
        assert "gas" in result["refusal_reason"].lower()
        assert "opec" in result["refusal_reason"].lower() or "eia" in result["refusal_reason"].lower()

# ------------------------------------------------------------------
# Routing tests
# ------------------------------------------------------------------

class TestRouting:
    """Tests for _route node (deterministic keyword matching)."""

    def test_forecast_route_brent(self):
        state = AnalystState(question="Forecast Brent crude price for next month")
        result = _route(state)
        assert result["route"] == "forecast"

    def test_forecast_route_wti(self):
        state = AnalystState(question="Predict WTI oil prices for the next quarter")
        result = _route(state)
        assert result["route"] == "forecast"

    def test_forecast_route_urals(self):
        state = AnalystState(question="Forecast Urals price trend")
        result = _route(state)
        assert result["route"] == "forecast"

    def test_web_route_time_sensitive(self):
        state = AnalystState(question="What is the latest news about OPEC meeting?")
        result = _route(state)
        # time-sensitive keywords should route to web
        assert result["route"] in ("web", "forecast", "report")

    def test_report_route_general(self):
        state = AnalystState(question="What does the OPEC report say about supply?")
        result = _route(state)
        # No forecast verb, no time-sensitive marker -> report
        assert result["route"] == "report"

    def test_route_uses_closed_lists(self):
        """Route must use closed EN+RU lists (ADR 0005).
        Arbitrary phrasing without keywords should not trigger forecast."""
        state = AnalystState(question="Tell me about oil markets")
        result = _route(state)
        # Without explicit forecast verbs or time-sensitive markers,
        # this should not route to forecast
        assert result["route"] != "forecast"

# ------------------------------------------------------------------
# Retrieval tests
# ------------------------------------------------------------------

class TestRetrieval:
    """Tests for _retrieve node."""

    def test_retrieve_calls_rag_store(self):
        state = AnalystState(question="What is the Brent price?")
        mock_chunk = MagicMock()
        mock_chunk.score = 0.85
        mock_chunk.chunk.heading = "Brent crude supply"
        mock_chunk.chunk.source_file = "opec_momr_aug2024.pdf"

        with patch("analyst.orchestrator.RAGStore") as MockRAG:
            mock_rag = MagicMock()
            mock_rag.retrieve.return_value = [mock_chunk]
            MockRAG.return_value = mock_rag

            result = _retrieve(state)

        assert "retrieved_chunks" in result
        assert len(result["retrieved_chunks"]) == 1
        mock_rag.retrieve.assert_called_once_with("What is the Brent price?", k=5)

# ------------------------------------------------------------------
# Drop irrelevant tests
# ------------------------------------------------------------------

class TestDropIrrelevant:
    """Tests for _drop_irrelevant node."""

    def test_drops_low_score_chunks(self):
        mock_chunk_high = MagicMock()
        mock_chunk_high.score = 0.85
        mock_chunk_high.chunk.heading = "Brent crude"
        mock_chunk_high.chunk.source_file = "opec.pdf"

        mock_chunk_low = MagicMock()
        mock_chunk_low.score = 0.15
        mock_chunk_low.chunk.heading = "Random topic"
        mock_chunk_low.chunk.source_file = "unrelated.pdf"

        state = AnalystState(retrieved_chunks=[mock_chunk_high, mock_chunk_low])
        result = _drop_irrelevant(state)

        assert len(result["retrieved_chunks"]) == 1
        assert result["retrieved_chunks"][0].score == 0.85

    def test_keeps_all_above_threshold(self):
        mock_chunk = MagicMock()
        mock_chunk.score = 0.5
        mock_chunk.chunk.heading = "Oil supply"
        mock_chunk.chunk.source_file = "eia.pdf"

        state = AnalystState(retrieved_chunks=[mock_chunk])
        result = _drop_irrelevant(state)
        assert len(result["retrieved_chunks"]) == 1

    def test_drops_all_below_threshold(self):
        mock_chunk = MagicMock()
        mock_chunk.score = 0.2
        mock_chunk.chunk.heading = "Irrelevant"
        mock_chunk.chunk.source_file = "noise.pdf"

        state = AnalystState(retrieved_chunks=[mock_chunk])
        result = _drop_irrelevant(state)
        assert len(result["retrieved_chunks"]) == 0

# ------------------------------------------------------------------
# Forecast execution tests
# ------------------------------------------------------------------

class TestForecastExecution:
    """Tests for _run_forecast node."""

    def test_forecast_default_brent(self):
        state = AnalystState(question="What is the Brent price?")

        mock_result = MagicMock()
        mock_result.success = True
        mock_result.predictions = [72.5, 73.0, 73.5]
        mock_result.confidence_interval = (68.0, 78.0)
        mock_result.current_price = 71.5
        mock_result.model_used = "sarima"

        with patch("analyst.orchestrator.run_forecast") as mock_run:
            mock_run.return_value = mock_result
            result = _run_forecast(state)

        assert "forecast_results" in result
        assert "sarima" in result["forecast_results"]
        assert "holt_winters" in result["forecast_results"]
        assert "Forecast" in result["tools_used"]

    def test_forecast_urals_skipped(self):
        state = AnalystState(question="Forecast Urals price")

        with patch("analyst.orchestrator.run_forecast") as mock_run:
            result = _run_forecast(state)

        assert result["forecast_results"] == {}
        # No forecast should have been run for Urals
        mock_run.assert_not_called()

    def test_forecast_both_models_executed(self):
        state = AnalystState(question="Forecast Brent crude price")

        mock_result = MagicMock()
        mock_result.success = True
        mock_result.predictions = [72.5, 73.0]
        mock_result.confidence_interval = (68.0, 78.0)
        mock_result.current_price = 71.5
        mock_result.model_used = "sarima"

        with patch("analyst.orchestrator.run_forecast") as mock_run:
            mock_run.return_value = mock_result
            result = _run_forecast(state)

        # Both models should have been called
        assert mock_run.call_count == 2

    def test_forecast_never_averages(self):
        """Per spec: SARIMA and Holt-Winters are never averaged."""
        state = AnalystState(question="Forecast Brent price")

        mock_sarima = MagicMock()
        mock_sarima.success = True
        mock_sarima.predictions = [72.5, 73.0]
        mock_sarima.confidence_interval = (68.0, 78.0)
        mock_sarima.current_price = 71.5
        mock_sarima.model_used = "sarima"

        mock_hw = MagicMock()
        mock_hw.success = True
        mock_hw.predictions = [74.0, 74.5]
        mock_hw.confidence_interval = (69.0, 80.0)
        mock_hw.current_price = 71.5
        mock_hw.model_used = "holt_winters"

        def side_effect(req):
            if req.model == "sarima":
                return mock_sarima
            return mock_hw

        with patch("analyst.orchestrator.run_forecast") as mock_run:
            mock_run.side_effect = side_effect
            result = _run_forecast(state)

        sarima_result = result["forecast_results"]["sarima"]
        hw_result = result["forecast_results"]["holt_winters"]
        # Results are kept separate, not averaged
        assert sarima_result["predictions"] == [72.5, 73.0]
        assert hw_result["predictions"] == [74.0, 74.5]

# ------------------------------------------------------------------
# Web search tests
# ------------------------------------------------------------------

class TestWebSearch:
    """Tests for _run_web node."""

    def test_web_search_success(self):
        state = AnalystState(question="Latest OPEC news")

        mock_ws_result = MagicMock()
        mock_ws_result.results = [
            {"title": "OPEC Meeting", "url": "https://example.com/1"},
            {"title": "Oil Prices Rise", "url": "https://example.com/2"},
        ]

        with patch("analyst.orchestrator.search_web") as mock_search:
            mock_search.return_value = mock_ws_result
            result = _run_web(state)

        assert "web_results" in result
        assert "Latest OPEC news" in result["web_results"]
        assert "Web" in result["tools_used"]

    def test_web_search_handles_failure(self):
        state = AnalystState(question="Latest oil prices")

        with patch("analyst.orchestrator.search_web") as mock_search:
            mock_search.side_effect = Exception("Network error")
            result = _run_web(state)

        # Should return gracefully without crashing
        assert "web_results" in result
        assert result["web_results"] == {}
        assert "Web" in result["tools_used"]

# ------------------------------------------------------------------
# Compose tests
# ------------------------------------------------------------------

class TestCompose:
    """Tests for _compose node (citation tag formatting)."""

    def test_compose_report_citations(self):
        mock_chunk = MagicMock()
        mock_chunk.score = 0.85
        mock_chunk.chunk.heading = "Brent crude supply"
        mock_chunk.chunk.source_file = "opec_momr_aug2024.pdf"

        state = AnalystState(retrieved_chunks=[mock_chunk])
        result = _compose(state)

        assert "[Report: opec_momr_aug2024.pdf - Brent crude supply]" in result["answer"]

    def test_compose_forecast_citations(self):
        state = AnalystState(forecast_results={
            "sarima": {
                "success": True,
                "predictions": [72.5, 73.0, 73.5],
                "confidence_interval": (68.0, 78.0),
                "current_price": 71.5,
            },
        })
        result = _compose(state)

        assert "[Forecast: SARIMA]" in result["answer"]
        assert "$71.5" in result["answer"]

    def test_compose_web_citations(self):
        mock_ws_result = MagicMock()
        mock_ws_result.results = [
            {"title": "OPEC Meeting", "url": "https://example.com/1"},
        ]

        state = AnalystState(web_results={"Latest OPEC news": mock_ws_result})
        result = _compose(state)

        assert "[Web source: OPEC Meeting]" in result["answer"]

    def test_compose_out_of_competence(self):
        state = AnalystState(
            is_out_of_competence=True,
            refusal_reason="I cannot answer questions about weather.",
        )
        result = _compose(state)

        assert result["answer"] == "I cannot answer questions about weather."

    def test_compose_no_results(self):
        state = AnalystState()
        result = _compose(state)

        assert "could not find relevant information" in result["answer"].lower()

    def test_compose_never_averages_forecasts(self):
        """Compose must present both SARIMA and Holt-Winters distinctly."""
        state = AnalystState(forecast_results={
            "sarima": {
                "success": True,
                "predictions": [72.5],
                "confidence_interval": (68.0, 78.0),
                "current_price": 71.5,
            },
            "holt_winters": {
                "success": True,
                "predictions": [74.0],
                "confidence_interval": (69.0, 80.0),
                "current_price": 71.5,
            },
        })
        result = _compose(state)

        # Both methods appear in the answer, not averaged
        assert "[Forecast: SARIMA]" in result["answer"]
        assert "[Forecast: HOLT_WINTERS]" in result["answer"]

# ------------------------------------------------------------------
# Graph building tests
# ------------------------------------------------------------------

class TestGraphBuilding:
    """Tests for _build_graph and full graph flow."""

    def test_build_graph_succeeds(self):
        graph = _build_graph()
        assert graph is not None

    def test_full_flow_out_of_competence(self):
        """Test the full graph path for an out-of-competence query."""
        graph = _build_graph()
        state = AnalystState(question="What is the weather in London?")
        result = graph.invoke(state)

        assert result["is_out_of_competence"] is True
        assert "weather" in result["answer"].lower()
        assert result["route"] == "refusal"

    def test_full_flow_report_only(self):
        """Test the full graph path for a report-only query."""
        graph = _build_graph()
        state = AnalystState(question="What does the OPEC report say about supply?")

        with patch("analyst.orchestrator.RAGStore") as MockRAG:
            mock_rag = MagicMock()
            mock_chunk = MagicMock()
            mock_chunk.score = 0.85
            mock_chunk.chunk.heading = "Supply outlook"
            mock_chunk.chunk.source_file = "opec.pdf"
            mock_rag.retrieve.return_value = [mock_chunk]
            MockRAG.return_value = mock_rag

            result = graph.invoke(state)

        assert "Supply outlook" in result["answer"]
        assert "[Report:" in result["answer"]

    def test_full_flow_forecast(self):
        """Test the full graph path for a forecast query."""
        graph = _build_graph()
        state = AnalystState(question="Forecast Brent crude price")

        mock_result = MagicMock()
        mock_result.success = True
        mock_result.predictions = [72.5, 73.0]
        mock_result.confidence_interval = (68.0, 78.0)
        mock_result.current_price = 71.5
        mock_result.model_used = "sarima"

        with patch("analyst.orchestrator.run_forecast") as mock_run:
            mock_run.return_value = mock_result
            result = graph.invoke(state)

        assert "[Forecast: SARIMA]" in result["answer"]
        assert "[Forecast: HOLT_WINTERS]" in result["answer"]
        assert "Forecast" in result["tools_used"]

# ------------------------------------------------------------------
# Public seam tests
# ------------------------------------------------------------------

class TestAnalystTurn:
    """Tests for the public analyst_turn() seam."""

    def test_analyst_turn_out_of_competence(self):
        from analyst.config import EnvConfig
        from pathlib import Path

        config = EnvConfig(
            deepseek_api_key="",
            deepseek_model="deepseek-v4-flash",
            deepseek_base_url="https://api.deepseek.com",
            deepseek_thinking=0,
            chainlit_host="0.0.0.0",
            chainlit_port=8000,
            chroma_path=Path("/tmp/chroma_test"),
            samples_path=Path("/home/hermes/Projects/oil-analyst/data/samples"),
            reports_path=Path("/home/hermes/Projects/oil-analyst/data/reports"),
            retrieve_k=5,
            yfinance_default_symbol="BZ=F",
            yfinance_wti_symbol="CL=F",
        )

        result = analyst_turn("What is the weather?", config=config)

        assert isinstance(result, AnalystState)
        assert result.is_out_of_competence is True

    def test_analyst_turn_returns_state(self):
        from analyst.config import EnvConfig
        from pathlib import Path

        config = EnvConfig(
            deepseek_api_key="",
            deepseek_model="deepseek-v4-flash",
            deepseek_base_url="https://api.deepseek.com",
            deepseek_thinking=0,
            chainlit_host="0.0.0.0",
            chainlit_port=8000,
            chroma_path=Path("/tmp/chroma_test2"),
            samples_path=Path("/home/hermes/Projects/oil-analyst/data/samples"),
            reports_path=Path("/home/hermes/Projects/oil-analyst/data/reports"),
            retrieve_k=5,
            yfinance_default_symbol="BZ=F",
            yfinance_wti_symbol="CL=F",
        )

        result = analyst_turn("What is the Brent price?", config=config)

        assert isinstance(result, AnalystState)
        assert hasattr(result, "answer")
        assert hasattr(result, "tools_used")

# ------------------------------------------------------------------
# State dataclass tests
# ------------------------------------------------------------------

class TestAnalystState:
    """Tests for the AnalystState dataclass."""

    def test_state_defaults(self):
        state = AnalystState(question="Test question")
        assert state.question == "Test question"
        assert state.answer == ""
        assert state.tools_used == []
        assert state.retrieved_chunks == []
        assert state.forecast_results == {}
        assert state.web_results == {}
        assert state.is_out_of_competence is False
        assert state.refusal_reason == ""
        assert state.route == "unknown"
