from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class LLMClient(ABC):
    @abstractmethod
    async def choose_tool(
        self,
        system_prompt: str,
        user_task: str,
        memory_context: dict,
        observation: dict,
        tools: list[dict],
        forced_reminders: list[str] | None = None,
    ) -> dict[str, Any]:
        """Return {reasoning_summary, tool_name, tool_args}.

        forced_reminders: high-priority warnings (e.g. anti-loop blocks)
        that must be visible to the LLM at the top of every prompt,
        because plain memory entries can be ignored by some providers.
        """
