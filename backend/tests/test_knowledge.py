"""Checks on the real Knowledge Base: the search finds the right section, and facts stay with their course."""
import json
import re
from pathlib import Path

import pytest
import pytest_asyncio

from app import db, facts, kb

QUESTIONS = json.loads((Path(__file__).parent / "questions.json").read_text())


@pytest_asyncio.fixture
async def real_kb(monkeypatch):
    monkeypatch.setattr(kb, "FOLDER", Path(__file__).parent.parent / "knowledge")
    await db.connect()
    await kb.load()
    yield
    await db.close()


async def test_search_finds_the_right_section(real_kb):
    missed = []
    for item in QUESTIONS:
        if "section" not in item:
            continue
        found = await kb.search(item["q"], item.get("before", ""))
        if not any(re.search(item["section"], s["title"], re.I) for s in found):
            missed.append((item["q"], [s["title"].split(" > ")[-1] for s in found]))
    assert missed == []


def wrong(reply, sections):
    return facts.wrong_facts(reply, sections, aliases=kb.aliases, plans=tuple(kb.plans))


async def test_facts_stay_with_their_plan_and_course(real_kb):
    sections = [dict(r) for r in await db.pool.fetch("select course, title, content from kb_sections")]
    for good in ("The Standard plan costs ₹20,060 incl. GST.",
                 "The AI FDE Accelerator costs ₹20,060 (Standard) or ₹25,000 with Placement Support.",
                 "The accelerator runs from 18 January to 26 February 2027, 9 PM to 10 PM IST.",
                 "The mentorship is ₹1,25,000 and has 6 months of support."):
        assert wrong(good, sections) == [], good
    for bad in ("The Standard plan of the accelerator costs ₹25,000.", "The mentorship costs ₹20,060.",
                "The accelerator lasts 12 weeks.", "The accelerator starts on 7 January.",
                "Accelerator live sessions are at 6 PM."):
        assert wrong(bad, sections), bad


async def test_saved_answers_match_the_document(real_kb):
    sections = [dict(r) for r in await db.pool.fetch("select course, title, content from kb_sections")]
    for item in kb.saved_answers():
        assert wrong(item["answer"], sections) == [], item["question"]


@pytest.mark.parametrize("skill,week", [
    ("RAG", "Week 4"), ("Retrieval-Augmented Generation (RAG)", "Week 4"), ("LangGraph", "Week 2"),
    ("MCP", "Week 6"), ("Large Language Models", "Week 1"), ("Vector Database", "Week 4"), ("Guardrails", "Week 3")])
async def test_missing_skill_points_to_the_right_week(real_kb, skill, week):
    assert await kb.find_skill(skill) == {"course": "AI FDE Accelerator", "week": week}


async def test_a_skill_that_is_not_taught_is_not_sold(real_kb):
    for skill in ("Docker", "Java", "Kubernetes", "React"):
        assert await kb.find_skill(skill) is None
