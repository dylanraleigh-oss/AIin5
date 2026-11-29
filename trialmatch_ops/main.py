"""Interactive CLI entrypoint wiring TrialMatch Ops ADK App with persistent storage.

Demonstrates:
- Persistent `DatabaseSessionService` (SQLite locally, Cloud SQL in GCP)
- `VertexAiMemoryBankService` (in Agent Engine) / local fallback
- OpenTelemetry distributed tracing & structured JSON logging
- Interactive Human-in-the-Loop (HITL) coordinator confirmation handling
"""

from __future__ import annotations

import asyncio
import sys
import uuid

from dotenv import load_dotenv

from trialmatch_ops.agent import app
from trialmatch_ops.config import load_config
from trialmatch_ops.memory.session_factory import (
    build_memory_service,
    build_session_service,
)
from trialmatch_ops.observability.logging_config import get_structured_logger

logger = get_structured_logger("trialmatch_ops.main")


async def run_interactive_cli() -> None:
    """Runs an interactive multi-turn screening session in the terminal."""
    from google.adk.runners import Runner
    from google.genai import types as genai_types

    load_dotenv()
    config = load_config()
    session_service = build_session_service(config)
    memory_service = build_memory_service(config)

    runner = Runner(
        app=app,
        session_service=session_service,
        memory_service=memory_service,
    )

    user_id = "synthetic_coordinator"
    session = await session_service.create_session(
        app_name=app.name,
        user_id=user_id,
        session_id=f"sess-{uuid.uuid4().hex[:8]}",
    )

    sys.stdout.write(
        "TrialMatch Ops (Synthetic Clinical Trial Screening Copilot)\n"
        f"Session ID: {session.id} | Type 'exit' to quit.\n"
        "Reminder: Use strictly synthetic/fictional patient notes only.\n\n"
    )
    sys.stdout.flush()

    try:
        while True:
            sys.stdout.write("Coordinator> ")
            sys.stdout.flush()
            user_text = sys.stdin.readline()
            if not user_text:
                break
            user_text = user_text.strip()
            if user_text.lower() in {"exit", "quit"}:
                break
            if not user_text:
                continue

            content = genai_types.Content(
                role="user",
                parts=[genai_types.Part(text=user_text)],
            )
            async for event in runner.run_async(
                user_id=user_id,
                session_id=session.id,
                new_message=content,
            ):
                # Surface explicit HITL confirmation requests clearly.
                actions = getattr(event, "actions", None)
                confirmations = getattr(actions, "requested_tool_confirmations", None) or {}
                for call_id, req in confirmations.items():
                    sys.stdout.write(
                        f"\n[HITL CONFIRMATION REQUIRED | call_id={call_id}]\n"
                        f"{getattr(req, 'hint', 'Confirm sensitive action?')}\n"
                        "Approve in `adk web` or submit ToolConfirmation payload.\n\n"
                    )

                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if part.text:
                            sys.stdout.write(f"\n[{event.author}]\n{part.text}\n")
                sys.stdout.flush()
    finally:
        await runner.close()
        logger.info("cli_session_closed", session_id=session.id)


def cli_entrypoint() -> None:
    """Console script entrypoint defined in pyproject.toml."""
    asyncio.run(run_interactive_cli())


if __name__ == "__main__":
    cli_entrypoint()
