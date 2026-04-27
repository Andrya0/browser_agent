"""Entry point for the AI browser agent."""

from __future__ import annotations

import asyncio
import os

from dotenv import load_dotenv
from rich.console import Console

from browser_agent.agent.loop import run_agent_loop
from browser_agent.browser.browser import BrowserManager
from browser_agent.llm.anthropic_client import AnthropicClient
from browser_agent.llm.client import LLMClient
from browser_agent.llm.openai_client import OpenAIClient
from browser_agent.llm.zai_client import ZAIClient


console = Console()


def build_llm_client() -> LLMClient:
    provider = os.getenv("LLM_PROVIDER", "zai").strip().lower()
    if provider == "openai":
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is missing in environment.")
        return OpenAIClient(api_key=api_key, model=model)
    if provider == "anthropic":
        api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        model = os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is missing in environment.")
        return AnthropicClient(api_key=api_key, model=model)
    if provider == "zai":
        api_key = os.getenv("ZAI_API_KEY", "").strip()
        model = os.getenv("ZAI_MODEL", "glm-4.6")
        base_url = os.getenv("ZAI_BASE_URL", "https://api.z.ai/api/paas/v4")
        if not api_key:
            raise RuntimeError("ZAI_API_KEY is missing in environment.")
        return ZAIClient(api_key=api_key, model=model, base_url=base_url)
    raise RuntimeError(f"Unsupported LLM_PROVIDER: {provider}")


async def async_main() -> None:
    load_dotenv()

    agent_mode = os.getenv("AGENT_MODE", "hybrid").strip().lower()
    allow_llm = os.getenv("ALLOW_LLM", "true").strip().lower() == "true"
    enable_local_heuristics = (
        os.getenv("ENABLE_LOCAL_HEURISTICS", "false").strip().lower() == "true"
    )
    provider = os.getenv("LLM_PROVIDER", "zai").strip().lower()
    model = os.getenv(f"{provider.upper()}_MODEL", "unknown")
    headless = os.getenv("HEADLESS", "false").strip().lower() == "true"
    max_steps = int(os.getenv("MAX_STEPS", "25"))
    max_elements = int(os.getenv("MAX_ELEMENTS", "40"))

    if agent_mode in {"hybrid", "llm"} and not allow_llm:
        console.print(
            "[yellow]ALLOW_LLM=false but AGENT_MODE is hybrid/llm. "
            "Forcing local mode for this run.[/yellow]"
        )
        agent_mode = "local"

    llm_client: LLMClient | None = None
    if agent_mode != "local" and allow_llm:
        llm_client = build_llm_client()

    console.print(
        "[bold]Browser Agent[/bold] | "
        f"mode={agent_mode}, provider={provider}, model={model}, "
        f"max_steps={max_steps}, max_elements={max_elements}, "
        f"local_heuristics={str(enable_local_heuristics).lower()}, "
        f"allow_llm={str(allow_llm).lower()}"
    )

    browser = BrowserManager(user_data_dir="./user-data", headless=headless)
    page = await browser.start()
    console.print("[green]Browser started in persistent mode.[/green]")
    console.print(
        "If a site needs login, do it manually in the opened window. "
        "The agent will continue once you respond to its prompt."
    )

    try:
        while True:
            try:
                task = input("\nEnter task (or 'exit'): ").strip()
            except EOFError:
                break
            if not task:
                continue
            if task.lower() in {"exit", "quit"}:
                break
            answer = await run_agent_loop(
                llm_client=llm_client,
                page=page,
                user_task=task,
                max_steps=max_steps,
                max_elements=max_elements,
                agent_mode=agent_mode,
                allow_llm=allow_llm,
                enable_local_heuristics=enable_local_heuristics,
            )
            console.print(f"\n[bold green]Final result:[/bold green] {answer}")
    finally:
        await browser.stop()


def main() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
