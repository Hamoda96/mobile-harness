"""Adapters for the agent CLIs: Claude Code, Codex and Antigravity."""

from __future__ import annotations

from .agy import AgyProvider
from .base import AgentCall, AgentResult, Provider
from .claude import ClaudeProvider
from .codex import CodexProvider
from .errors import ErrorKind

__all__ = [
    "AgentCall",
    "AgentResult",
    "ErrorKind",
    "Provider",
    "REGISTRY",
    "get",
]

REGISTRY: dict[str, Provider] = {
    "claude": ClaudeProvider(),
    "codex": CodexProvider(),
    "agy": AgyProvider(),
}


def get(name: str) -> Provider:
    try:
        return REGISTRY[name]
    except KeyError:
        raise ValueError(f"Unknown provider: {name}. Use one of: {', '.join(REGISTRY)}") from None
