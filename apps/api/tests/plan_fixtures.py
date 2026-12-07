"""A realistic planner reply (PlanDraft JSON) used by the planner tests."""

import copy
import json
from typing import Any

_DRAFT: dict[str, Any] = {
    "title": "Bengaluru AI startups with public funding",
    "objective_summary": (
        "Identify AI startups headquartered in Bengaluru and collect their name, website "
        "and publicly reported total funding, with funding verified across sources."
    ),
    "scope": {
        "research_topic": "AI startups in Bengaluru",
        "geographic_scope": "Bengaluru, India",
        "time_period": "Founded 2015 or later",
        "target_entity_count": 25,
        "target_entity_type": "Company",
        "inclusion_criteria": ["Headquartered in Bengaluru", "Core product uses AI"],
        "exclusion_criteria": ["Subsidiaries of multinationals"],
        "assumptions": ["'AI startup' means AI is central to the product"],
        "limitations": ["Private funding data may be incomplete"],
    },
    "research_questions": [
        {
            "question_id": "q1",
            "research_question": "Which AI startups are headquartered in Bengaluru?",
            "purpose": "Build the candidate list",
            "related_fields": ["company_name", "website"],
        },
        {
            "question_id": "q2",
            "research_question": "How much funding has each startup publicly reported?",
            "purpose": "Collect funding",
            "related_fields": ["total_funding_usd"],
        },
    ],
    "data_fields": [
        {
            "field_name": "company_name",
            "field_description": "Commonly used company name",
            "data_type": "string",
            "required": True,
            "verification_required": False,
            "expected_source_types": ["official_website"],
            "extraction_instructions": "Use the name on the official website",
        },
        {
            "field_name": "website",
            "field_description": "Official website",
            "data_type": "url",
            "required": True,
            "verification_required": False,
            "expected_source_types": ["official_website"],
            "extraction_instructions": "The company's own domain",
        },
        {
            "field_name": "total_funding_usd",
            "field_description": "Total publicly reported funding in USD",
            "data_type": "money",
            "required": False,
            "verification_required": True,
            "expected_source_types": ["news", "company_filings"],
            "extraction_instructions": "Sum of disclosed rounds; note the currency",
        },
    ],
    "suggested_fields": [
        {
            "field_name": "founded_year",
            "field_description": "Year founded",
            "data_type": "integer",
            "required": False,
            "verification_required": False,
            "expected_source_types": ["official_website"],
            "extraction_instructions": "From the About page",
        }
    ],
    "subtasks": [
        {
            "subtask_id": "s1",
            "title": "Discover candidates",
            "description": "Find AI startups headquartered in Bengaluru from directories and news.",
            "objective": "A list of candidate companies",
            "search_queries": ["Bengaluru AI startups", "AI startups Bangalore funding"],
            "target_entities": ["AI startups in Bengaluru"],
            "required_fields": ["company_name", "website"],
            "expected_output": "Candidate list with websites",
            "source_requirements": ["Directories and reputable news"],
            "dependencies": [],
            "priority": "high",
        },
        {
            "subtask_id": "s2",
            "title": "Collect funding",
            "description": "Find publicly reported funding for each candidate.",
            "objective": "Funding totals",
            "search_queries": ["{company_name} funding round", "bengaluru ai startups"],
            "target_entities": ["Each candidate"],
            "required_fields": ["total_funding_usd"],
            "expected_output": "Funding with sources",
            "source_requirements": ["Two independent sources"],
            "dependencies": ["s1"],
            "priority": "medium",
        },
    ],
    "source_strategy": {
        "categories": [
            {
                "category": "official_website",
                "why_relevant": "Authoritative for name and location",
                "information_provided": "Name, website, HQ",
                "expected_reliability": "high",
                "independent_verification_required": False,
            },
            {
                "category": "news",
                "why_relevant": "Funding announcements",
                "information_provided": "Funding rounds",
                "expected_reliability": "medium",
                "independent_verification_required": True,
            },
        ],
        "notes": ["Prefer primary announcements"],
    },
    "verification_strategy": {
        "fields_requiring_verification": ["total_funding_usd"],
        "min_independent_sources": 2,
        "source_independence_rules": ["Different publishers"],
        "conflict_detection": ["Flag differences above 10%"],
        "missing_data_handling": ["Leave empty and mark as not found"],
        "evidence_requirements": ["Quote the sentence with the amount"],
        "confidence_criteria": ["High when two independent sources agree"],
    },
    "limits": {
        "max_target_entities": 30,
        "max_subtasks": 4,
        "max_search_queries": 10,
        "max_pages_per_entity": 6,
        "max_depth": 2,
        "max_execution_minutes": 90,
        "max_ai_cost_usd": 3.0,
        "stop_conditions": ["Stop after 25 verified companies"],
    },
    "risks": {
        "research_difficulties": ["Funding is often undisclosed"],
        "data_availability_risks": ["Small startups have little coverage"],
        "source_reliability_risks": ["Aggregators can be outdated"],
        "ambiguous_requirements": [],
        "duplication_risks": ["Same company under different names"],
        "scope_limitations": ["Only public sources"],
        "recommendations": ["Add founding year to filter older companies"],
    },
}


def draft(**overrides: Any) -> dict[str, Any]:
    """A deep copy of the realistic draft, with top-level keys replaced."""
    data = copy.deepcopy(_DRAFT)
    data.update(overrides)
    return data


def draft_json(**overrides: Any) -> str:
    return json.dumps(draft(**overrides))


def on_topic_draft_json(title: str, objective: str, **hints: Any) -> str:
    """A valid draft about the given task, built by the local stub planner (tools/stub-llm)."""
    import sys
    from pathlib import Path

    stub_dir = str(Path(__file__).resolve().parents[3] / "tools" / "stub-llm")
    if stub_dir not in sys.path:
        sys.path.insert(0, stub_dir)
    from planner_stub import build_plan

    request = {"title": title, "objective": objective, "hints": hints}
    return json.dumps(build_plan({"research_request": request}))
