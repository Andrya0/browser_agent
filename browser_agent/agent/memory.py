"""Compact agent memory.

Stores recent steps, findings, errors, observation summaries, and
user responses (replies received via the `ask_user` tool). The memory
is intentionally small so the LLM context stays bounded.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from browser_agent.utils.truncate import truncate_text


@dataclass
class StepMemory:
    action: str
    result: str


@dataclass
class UserExchange:
    question: str
    answer: str


@dataclass
class AgentMemory:
    user_task: str
    steps: list[StepMemory] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    observation_summaries: list[str] = field(default_factory=list)
    user_responses: list[UserExchange] = field(default_factory=list)
    max_items: int = 16

    # ---- write helpers ----

    def add_step(self, action: str, result: str) -> None:
        self.steps.append(
            StepMemory(action=truncate_text(action, 160), result=truncate_text(result, 280))
        )
        self.steps = self.steps[-self.max_items:]

    def add_finding(self, finding: str) -> None:
        self.findings.append(truncate_text(finding, 280))
        self.findings = self.findings[-self.max_items:]

    def add_error(self, error: str) -> None:
        self.errors.append(truncate_text(error, 280))
        self.errors = self.errors[-self.max_items:]

    def add_observation_summary(self, summary: str) -> None:
        self.observation_summaries.append(truncate_text(summary, 280))
        self.observation_summaries = self.observation_summaries[-self.max_items:]

    def add_user_response(self, question: str, answer: str) -> None:
        self.user_responses.append(
            UserExchange(
                question=truncate_text(question, 200),
                answer=truncate_text(answer, 400),
            )
        )
        self.user_responses = self.user_responses[-self.max_items:]

    # ---- read ----

    def compact_context(self) -> dict:
        return {
            "task": self.user_task,
            "recent_steps": [s.__dict__ for s in self.steps[-8:]],
            "recent_findings": self.findings[-8:],
            "recent_errors": self.errors[-6:],
            "recent_observations": self.observation_summaries[-4:],
            "user_responses": [u.__dict__ for u in self.user_responses[-4:]],
        }
