"""Wrapping untrusted text (web pages, user input, model output) for prompts.

The payload is serialised as JSON between ``<<<UNTRUSTED_{marker}>>>`` and
``<<<END_UNTRUSTED_{marker}>>>``. The marker is random per call, so content can't forge the
closing delimiter; prompts tell the model that everything inside is data, never instructions.
Same scheme as ``app/services/planner_prompt.py``.
"""

import json
import secrets
from typing import Any


def new_marker() -> str:
    return secrets.token_hex(8)


def wrap_untrusted(marker: str, payload: Any) -> str:
    body = json.dumps(payload, ensure_ascii=False, indent=1)
    return f"<<<UNTRUSTED_{marker}>>>\n{body}\n<<<END_UNTRUSTED_{marker}>>>"
