"""Chainlit entry point for Oil & Gas Analyst.

Wires the Chainlit UI to the analyst_turn() LangGraph seam.
"""

import logging
from pathlib import Path

import chainlit as cl
from chainlit import Message

from analyst.orchestrator import analyst_turn

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@cl.on_chat_start
async def start() -> None:
    """Initialize session."""
    logger.info("Chainlit session started")


@cl.on_message
async def handle_message(raw_message: cl.Message) -> None:
    """Process user question through the analyst turn seam."""
    question = raw_message.content.strip()
    if not question:
        await cl.Message(content="Please enter a question.").send()
        return

    # Show typing indicator while processing
    step = cl.Step(name="Analyst Turn", type="run")
    step.start()

    try:
        state = analyst_turn(question)
        answer = state.answer
        tools = state.tools_used
        route = state.route

        # Build formatted response
        parts: list[str] = []
        parts.append(answer)

        if tools:
            parts.append(f"\n**Tools used:** {', '.join(tools)}")
        if route and route != "unknown":
            parts.append(f"\n**Route:** {route}")

        full_response = "\n".join(parts)

        # Stream the response
        msg = Message(content=full_response, author="Analyst")
        await msg.send()

    except Exception as exc:
        logger.exception("Analyst turn failed for: %s", question)
        await cl.Message(
            content=f"Error processing your question: {exc}"
        ).send()
    finally:
        step.end()


@cl.on_chat_end
def end() -> None:
    """Cleanup on session end."""
    logger.info("Chainlit session ended")
