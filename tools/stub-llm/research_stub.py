"""Deterministic extractor and report replies for the stub LLM (manual testing only).

Not an AI. The extractor copies the page's first sentence as the quote, so the verbatim check
passes. The report lists the findings it received with their citation ids, so the Citation
Guard passes.
"""

import json
import re

_PAYLOAD = re.compile(r"<<<UNTRUSTED_([0-9a-f]+)>>>\n(.*?)\n<<<END_UNTRUSTED_\1>>>", re.S)


def _payload(messages: list[dict]) -> dict:
    for message in reversed(messages):
        if message.get("role") == "user":
            match = _PAYLOAD.search(str(message.get("content") or ""))
            if match:
                try:
                    return json.loads(match.group(2))
                except ValueError:
                    return {}
    return {}


def extract_reply(messages: list[dict]) -> str:
    data = _payload(messages)
    page = data.get("page") or {}
    fields = data.get("fields") or []
    text = " ".join(str(page.get("text") or "").split())
    sentence = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0][:500].strip()
    if not sentence or not fields:
        return json.dumps({"claims": []})
    words = sentence.split()
    value = " ".join(words[: min(4, len(words))])
    entity = (page.get("title") or words[0])[:200]
    claim = {
        "entity_name": entity,
        "field_name": fields[0].get("field_name", "unknown"),
        "value": value,
        "quote": sentence,
    }
    return json.dumps({"claims": [claim]})


def report_reply(messages: list[dict]) -> str:
    """A report-v2 reply: title, executive summary and key findings (PARE adds the rest)."""
    data = _payload(messages)
    findings = data.get("findings") or []
    items = [
        f"{f.get('entity')}: {f.get('field')} is {f.get('value')} [{f.get('source')}]."
        for f in findings[:12]
    ]
    first = items[0] if items else "Nothing was verified."
    summary = f"The stub found {len(findings)} verified values. {first}"
    return json.dumps(
        {
            "title": "Research report (stub)",
            "executive_summary": summary,
            "key_findings": items or [first],
        }
    )
