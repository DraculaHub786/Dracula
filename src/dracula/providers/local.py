"""Local model capability contract (`dracula-local`, Phase C3.8).

Allows an OpenAI-compatible local runtime (llama.cpp server, Ollama, LM Studio, or custom
host) to declare exact capabilities and owned tasks (`tasks=[]` by default so nothing routes
to it until explicitly enabled and benchmarked).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..config import ProviderSpec
from .openai_compat import OpenAICompatProvider


@dataclass(frozen=True)
class LocalModelCapabilities:
    tool_calling: bool = False
    json_mode: bool = False
    ctx: int = 8192
    modalities: tuple[str, ...] = ("text",)
    tasks: tuple[str, ...] = field(default_factory=tuple)  # e.g. ("intent", "stt", "wake_verify", "summarise", "chat")

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_calling": self.tool_calling,
            "json_mode": self.json_mode,
            "ctx": self.ctx,
            "modalities": list(self.modalities),
            "tasks": list(self.tasks),
        }


def default_local_spec(base_url: str = "http://127.0.0.1:8080/v1") -> ProviderSpec:
    return ProviderSpec(
        id="dracula-local",
        label="Dracula Local Model",
        kind="openai",
        base_url=base_url,
        local=True,
        needs_key=False,
        key_help="Local OpenAI-compatible endpoint (llama.cpp / Ollama / LM Studio)",
    )


class LocalModelProvider(OpenAICompatProvider):
    """Capability-declaring OpenAI-compatible provider for local runtimes."""

    def __init__(
        self,
        spec: ProviderSpec | None = None,
        api_key: str | None = None,
        *,
        capabilities: LocalModelCapabilities | None = None,
        http_client: Any = None,
    ) -> None:
        super().__init__(spec or default_local_spec(), api_key, http_client=http_client)
        self.capabilities = capabilities or LocalModelCapabilities()

    def owns_task(self, task: str) -> bool:
        """Return True only if this local model explicitly declares ownership of `task`."""
        return task in self.capabilities.tasks
