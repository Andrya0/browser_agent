"""OpenAI provider with native tool-calling.

forced_reminders are delivered as a SEPARATE user message right before
the main task payload — the most reliable channel for high-priority
guidance.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from openai import APIError, APITimeoutError, AsyncOpenAI, RateLimitError

from browser_agent.llm.client import LLMClient


_TRANSIENT_TOKENS = (
    "remoteprotocolerror",
    "remote disconnected",
    "connection",
    "stream",
    "incomplete",
    "eof",
    "broken pipe",
    "reset",
    "timed out",
    "timeout",
)


def _looks_transient(exc: BaseException) -> bool:
    msg = (str(exc) or type(exc).__name__).lower()
    return any(token in msg for token in _TRANSIENT_TOKENS)


def _reminder_message(forced_reminders: list[str] | None) -> dict | None:
    if not forced_reminders:
        return None
    bullets = "\n".join(f"- {line}" for line in forced_reminders)
    content = (
        "⚠️ ANTI-LOOP REMINDERS — read these BEFORE choosing a tool call.\n"
        "These are HARD facts about your previous attempts on this same task.\n"
        "Do NOT repeat the same mistake. Choose a DIFFERENT element_id, a "
        "DIFFERENT tool, or call finish if no other option remains.\n\n"
        f"{bullets}"
    )
    return {"role": "user", "content": content}


class OpenAIClient(LLMClient):
    def __init__(self, api_key: str, model: str) -> None:
        self.client = AsyncOpenAI(api_key=api_key)
        self.model = model

    async def choose_tool(
        self,
        system_prompt: str,
        user_task: str,
        memory_context: dict,
        observation: dict,
        tools: list[dict],
        forced_reminders: list[str] | None = None,
    ) -> dict[str, Any]:
        user_payload = {
            "task": user_task,
            "memory": memory_context,
            "observation": observation,
            "instruction": (
                "Choose the single best next tool call to make progress on the task. "
                "Use element_id values from the latest interactive_elements. "
                "If recent_errors mentions BLOCKED or 'already tried', do NOT repeat "
                "that tool call — pick something different. "
                "Stop before destructive/irreversible actions; the runtime will "
                "ask the human user for confirmation when needed."
            ),
        }

        messages: list[dict] = [{"role": "system", "content": system_prompt}]
        reminder_msg = _reminder_message(forced_reminders)
        if reminder_msg is not None:
            messages.append(reminder_msg)
        messages.append(
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)}
        )

        async def _request():
            return await self.client.chat.completions.create(
                model=self.model,
                temperature=0.2,
                messages=messages,
                tools=tools,
                tool_choice="required",
            )

        last_exc: BaseException | None = None
        for attempt in range(3):
            try:
                response = await _request()
                break
            except RateLimitError as exc:
                last_exc = exc
                await asyncio.sleep(3)
                continue
            except APITimeoutError as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(2)
                    continue
                raise RuntimeError(f"timeout: {exc}") from exc
            except APIError as exc:
                raise RuntimeError(f"api error: {exc}") from exc
            except Exception as exc:
                last_exc = exc
                if _looks_transient(exc) and attempt < 2:
                    await asyncio.sleep(2)
                    continue
                if _looks_transient(exc):
                    raise RuntimeError(f"stream drop: {exc}") from exc
                raise RuntimeError(f"connection: {exc}") from exc
        else:
            raise RuntimeError(f"rate limit or transient failure: {last_exc}")

        msg = response.choices[0].message
        if not msg.tool_calls:
            return {
                "reasoning_summary": "Model returned no tool call.",
                "tool_name": "finish",
                "tool_args": {"answer": (msg.content or "Model returned no tool call.")[:1500]},
            }

        call = msg.tool_calls[0]
        try:
            parsed_args = json.loads(call.function.arguments or "{}")
        except json.JSONDecodeError:
            parsed_args = {}
        if not isinstance(parsed_args, dict):
            parsed_args = {}

        summary = (msg.content or "").strip() or f"Calling {call.function.name}."
        return {
            "reasoning_summary": summary[:220],
            "tool_name": call.function.name,
            "tool_args": parsed_args,
        }
