"""Guards for degenerate model output before platform delivery."""

from __future__ import annotations

import re

_REPEAT_RE = re.compile(r"(.{1,16})\1{39,}", re.DOTALL)
_MIN_REPEAT_CHARS = 160
_MIN_REPEAT_FRACTION = 0.20


def repetitive_degeneration_reason(text: str) -> str | None:
    """Return a short reason when text contains model-repeat degeneration.

    This catches provider failure modes such as ``叠加叠加叠加...`` or long
    repeated short phrases. The guard is intentionally conservative: a repeated
    segment must be both long in absolute terms and a meaningful fraction of
    the outbound message before delivery is suppressed.
    """

    if not text or len(text) < _MIN_REPEAT_CHARS:
        return None

    match = _REPEAT_RE.search(text)
    if not match:
        return None

    repeated = match.group(0)
    if len(repeated) < _MIN_REPEAT_CHARS:
        return None
    if len(repeated) / max(len(text), 1) < _MIN_REPEAT_FRACTION:
        return None

    unit = match.group(1)
    repeats = max(1, len(repeated) // max(len(unit), 1))
    preview = unit.replace("\n", "\\n")[:32]
    return f"repeated unit {preview!r} approximately {repeats}x"


def replacement_notice(reason: str) -> str:
    """User-visible notice for suppressed degenerate output."""

    return (
        "⚠️ Model-Output wurde verworfen: degenerierte Wiederholung erkannt "
        f"({reason}).\n\n"
        "Bitte denselben Auftrag neu starten oder auf ein robusteres Modell "
        "eskalieren; die Rohantwort wurde absichtlich nicht in den Chat gespült."
    )
