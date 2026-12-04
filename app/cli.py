"""Run the agents from the terminal (no approval step) and print every tool call.

    python -m app.cli              # triage the sample inbox with the configured model
    python -m app.cli --mermaid    # print the LangGraph workflow as a Mermaid diagram (generated from the real graph)
"""

import asyncio
import sys

from .graph.workflow import TriageGraph
from .config import get_settings
from .data import SAMPLE_EMAILS
from .llm.factory import build_chat_model


async def main() -> None:
    settings = get_settings()
    orch = TriageGraph(build_chat_model(settings), settings)
    print(f"provider={settings.llm_provider}")
    for email in SAMPLE_EMAILS:
        r = await orch.triage(email)
        print(f"\n=== {email.id}: {email.subject}  ({email.sender})")
        for s in r.trace:
            print(f"  [{s.agent}#{s.step}] {s.tool}({s.arguments}) -> {'ok' if s.ok else 'ERROR'}")
        print(f"  => {r.classification} ({r.confidence:.0%}) | proposed action: {r.proposed_action.model_dump()}")
        print(f"     research={r.research_invoked} override={r.override_applied} human_review={r.needs_human_review}")


def mermaid() -> None:
    from langgraph.checkpoint.memory import InMemorySaver

    async def send(*_):  # never called: we only draw the graph
        return None

    settings = get_settings().model_copy(update={"llm_provider": "mock"})
    print(TriageGraph(build_chat_model(settings), settings, InMemorySaver(), send).mermaid())


if __name__ == "__main__":
    mermaid() if "--mermaid" in sys.argv else asyncio.run(main())
