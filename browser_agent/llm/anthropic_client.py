"""Anthropic provider.

Minimal tool-use implementation. We recommend LLM_PROVIDER=openai or
LLM_PROVIDER=zai for the test assignment.
"""

from __future__ import annotations

import json
from typing import Any

from browser_agent.llm.client import LLMClient


def _convert_tools_to_anthropic(tools: list[dict]) -> list[dict]:
    converted: list[dict] = []
    for tool in tools:
        fn = tool.get("function", {})
        converted.append(
            {
                "name": fn.get("name", ""),
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
            }
        )
    return converted


def _reminder_text(forced_reminders: list[str] | None) -> str:
    if not forced_reminders:
        return ""
    bullets = "\n".join(f"- {line}" for line in forced_reminders)
    return (
        "⚠️ ANTI-LOOP REMINDERS — read BEFORE choosing a tool call.\n"
        f"{bullets}\n\n"
    )


class AnthropicClient(LLMClient):
    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model
        try:
            from anthropic import AsyncAnthropic  # type: ignore
            self._client = AsyncAnthropic(api_key=api_key)
            self._available = True
        except Exception:
            self._client = None
            self._available = False

    async def choose_tool(
        self,
        system_prompt: str,
        user_task: str,
        memory_context: dict,
        observation: dict,
        tools: list[dict],
        forced_reminders: list[str] | None = None,
    ) -> dict[str, Any]:
        if not self._available or self._client is None:
            return {
                "reasoning_summary": (
                    "Anthropic SDK not available. Switch LLM_PROVIDER=openai or LLM_PROVIDER=zai."
                ),
                "tool_name": "finish",
                "tool_args": {
                    "answer": (
                        "Anthropic provider is not available in this environment. "
                        "Set LLM_PROVIDER=openai or LLM_PROVIDER=zai and provide the matching API key."
                    )
                },
            }

        user_payload = {
            "task": user_task,
            "memory": memory_context,
            "observation": observation,
            "instruction": "Choose the single best next tool call.",
        }
        prepended = _reminder_text(forced_reminders) + json.dumps(user_payload, ensure_ascii=False)

        try:
            response = await self._client.messages.create(
                model=self.model,
                max_tokens=1024,
                temperature=0.2,
                system=system_prompt,
                tools=_convert_tools_to_anthropic(tools),
                messages=[{"role": "user", "content": prepended}],
            )
        except Exception as exc:
            return {
                "reasoning_summary": "Anthropic API error.",
                "tool_name": "finish",
                "tool_args": {"answer": f"Anthropic API error: {exc}"},
            }

        tool_use_block = None
        text_summary_parts: list[str] = []
        for block in getattr(response, "content", []) or []:
            btype = getattr(block, "type", None)
            if btype == "tool_use" and tool_use_block is None:
                tool_use_block = block
            elif btype == "text":
                text = getattr(block, "text", "") or ""
                if text:
                    text_summary_parts.append(text)

        if tool_use_block is None:
            return {
                "reasoning_summary": "Anthropic returned no tool call.",
                "tool_name": "finish",
                "tool_args": {
                    "answer": " ".join(text_summary_parts)[:1000]
                    or "Anthropic returned no tool call."
                },
            }

        tool_args = getattr(tool_use_block, "input", {}) or {}
        if not isinstance(tool_args, dict):
            tool_args = {}
        summary = " ".join(text_summary_parts).strip() or "Selecting next browser action."
        return {
            "reasoning_summary": summary[:220],
            "tool_name": getattr(tool_use_block, "name", "finish"),
            "tool_args": tool_args,
        }
