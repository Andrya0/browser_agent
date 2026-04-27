from __future__ import annotations

import os

from rich.console import Console
from rich.panel import Panel


console = Console()


def log_step(message: str) -> None:
    console.print(f"[bold cyan]STEP[/bold cyan] {message}")


def log_tool_call(name: str, args: dict) -> None:
    console.print(f"[bold yellow]TOOL[/bold yellow] {name} {args}")


def log_tool_result(name: str, result: dict) -> None:
    status = "ok" if result.get("ok") else "error"
    color = "green" if status == "ok" else "red"
    if name == "observe_page" and result.get("ok"):
        verbose = os.getenv("VERBOSE_OBSERVATION", "false").strip().lower() == "true"
        observation = result.get("observation", {})
        if not verbose:
            console.print(
                "[bold green]RESULT[/bold green] observe_page -> "
                f"ok=True url={observation.get('url', '')} "
                f"title={observation.get('title', '')} "
                f"elements_count={observation.get('elements_count', 0)}"
            )
            return
    console.print(f"[bold {color}]RESULT[/bold {color}] {name} -> {result}")


def log_reasoning_summary(summary: str) -> None:
    console.print(Panel(summary, title="Agent Summary", border_style="blue"))


def log_warning(message: str) -> None:
    console.print(f"[bold magenta]WARN[/bold magenta] {message}")


def log_target_element(tool_name: str, args: dict, observation: dict) -> None:
    """Log the human-readable identity of the element a tool is about to act on.

    Helpful when the LLM's reasoning_summary is short — you can still see
    in the terminal what `e13` actually is (its text/href/role).
    """

    element_id = args.get("element_id")
    if not element_id:
        return
    for item in observation.get("interactive_elements", []):
        if item.get("id") == element_id:
            text = (item.get("text") or item.get("label") or item.get("placeholder") or "").strip()
            href = item.get("href") or ""
            role = item.get("role") or item.get("tag") or ""
            parts = [f"id={element_id}", f"role={role}"]
            if text:
                parts.append(f"text={text[:80]!r}")
            if href:
                parts.append(f"href={href[:120]}")
            console.print(f"[dim]      target -> {' '.join(parts)}[/dim]")
            return
    console.print(f"[dim]      target -> id={element_id} (NOT in current observation!)[/dim]")
