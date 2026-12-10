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
    """A report-v3 reply (title, executive summary, key takeaways), or a follow-up answer when
    the payload holds a question (follow-ups use the same summarizer role)."""
    data = _payload(messages)
    if "question" in data:
        return followup_reply(data)
    if "changes" in data:
        return changes_reply(data["changes"])
    findings = data.get("findings") or []
    entities = {f.get("entity") for f in findings}
    by_field: dict[str, list[str]] = {}
    for f in findings:
        by_field.setdefault(str(f.get("field")), []).append(str(f.get("source")))
    takeaways = [
        f"{len(set(ids))} of {len(entities)} entities have a verified {field} "
        + "".join(f"[{i}]" for i in sorted(set(ids), key=lambda x: int(x[1:]))[:6])
        + "."
        for field, ids in list(by_field.items())[:6]
    ]
    first = takeaways[0] if takeaways else "Nothing was verified."
    summary = f"The stub found {len(findings)} verified values. {first}"
    return json.dumps(
        {
            "title": "Research report (stub)",
            "executive_summary": summary,
            "key_takeaways": takeaways or [first],
        }
    )


def followup_reply(data: dict) -> str:
    """Answers with the first excerpt whose source shares a word with the question."""
    words = {w for w in re.findall(r"[a-z0-9]{4,}", str(data.get("question", "")).lower())}
    for excerpt in data.get("excerpts") or []:
        text = " ".join(str(excerpt.get("text") or "").split())
        if words & set(re.findall(r"[a-z0-9]{4,}", text.lower())):
            sentence = text.split(". ")[0][:300]
            return json.dumps(
                {"answer": f"According to {excerpt.get('id')}: {sentence} [{excerpt.get('id')}].",
                 "answerable": True}
            )
    return json.dumps(
        {"answer": "The captured sources don't answer this question.", "answerable": False}
    )


def changes_reply(diff: dict) -> str:
    """A changes-v1 summary built only from the diff's own items and ids."""
    bullets = []
    labels = {
        "new_sources": "new source(s)",
        "removed_sources": "source(s) no longer found",
        "changed_sources": "source(s) whose page changed",
        "new_values": "newly verified value(s)",
        "changed_values": "changed value(s)",
        "removed_values": "value(s) no longer verified",
    }
    for kind, label in labels.items():
        items = diff.get(kind) or []
        if not items:
            continue
        ids = []
        for item in items[:6]:
            ref = item.get("id") or item.get("previous_id")
            if ref and f"[{ref}]" not in ids:
                ids.append(f"[{ref}]")
        bullets.append(f"{len(items)} {label} " + "".join(ids) + ".")
    if not bullets:
        return json.dumps({"headline": "Nothing changed.", "bullets": ["Nothing changed."]})
    return json.dumps({"headline": bullets[0], "bullets": bullets})
