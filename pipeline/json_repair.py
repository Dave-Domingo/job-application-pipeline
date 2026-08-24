# pipeline/json_repair.py
#
# Repairs for the specific malformed-JSON shapes a model produces when
# transcribing text containing em/en dashes or raw line breaks inside a
# JSON string field. Found live (2026-07-31, the second user 2.0 real-content test)
# in api/routers/agentic_chat.py's proposed_content decoding; relocated
# here (2026-07-31) so pipeline/cover_letter_validation.py and
# pipeline/custom_answer_validation.py — which hit the same failure
# signature parsing a model's raw JSON response — can reuse the same
# proven repairs instead of bailing out unrepaired. pipeline/ can't import
# from api/routers/, hence the shared home here rather than an import.
#
# Repairs the specific malformed shapes observed, not a general JSON
# repair — see each function's docstring for the exact shape.

import json
import re
from typing import Optional

_MALFORMED_UNICODE_ESCAPE = re.compile(r"\\ u([0-9a-fA-F]{4})")


def repair_malformed_unicode_escapes(s: str) -> str:
    """
    The model occasionally emits a literal backslash, space, then 4 hex
    digits (e.g. "2021 \\ u2013 Present") instead of either a real unicode
    character or a proper \\uXXXX escape, whenever transcribing text
    containing an en/em dash. `\\ ` isn't a valid JSON escape, so
    json.loads() correctly rejects it.
    """
    return _MALFORMED_UNICODE_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), s)


def repair_unescaped_control_chars(s: str) -> str:
    """
    The model sometimes inserts a literal, real newline/carriage-return/tab
    character (not the two-character \\n escape) inside a JSON string
    value, which JSON forbids: raw control characters are not legal inside
    a JSON string. Only touches actual control-character bytes; an
    already-correct "\\n" (backslash then the letter n, two separate
    characters) is untouched by these replacements.
    """
    return s.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")


def parse_json_with_repairs(raw: str) -> Optional[dict]:
    """
    Try to parse raw as JSON; if that fails, retry against the known real
    repaired variants (unicode-escape repair, control-char repair, both
    together) before giving up. Returns the first candidate that parses,
    or None if none of them do — callers treat None as "still not
    parseable, nothing more to try here," not as an error to raise.
    """
    candidates = [
        raw,
        repair_malformed_unicode_escapes(raw),
        repair_unescaped_control_chars(raw),
        repair_unescaped_control_chars(repair_malformed_unicode_escapes(raw)),
    ]
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return None
