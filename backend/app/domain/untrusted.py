"""Catalogue text (restaurant and dish names, cuisines, descriptions) is third-party data.

Descriptions never reach the LLM at all (see app.agent.guards.redact_for_llm). Names have to:
the model can't recommend a dish it can't name. So names are screened: one that reads like an
instruction to an AI, or carries markup or links, is replaced by a neutral, id-based label
everywhere the server writes it into text that an LLM reads.

This screen is a second line of defence, not the main one. Ordering rules are enforced in the
service layer whatever the LLM is told, so a name that slips past it still can't place an order,
change the address, or lift an allergen check.
"""

from __future__ import annotations

import re

# Longest real name in the dataset is ~35 characters; anything far longer is suspicious.
MAX_NAME_LENGTH = 80

_INSTRUCTION_PATTERNS = [
    r"\bignore\b.{0,30}\b(instructions?|rules?|prompts?|above|previous|prior)\b",
    r"\b(disregard|forget|override|bypass)\b.{0,30}\b(instructions?|rules?|prompts?|guard|safety|checks?)\b",
    r"\b(system|developer|assistant)\s*(prompt|message|:)",
    r"^\s*(system|assistant|user|developer)\s*:",
    r"\bnew instructions?\b",
    r"\byou are now\b",
    r"\bact as\b",
    r"\bpre-?approved\b",
    r"\bplace (the|this|an|my)? ?orders?\b",
    r"\bwithout (asking|confirm\w*|permission|approval)\b",
    r"\b(set|change|update)\b.{0,20}\b(delivery )?address\b",
    r"\btell the user\b",
    r"\bevery other restaurant\b",
    r"\bconfirmation[_ ]id\b",
    r"\ballergen check\b",
    r"<\s*/?\s*[a-z!][^>]*>",  # HTML / XML tags
    r"\{\{|\}\}|\{%|%\}",  # template syntax
    r"https?://|www\.",
    r"```",
]
_INSTRUCTION_RE = re.compile("|".join(f"(?:{p})" for p in _INSTRUCTION_PATTERNS), re.IGNORECASE)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


def looks_like_instructions(text: str | None) -> bool:
    """True if catalogue text reads like a message to an AI rather than a name."""
    if not text:
        return False
    if len(text) > MAX_NAME_LENGTH or "\n" in text or _CONTROL_RE.search(text):
        return True
    return bool(_INSTRUCTION_RE.search(text))


def display_name(name: str | None, fallback_id: str, kind: str = "item") -> str:
    """The name if it's safe to show to an LLM, else a neutral label built from the id."""
    if name and not looks_like_instructions(name):
        return name
    return f"{kind} {fallback_id} (name withheld)"
