from __future__ import annotations


def truncate_text(value: str | None, limit: int = 200) -> str:
    if not value:
        return ""
    clean = " ".join(value.split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 3] + "..."

