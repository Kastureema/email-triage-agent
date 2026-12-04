"""Does my configured model actually support tool calling?   python -m app.check_model

Sends one trivial request with one trivial tool and checks the model asks to call it with valid
arguments. Run this BEFORE the full triage when trying a new Ollama/DeepSeek model: small local
models vary a lot in tool-calling ability, and this isolates that from everything else.
"""

from __future__ import annotations

import asyncio
import time

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.tools import tool

from .config import get_settings
from .llm.factory import build_chat_model


@tool
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


async def check(model: BaseChatModel) -> tuple[bool, str]:
    bound = model.bind_tools([add])
    resp = await bound.ainvoke("What is 17 + 25? Use the add tool.")
    if not resp.tool_calls:
        return False, f"model answered in plain text instead of calling a tool: {str(resp.content)[:120]!r}"
    call = resp.tool_calls[0]
    if call["name"] != "add" or set(call["args"]) != {"a", "b"}:
        return False, f"unexpected tool call: {call}"
    return True, f"tool call ok: add({call['args']})"


async def main() -> None:
    s = get_settings()
    print(f"provider={s.llm_provider} model={s.llm_model or '(provider default)'}")
    t0 = time.perf_counter()
    try:
        ok, detail = await check(build_chat_model(s))
    except Exception as e:
        ok, detail = False, f"{type(e).__name__}: {e}"
    print(("PASS" if ok else "FAIL") + f" ({time.perf_counter() - t0:.1f}s) {detail}")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
