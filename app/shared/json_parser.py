"""
Centralized JSON Parser — robust extraction of JSON from LLM output.

Replaces 4 duplicate implementations that share a critical bug: naive
character-level bracket matching that breaks on braces inside JSON
string values (e.g. {"key": "value with { brace"}).

Duplicate sites replaced:
  - app/decisionspace/services.py   — OpenAIService._safe_json()
  - app/intelligence/layer3_service.py — StrategicAnalysisService._parse_json()
  - app/action/services.py          — ActionEngineService._parse_json()
  - app/decisionspace/web_discovery.py — WebDiscoveryService._safe_json()

Usage:
    from app.shared.json_parser import parse_llm_json

    data = parse_llm_json(raw_text, expected_type=dict)   # returns {} on failure
    data = parse_llm_json(raw_text, expected_type=list)   # returns [] on failure
"""

import json
from typing import Any, Type, Union


def parse_llm_json(
    text: str,
    expected_type: Type = dict,
) -> Any:
    """
    Robustly parse JSON from LLM output.

    Strategy:
      1. Try direct json.loads on the stripped text.
      2. Strip markdown code fences, try again.
      3. Use STRING-AWARE bracket extraction (handles braces inside quoted
         strings and escaped characters) to isolate the outermost JSON object
         or array, then parse.
      4. On total failure, return the appropriate empty fallback.

    Args:
        text:          Raw LLM output that may contain JSON.
        expected_type: ``dict`` or ``list`` — determines both the bracket pair
                       to search for first AND the fallback value on failure.

    Returns:
        Parsed JSON value, or ``{}`` / ``[]`` if parsing fails entirely.
    """
    if not text or not text.strip():
        return _fallback(expected_type)

    text = text.strip()

    # ── Step 1: Direct parse ────────────────────────────────────────────
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        pass

    # ── Step 2: Strip markdown fences and retry ─────────────────────────
    stripped = _strip_markdown_fences(text)
    if stripped != text:
        try:
            return json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            pass

    # ── Step 3: String-aware bracket extraction ─────────────────────────
    # Try the expected type's bracket pair first, then the other.
    if expected_type is list:
        bracket_order = [('[', ']'), ('{', '}')]
    else:
        bracket_order = [('{', '}'), ('[', ']')]

    for open_ch, close_ch in bracket_order:
        extracted = _extract_balanced(stripped, open_ch, close_ch)
        if extracted is not None:
            try:
                return json.loads(extracted)
            except (json.JSONDecodeError, ValueError):
                continue

    # ── Step 4: Fallback ────────────────────────────────────────────────
    return _fallback(expected_type)


# ── Internal helpers ────────────────────────────────────────────────────────

def _fallback(expected_type: Type) -> Union[dict, list]:
    """Return an empty container matching the expected type."""
    if expected_type is list:
        return []
    return {}


def _strip_markdown_fences(text: str) -> str:
    """Remove markdown code fences (```json ... ``` or ``` ... ```)."""
    if not text.startswith('```'):
        return text
    lines = text.split('\n')
    # Find the opening fence line and the closing fence line
    start = 1  # skip the opening ``` line
    end = len(lines)
    for i in range(len(lines) - 1, 0, -1):
        if lines[i].strip().startswith('```'):
            end = i
            break
    return '\n'.join(lines[start:end]).strip()


def _extract_balanced(text: str, open_ch: str, close_ch: str) -> Union[str, None]:
    """
    Extract the first balanced bracket pair from *text*, using
    STRING-AWARE scanning that correctly ignores brackets inside
    JSON string literals.

    Handles:
      - Double-quoted strings (including escaped quotes like \\")
      - Nested brackets at arbitrary depth
      - Brackets inside string values (the bug in the old implementations)

    Returns the substring from the opening bracket to the matching
    closing bracket (inclusive), or None if no balanced pair is found.
    """
    start = text.find(open_ch)
    if start == -1:
        return None

    depth = 0
    in_string = False
    i = start

    while i < len(text):
        ch = text[i]

        if in_string:
            if ch == '\\':
                # Skip the next character (escaped char)
                i += 2
                continue
            if ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    return text[start:i + 1]

        i += 1

    return None
