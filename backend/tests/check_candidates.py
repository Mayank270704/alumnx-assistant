"""Find real jobs for five made-up candidates: python -m tests.check_candidates
Needs backend/.env. Only searches the portal, never posts. Writes candidates.md, which holds no keys."""
import asyncio
import uuid
from pathlib import Path

from app import db, kb
from app.jobs import JobsPortal, find_jobs
from app.llm import CallContext, Gemini
from app.resume import Profile

# name, resume, places, work mode, skills to learn
CANDIDATES = [
    ("Fresher, Python and ML", Profile(
        skills=["Python", "Machine Learning", "SQL", "Pandas"], experience_years=0,
        qualifications=["B.Tech Computer Science"], target_roles=["AI Engineer"]), [], "", ["LangChain"]),
    ("2 years, full stack, wants Hyderabad", Profile(
        skills=["JavaScript", "React", "Node.js", "TypeScript", "REST APIs"], experience_years=2,
        target_roles=["Full Stack Developer"]), ["Hyderabad"], "", []),
    ("6 years, GenAI, wants Bangalore", Profile(
        skills=["Python", "LangChain", "LangGraph", "RAG", "AWS", "Docker", "LLMs"], experience_years=6,
        target_roles=["GenAI Engineer"]), ["Bangalore"], "", []),
    ("3 years, data analyst, wants remote", Profile(
        skills=["SQL", "Excel", "Power BI", "Python"], experience_years=3,
        target_roles=["Data Analyst"]), [], "remote", []),
    ("No match expected: 1 year, chef", Profile(
        skills=["Cooking", "Menu planning"], experience_years=1, target_roles=["Chef"]), [], "", []),
]


def show(result: dict) -> list[str]:
    lines = [f"found {result['found']}, unique {result['unique']}, hidden {len(result.get('hidden', []))}, "
             f"failed searches {result['failed_searches']}, asked for: {result.get('asked_for') or '-'}, "
             f"none fit: {result.get('none_fit_the_place_or_mode', False)}"]
    for job in result["jobs"]:
        m = job["match"]
        learned = f" -> {m['score_if_learned']}" if "score_if_learned" in m else ""
        lines.append(f"- {m['score']}{learned} {m['parts']} {job['title']} | {job['company'] or '?'} | "
                     f"{job['location']}\n  have: {', '.join(m['have']) or '-'}; missing: "
                     f"{', '.join(m['missing']) or '-'}; listed: {m['skills_listed']}; learn: "
                     + "; ".join(f"{x['skill']} = {x['week'] or 'no course'}" for x in m["learn"])
                     + f"\n  {job['link']}")
    return lines + [f"- hidden: {h['title']}: {h['reason']}" for h in result.get("hidden", [])[:3]]


async def no_count(*_) -> None:
    """Test questions stay out of the dashboard counters."""


async def main() -> None:
    await db.connect()
    db.count = no_count
    await kb.load()
    llm, portal, user = Gemini(), JobsPortal(), uuid.uuid4()
    await db.pool.execute("insert into users (id, role) values ($1, 'judge')", user)
    report = []
    try:
        for name, me, places, mode, learn in CANDIDATES:
            asked = me.model_copy(update={"preferred_locations": places, "work_mode": mode})
            result = await find_jobs(llm, portal, asked, [], CallContext(user_id=user), learn,
                                     places=places, work_mode=mode)
            report += [f"\n## {name}\n", *show(result)]
            print(f"{name}: {len(result['jobs'])} jobs shown, best score "
                  f"{result['jobs'][0]['match']['score'] if result['jobs'] else '-'}")
        calls = await db.pool.fetchval("select count(*) from ai_calls where user_id = $1", user)
        report.insert(0, f"# Five made-up candidates\n\nAI calls used: {calls}")
        Path("candidates.md").write_text("\n".join(report), encoding="utf-8")
        print(f"AI calls used: {calls}. Saved to candidates.md")
    finally:
        await db.pool.execute("delete from users where id = $1", user)
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
