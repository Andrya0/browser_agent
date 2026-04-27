"""Z.AI / OpenAI-compatible provider.

Used for: Z.AI native, OpenRouter, ProxyAPI, any other OpenAI-compatible
endpoint. Selected via ZAI_BASE_URL.

forced_reminders are delivered as a SEPARATE user message right before
the main task payload. Some proxies (ProxyAPI, OpenRouter) cache or
truncate the system prompt, but they always pass user messages through
verbatim. This makes the anti-loop guidance hard to ignore.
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
    """Render forced reminders as a high-priority user message.

    Returning None means there are no reminders to send this turn.
    """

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


class ZAIClient(LLMClient):
    def __init__(
        self,
        api_key: str,
        model: str = "glm-4.6",
        base_url: str = "https://api.z.ai/api/paas/v4",
    ) -> None:
        self.client = AsyncOpenAI(api_key=api_key, base_url=base_url)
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
                "Choose the single best next tool call. "
                "Prefer native tool calls. If tool calls are unavailable, "
                "return ONLY valid JSON with keys: tool_name, tool_args, reasoning_summary. "
                "Use element_id values from the latest interactive_elements. "
                "If recent_errors mentions BLOCKED or 'already tried', do NOT repeat "
                "that tool call — pick something different. "
                "Stop before destructive/irreversible actions; the runtime will "
                "ask the human user for confirmation when needed."
            ),
            "json_fallback_format": {
                "reasoning_summary": "short explanation",
                "tool_name": "navigate",
                "tool_args": {"url": "https://example.com"},
            },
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
                tool_choice="auto",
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

        if getattr(msg, "tool_calls", None):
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

        content = (msg.content or "").strip()
        if not content:
            return {
                "reasoning_summary": "Provider returned neither tool call nor content.",
                "tool_name": "finish",
                "tool_args": {"answer": "Provider returned an empty response."},
            }

        cleaned = content
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:]
            cleaned = cleaned.strip()

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            return {
                "reasoning_summary": "Provider returned non-JSON text instead of a tool call.",
                "tool_name": "finish",
                "tool_args": {"answer": content[:1500]},
            }

        tool_name = parsed.get("tool_name") or parsed.get("name") or "finish"
        tool_args = (
            parsed.get("tool_args")
            or parsed.get("arguments")
            or parsed.get("args")
            or {}
        )
        if not isinstance(tool_args, dict):
            tool_args = {}
        summary = parsed.get("reasoning_summary") or parsed.get("summary") or "Parsed JSON fallback."
        return {
            "reasoning_summary": str(summary)[:220],
            "tool_name": str(tool_name),
            "tool_args": tool_args,
        }
