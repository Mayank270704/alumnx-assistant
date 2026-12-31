"""Knowledge Base: load the document into PostgreSQL and search it without any AI call."""
import hashlib
import json
import os
import re
from pathlib import Path

from . import db
from .config import settings

FOLDER = Path(os.getenv("KNOWLEDGE_DIR") or Path(__file__).parent.parent / "knowledge")
MAX_SECTION = 1800
document = ""                        # the whole text, for the fact check
aliases: dict[str, list[str]] = {}   # course -> its short names
plans: list[str] = []                # names of price plans
teaching: list[str] = []             # courses that teach skills week by week

# People use other words than the document does. This costs nothing and helps the search.
_ALSO_MEANS = {
    r"cost|price|pricing|charges?|how much|pay|₹|rupees": "fee",
    r"begins?|start(?:s|ing)?|when|next batch|batch": "dates start cohort",
    r"how long|duration|length": "duration weeks",
    r"timings?|what time|schedule": "timings schedule live sessions",
    r"syllabus|topics?|modules?|learn": "curriculum week",
    r"ceo|owner|founders?|instructor|teacher|trainer": "founder Vijender instructor",
    r"phone|email|address|located|location|reach|office": "contact office",
    r"guarantee[ds]?|job assurance": "job guarantee",
    r"alumni|testimonials?|reviews?|placed": "success stories alumni",
    r"eligib\w*|who can|prerequisites?|beginners?|fresher": "who it is for eligibility experience needed",
    r"doubts?|help": "TA support doubts",
    r"company|corporate|team training": "corporate training",
    r"hackathon|competition|contest": "FDE Talent Hunt",
    r"internship|intern": "prizes internship",
    r"difference|compare|better": "plans compared",
}


def split_sections(markdown: str) -> list[dict]:
    """Cut the document at its headings. A heading marked {course} names the course that owns
    every section below it, which is how each fee and date stays with the right course."""
    sections: list[dict] = []
    trail: list[tuple[int, str]] = []
    course, course_level = "", 0
    body: list[str] = []

    def flush() -> None:
        text = "\n".join(body).strip()
        body.clear()
        if not text:
            return
        title = " > ".join(t for _, t in trail) or "Alumnx AI Labs"
        for part, chunk in enumerate(_chunks(text)):
            digest = hashlib.sha256(f"{title}\n{chunk}".encode()).hexdigest()
            slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[-70:]
            sections.append({
                "id": f"{slug}-{part}" if part else slug,
                "course": course, "title": title, "content": chunk, "hash": digest,
            })

    for line in markdown.splitlines():
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if not heading:
            body.append(line)
            continue
        flush()
        level, title = len(heading[1]), heading[2].strip()
        if course and level <= course_level:
            course, course_level = "", 0
        if title.endswith("{course}"):
            title = title.removesuffix("{course}").strip()
            course, course_level = title, level
        while trail and trail[-1][0] >= level:
            trail.pop()
        trail.append((level, title))
    flush()

    seen: dict[str, int] = {}
    for s in sections:
        seen[s["id"]] = seen.get(s["id"], 0) + 1
        if seen[s["id"]] > 1:
            s["id"] += f"-x{seen[s['id']]}"
    return sections


def _chunks(text: str) -> list[str]:
    chunks, current = [], ""
    for block in re.split(r"\n\s*\n", text):
        if current and len(current) + len(block) > MAX_SECTION:
            chunks.append(current)
            current = ""
        current = f"{current}\n\n{block}".strip()
    return chunks + [current] if current else chunks


