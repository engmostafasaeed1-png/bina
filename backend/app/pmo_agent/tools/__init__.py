"""The PMO agent's tool catalogue: ``TOOLS`` (read tools), ``ACTIONS`` (the status-summary hook,
empty until a later task fills it), ``tool_specs`` and ``run_tool``.

``run_tool`` never raises for a bad call: an unknown tool, invalid input, a refused call or a
failure comes back as a ``ToolOutput`` with ``is_error`` set and a compact JSON ``{"error",
"message"}``, so the agent loop sends it to the model and carries on.
"""

import logging
from typing import Any

from app.agent_core.results import ToolError
from app.agent_core.schema import validate
from app.ai.types import ToolSpec
from app.pmo_agent.tools.base import PmoTool, PmoToolContext, ToolOutput, error, text_of
from app.pmo_agent.tools.delay import DELAY_TOOLS
from app.pmo_agent.tools.documents import DOCUMENT_TOOLS
from app.pmo_agent.tools.inbox import INBOX_TOOLS
from app.pmo_agent.tools.lists import LIST_TOOLS
from app.pmo_agent.tools.portfolio import PORTFOLIO_TOOLS
from app.pmo_agent.tools.snapshot import SNAPSHOT_TOOLS

logger = logging.getLogger(__name__)

TOOLS: dict[str, PmoTool] = {
    **LIST_TOOLS,
    **SNAPSHOT_TOOLS,
    **DELAY_TOOLS,
    **INBOX_TOOLS,
    **PORTFOLIO_TOOLS,
    **DOCUMENT_TOOLS,
}
ACTIONS: dict[str, PmoTool] = {}


def tool_specs() -> list[ToolSpec]:
    return [t.spec for t in {**TOOLS, **ACTIONS}.values()]


async def run_tool(ctx: PmoToolContext, name: str, args: Any) -> ToolOutput:
    """Run one tool call. Never raises for a bad call: the error is the result."""
    found = {**TOOLS, **ACTIONS}.get(name)
    if found is None:
        return error(
            "unknown_tool",
            f"There is no tool named {text_of(str(name))[:64]!r}; use the listed tools.",
        )
    problem = validate(found.spec.input_schema, args)
    if problem is not None:
        return error("invalid_input", problem)
    try:
        return await found.run(ctx, args)
    except ToolError as exc:
        return error(exc.code, exc.message)
    except Exception as exc:  # a fault must not end the turn; the message may quote data
        logger.warning("pmo agent tool %s failed: %s", name, type(exc).__name__)
        return error("tool_failed", "The tool failed. Try again, or answer another way.")
