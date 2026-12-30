"""Zero-dependency helpers for cleaning LLM JSON text responses."""

import re

_CODE_FENCE_START_RE = re.compile(r"^```(?:json)?\s*", re.IGNORECASE)
_CODE_FENCE_END_RE = re.compile(r"\s*```$")


def strip_markdown_json_fence(raw_text: str) -> str:
    """Remove optional surrounding markdown code fences (case-insensitive ``json`` tag)."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = _CODE_FENCE_START_RE.sub("", cleaned)
        cleaned = _CODE_FENCE_END_RE.sub("", cleaned)
    return cleaned.strip()