async def load() -> int:
    """Copy the document into the database. Unchanged sections are left alone."""
    global document
    sections = split_sections((FOLDER / "alumnx.md").read_text(encoding="utf-8"))
    document = "\n".join(f"{s['title']}\n{s['content']}" for s in sections)
    courses = json.loads((FOLDER / "courses.json").read_text(encoding="utf-8"))
    aliases.update({c["name"]: c["also"] for c in courses})
    plans[:] = [p for c in courses for p in c["plans"]]
    teaching[:] = [c["name"] for c in courses if c["teaches"]]
    async with db.pool.acquire() as con, con.transaction():
        await con.execute("delete from kb_sections where not id = any($1)", [s["id"] for s in sections])
        await con.executemany(
            """insert into kb_sections (id, position, course, title, content, content_hash)
               values ($1, $2, $3, $4, $5, $6)
               on conflict (id) do update set position = excluded.position, course = excluded.course,
                 title = excluded.title, content = excluded.content, content_hash = excluded.content_hash
               where kb_sections.content_hash <> excluded.content_hash
                  or kb_sections.position <> excluded.position""",
            [(s["id"], i, s["course"], s["title"], s["content"], s["hash"])
             for i, s in enumerate(sections)],
        )
    return len(sections)


_SEARCH = """
with q as (
  select replace(plainto_tsquery('english', $1)::text, '&', '|')::tsquery as main,
         replace(plainto_tsquery('english', $2)::text, '&', '|')::tsquery as topic
)
select id, course, title, content,
       ts_rank_cd(search, main, 1) + 0.35 * ts_rank_cd(search, topic, 1)
         + 0.4 * greatest(word_similarity($1, title), word_similarity(title, $1)) as score
from kb_sections, q
where search @@ main or search @@ topic or word_similarity($1, title) > 0.45
order by score desc, position
limit $3
"""


async def search(question: str, topic: str = "", limit: int = 6) -> list[dict]:
    """Find the sections that match the question. The chat topic helps short follow-ups."""
    extra = " ".join(words for said, words in _ALSO_MEANS.items() if re.search(rf"\b(?:{said})\b", question, re.I))
    rows = await db.pool.fetch(_SEARCH, f"{question[:500]} {extra}", topic[:300], limit)
    return [dict(r) for r in rows]


_SHORT = {
    "large language models": "llm", "large language model": "llm", "generative ai": "genai",
    "model context protocol": "mcp", "retrieval augmented generation": "rag", "ai agents": "agents",
    "agentic ai": "ai agents", "llm evaluation": "evals",
}


async def find_skill(skill: str) -> dict | None:
    """The course week that teaches a skill, or None when the document does not mention one."""
    # "Retrieval-Augmented Generation (RAG)" is looked up by its long and its short name.
    names = [n.strip().lower() for n in re.split(r"[()/]", skill) if len(n.strip()) > 1] or [skill.lower()]
    names += [_SHORT[n] for n in names if n in _SHORT]
    pattern = r"(?<![a-z0-9])(?:" + "|".join(re.escape(n.removesuffix("s")) for n in names) + r")s?(?![a-z0-9+#])"
    rows = await db.pool.fetch(
        """select course, title, content from kb_sections
           where course = any($1) order by position""", teaching,
    )
    fallback = None
    for r in rows:
        week = _week(r["title"])
        for line in [r["title"], *r["content"].splitlines()]:
            week = _week(line) or week
            if re.search(pattern, line.lower()):
                if week:
                    return {"course": r["course"], "week": week}
                fallback = fallback or {"course": r["course"], "week": ""}
    return fallback


def _week(line: str) -> str:
    m = re.search(r"\bweeks?\s*(\d+(?:\s*(?:-|–|to|and|&)\s*\d+)?)", line, re.I)
    # "12 weeks" is a length, not a week number; the pattern above only accepts "Week 12".
    return f"Week {m[1]}" if m else ""


def saved_answers() -> list[dict]:
    """Ready-made answers, checked by hand against the document. They cost no AI tokens."""
    return json.loads((FOLDER / "saved_answers.json").read_text(encoding="utf-8"))


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def saved_answer_for(question: str) -> dict | None:
    wanted = _plain(question)
    for item in saved_answers():
        if wanted in {_plain(q) for q in [item["question"], *item.get("also", [])]}:
            return item
    return None


def support_line() -> str:
    contact = settings.support_contact or json.loads(
        (FOLDER / "support.json").read_text(encoding="utf-8"))["contact"]
    return contact
