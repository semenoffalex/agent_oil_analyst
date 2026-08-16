"""LangGraph turn orchestrator: competence -> route -> retrieve -> drop -> forecast/web -> compose.

The Analyst seam -- question -> reply (text + citation tags + which tools ran).
Chainlit is an adapter over this seam; tests call the seam directly."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langgraph.graph import StateGraph, END

from analyst.config import EnvConfig, load_env, RouteLists
from analyst.routes import RouteMatcher
from analyst.rag import RAGStore, RetrievalResult
from analyst.forecast import ForecastRequest, run_forecast
from analyst.web import WebSearchRequest, search_web

logger = logging.getLogger(__name__)

@dataclass
class AnalystState:
    """State carried through the LangGraph turn orchestrator."""
    question: str = ""
    answer: str = ""
    tools_used: list[str] = field(default_factory=list)
    retrieved_chunks: list[RetrievalResult] = field(default_factory=list)
    forecast_results: dict[str, Any] = field(default_factory=dict)
    web_results: dict[str, Any] = field(default_factory=dict)
    is_out_of_competence: bool = False
    refusal_reason: str = ""
    route: str = "unknown"

# Pinned out-of-competence keywords -- stable across runs (spec requirement)
OUT_OF_COMPETENCE_KEYWORDS: list[str] = [
    "weather", "python", "world cup", "uranium", "stock market",
    "sports", "entertainment", "celebrity", "gossip",
]

def _classify_competence(state: AnalystState) -> dict[str, Any]:
    """Classify whether the question is in or out of competence.

    Returns early for out-of-competence queries. The classify node must not
    decide forecast/time-sensitive routing -- that is handled by RouteMatcher.
    """
    q = state.question.lower()
    for kw in OUT_OF_COMPETENCE_KEYWORDS:
        if kw in q:
            return {
                "is_out_of_competence": True,
                "refusal_reason": (
                    f"I cannot answer questions about {kw}. I specialize in oil and gas market analysis from OPEC/EIA reports."
                ),
                "route": "refusal",
            }
    return {"is_out_of_competence": False, "route": "unknown"}

def _route(state: AnalystState) -> dict[str, Any]:
    """Route based on closed EN+RU route lists (ADR 0005).

    Forecast verbs -> forecast; time-sensitive -> web. A miss is a miss.
    The classify node must not override these lists (ADR 0014).
    """
    matcher = RouteMatcher.load(Path("config/route_lists.yaml"))
    if matcher.is_forecast_request(state.question):
        return {"route": "forecast"}
    if matcher.is_time_sensitive(state.question):
        return {"route": "web"}
    return {"route": "report"}

def _retrieve(state: AnalystState) -> dict[str, Any]:
    """Retrieve top-k chunks from the vector store."""
    rag = RAGStore()
    results = rag.retrieve(state.question, k=5)
    return {"retrieved_chunks": results}

def _drop_irrelevant(state: AnalystState) -> dict[str, Any]:
    """Drop chunks with low similarity scores (below threshold)."""
    threshold = 0.3
    kept = [r for r in state.retrieved_chunks if r.score >= threshold]
    dropped = len(state.retrieved_chunks) - len(kept)
    if dropped > 0:
        logger.info("Dropped %d irrelevant chunks (threshold=%.2f).", dropped, threshold)
    return {"retrieved_chunks": kept}

def _run_forecast(state: AnalystState) -> dict[str, Any]:
    """Run both SARIMA and Holt-Winters forecasts for the requested symbol.

    Per spec: never average the two methods -- present them distinctly.
    Urals yields no forecast series (no direct yfinance ticker).
    """
    from analyst.forecast import SYMBOL_MAP, DEFAULT_SYMBOL

    q_lower = state.question.lower()
    symbol_key = None
    for name, ticker in SYMBOL_MAP.items():
        if name in q_lower:
            symbol_key = name
            break

    if symbol_key is None:
        for name in SYMBOL_MAP:
            if name in q_lower:
                symbol_key = name
                break

    if symbol_key is None:
        symbol_key = "brent"

    ticker = SYMBOL_MAP[symbol_key]

    # Urals explicitly yields no forecast series
    if "ural" in q_lower:
        logger.info("Urals has no direct yfinance ticker -- skipping forecast.")
        return {
            "forecast_results": {},
            "tools_used": state.tools_used + ["Forecast"],
        }

    results: dict[str, Any] = {}
    for model_name in ["sarima", "holt_winters"]:
        try:
            req = ForecastRequest(symbol=ticker, horizon_days=30, model=model_name)
            result = run_forecast(req)
            results[model_name] = {
                "success": result.success,
                "predictions": result.predictions,
                "confidence_interval": result.confidence_interval,
                "current_price": result.current_price,
                "model_used": result.model_used,
            }
        except Exception as e:
            logger.warning("Forecast %s failed for %s: %s", model_name, ticker, e)
            results[model_name] = {"success": False, "error": str(e)}

    return {
        "forecast_results": results,
        "tools_used": state.tools_used + ["Forecast"],
    }

def _run_web(state: AnalystState) -> dict[str, Any]:
    """Run a DuckDuckGo web search with denylist filtering.

    Results are filtered through the yellow-press denylist (ADR 0008).
    Network failures return gracefully without stack traces.
    """
    try:
        req = WebSearchRequest(query=state.question, max_results=5)
        result = search_web(req)
        return {
            "web_results": {state.question: result},
            "tools_used": state.tools_used + ["Web"],
        }
    except Exception as e:
        logger.warning("Web search failed for %s: %s", state.question, e)
        return {
            "web_results": {},
            "tools_used": state.tools_used + ["Web"],
        }

def _compose(state: AnalystState) -> dict[str, Any]:
    """Compose the final answer with citation tags.

    Every claim is tagged: [Report], [Web source], or [Forecast].
    The LLM generates analysis; this node formats provenance tags.
    """
    parts = []

    # Report citations
    if state.retrieved_chunks:
        report_citations = []
        for i, chunk in enumerate(state.retrieved_chunks[:3]):
            heading = chunk.chunk.heading
            source = chunk.chunk.source_file
            tag = "[Report: " + source + " - " + heading + "]"
            report_citations.append(tag)
        if report_citations:
            parts.append("Sources: " + ", ".join(report_citations))

    # Forecast results (both methods, never averaged)
    if state.forecast_results:
        for model_name, result in state.forecast_results.items():
            if result.get("success"):
                preds = result["predictions"]
                ci = result["confidence_interval"]
                current = result["current_price"]
                pred_preview = [round(p, 2) for p in preds[:5]]
                line = "[Forecast: " + model_name.upper() + "] "
                line += "Current: $" + str(round(current, 2)) + ". "
                line += "Predictions (30-day): " + str(pred_preview) + ". "
                line += "CI: ($" + str(round(ci[0], 2)) + ", $" + str(round(ci[1], 2)) + ")"
                parts.append(line)
            else:
                err = result.get("error", "?")
                parts.append("[Forecast: " + model_name.upper() + "] Failed -- " + str(err))

    # Web results
    if state.web_results:
        web_citations = []
        for query, ws_result in state.web_results.items():
            for r in ws_result.results[:3]:
                title = r.get("title", "Untitled")
                url = r.get("url", "")
                citation = "[Web source: " + title + "](" + url + ")"
                web_citations.append(citation)
        if web_citations:
            parts.append("Web sources: " + " | ".join(web_citations))

    # Build final answer
    if state.is_out_of_competence:
        state.answer = state.refusal_reason
    elif not parts:
        state.answer = (
            "I could not find relevant information for your question. "
            "Please try rephrasing or ask about oil and gas market topics."
        )
    else:
        state.answer = "\n\n".join(parts)

    return {"answer": state.answer}

def _route_after_competence(state: AnalystState) -> str:
    """Decide next node after competence classification."""
    if state.is_out_of_competence:
        return "compose"
    return "route"


# Build the LangGraph graph
def _build_graph() -> Any:
    """Build and compile the Analyst turn LangGraph."""
    graph = StateGraph(AnalystState)
    graph.add_node("classify", _classify_competence)
    graph.add_node("route", _route)
    graph.add_node("retrieve", _retrieve)
    graph.add_node("drop", _drop_irrelevant)
    graph.add_node("forecast", _run_forecast)
    graph.add_node("web", _run_web)
    graph.add_node("compose", _compose)
    graph.set_entry_point("classify")
    graph.add_conditional_edges(
        "classify",
        _route_after_competence,
        {"compose": "compose", "route": "route"},
    )
    graph.add_edge("route", "retrieve")
    graph.add_edge("retrieve", "drop")
    graph.add_conditional_edges(
        "drop",
        lambda s: "forecast" if s.route == "forecast" else ("web" if s.route == "web" else "compose"),
        {"forecast": "forecast", "web": "web", "compose": "compose"},
    )
    graph.add_edge("forecast", "compose")
    graph.add_edge("web", "compose")
    graph.add_edge("compose", END)
    return graph.compile()

def analyst_turn(question: str, config: EnvConfig | None = None) -> AnalystState:
    """Public seam: one question -> AnalystState with answer.

    Loads config from .env if not provided.  Returns the full state
    after the LangGraph has completed all nodes.
    """
    if config is None:
        try:
            config = load_env()
        except Exception:
            from pathlib import Path
            config = EnvConfig(
                deepseek_api_key="",
                deepseek_model="deepseek-v4-flash",
                deepseek_base_url="https://api.deepseek.com",
                deepseek_thinking=0,
                chainlit_host="0.0.0.0",
                chainlit_port=8000,
                chroma_path=Path("/tmp/chroma_db"),
                samples_path=Path("/home/hermes/Projects/oil-analyst/data/samples"),
                reports_path=Path("/home/hermes/Projects/oil-analyst/data/reports"),
                retrieve_k=5,
                yfinance_default_symbol="BZ=F",
                yfinance_wti_symbol="CL=F",
            )
    initial_state = AnalystState(question=question)
    graph = _build_graph()
    result = graph.invoke(initial_state)
    return AnalystState(**result)
