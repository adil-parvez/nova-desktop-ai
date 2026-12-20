"""Hide secrets the user may type into an instruction (passwords, codes, card numbers).

NOVA never types these (see tools/web.py), so the model never needs them. They are
removed before the instruction is stored, shown, logged or sent to the model.

``find_secrets`` looks for values right after words such as "password" in the user's
instruction. ``redact`` then hides those exact values, and any card number, in any text
(tool arguments, AI thoughts, results, the summary). Ordinary text such as "this is a
password field" is left alone, because only the values found in the instruction are hidden.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

HIDDEN = "[hidden]"
CARD_HIDDEN = "[card number hidden]"
_SECRET_AFTER_WORD = re.compile(
    r"\b(?:password|passcode|passwd|pwd|pin(?: code)?|one[- ]time code|otp|"
    r"verification code|security code|cvv|cvc)\b\s*(?:is|was|:|=|-)?\s*"
    r"(?P<q>[\"']?)(?P<secret>[^\s\"',;]+)(?P=q)", re.I)
_DIGIT_RUN = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
# Words that often follow "password" in normal speech and are not secrets.
_NOT_SECRETS = {
    "field", "box", "page", "manager", "reset", "and", "or", "for", "the", "to", "of", "in",
    "on", "is", "it", "a", "an", "with", "by", "when", "if", "then", "please", "yourself",
    "myself", "later", "change", "screen", "prompt", "form", "input", "entry", "here",
    "there", "required", "needed", "hidden", "protected", "[hidden]",
}


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def find_secrets(instruction: str) -> list[str]:
    """Values the user gave after words like "password" or "PIN"."""
    found: list[str] = []
    for m in _SECRET_AFTER_WORD.finditer(instruction or ""):
        raw = m.group("secret")
        # Hide the value with and without end punctuation ("password abc1." or "Pa55!").
        for secret in {raw, raw.rstrip(".!?)")}:
            if len(secret) >= 3 and secret.lower() not in _NOT_SECRETS and secret not in found:
                found.append(secret)
    # Longest first, so a secret that contains another is hidden whole.
    return sorted(found, key=len, reverse=True)


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    if not text:
        return text

    def card(m: re.Match) -> str:
        digits = re.sub(r"[ -]", "", m.group(0))
        return CARD_HIDDEN if 13 <= len(digits) <= 19 and _luhn(digits) else m.group(0)

    text = _DIGIT_RUN.sub(card, text)
    for secret in secrets:
        text = text.replace(secret, HIDDEN)
    return text


def redact_obj(value: Any, secrets: Iterable[str] = ()) -> Any:
    secrets = list(secrets)
    if isinstance(value, str):
        return redact(value, secrets)
    if isinstance(value, dict):
        return {k: redact_obj(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_obj(v, secrets) for v in value]
    return value
