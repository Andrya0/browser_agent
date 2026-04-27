from __future__ import annotations

import re
from urllib.parse import urlparse


def extract_url_from_task(task: str) -> str | None:
    text = task.strip()
    if not text:
        return None

    full_url = re.search(r"(https?://[^\s,;]+)", text, flags=re.IGNORECASE)
    if full_url:
        return full_url.group(1).rstrip(").,!?;:\"'")

    domain = re.search(
        r"\b((?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,})(/[^\s,;]*)?",
        text,
        flags=re.IGNORECASE,
    )
    if not domain:
        return None
    host = domain.group(1)
    path = domain.group(2) or ""
    return f"https://{host}{path}".rstrip(").,!?;:\"'")


def normalize_url_for_compare(url: str) -> str:
    value = (url or "").strip()
    if not value or value == "about:blank":
        return value
    try:
        parsed = urlparse(value)
    except Exception:
        return value.lower().rstrip("/")

    scheme = (parsed.scheme or "https").lower()
    host = (parsed.hostname or "").lower()
    raw_path = parsed.path or ""
    if raw_path in {"", "/"}:
        path = ""
    else:
        path = raw_path.rstrip("/")
    return f"{scheme}://{host}{path}"


def urls_match(current_url: str, target_url: str) -> bool:
    return normalize_url_for_compare(current_url) == normalize_url_for_compare(target_url)

