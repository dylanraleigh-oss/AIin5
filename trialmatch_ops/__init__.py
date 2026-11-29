"""TrialMatch Ops: Synthetic Clinical Trial Eligibility & Site Screening Copilot."""

from __future__ import annotations

__version__ = "1.0.0"

try:
    from .agent import app, root_agent

    __all__ = ["__version__", "app", "root_agent"]
except ImportError:
    # Allows importing pure security/memory/eval utilities in minimal environments
    # before installing `google-adk`.
    __all__ = ["__version__"]
