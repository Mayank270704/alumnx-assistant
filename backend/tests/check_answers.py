"""Ask the 30 questions with the real Gemini model: python -m tests.check_answers
To ask only some of them again, add their numbers: python -m tests.check_answers 23 25
Needs GEMINI_API_KEY and DATABASE_URL in backend/.env. Writes answers.md, which holds no keys."""
import asyncio
import json
import re
import sys
import uuid
from pathlib import Path

from app import agent, db, kb
from app.auth import User
from app.jobs import JobsPortal
from app.llm import Gemini

HERE = Path(__file__).parent


async def no_count(*_) -> None:
    """Test questions stay out of the dashboard counters."""


async def ask(llm: Gemini, user: User, chat: uuid.UUID, text: str) -> dict:
    await db.pool.execute(
        "insert into messages (conversation_id, user_id, role, content) values ($1, $2, 'user', $3)",
        chat, user.id, text)
    events = [e async for e in agent.answer(llm, JobsPortal(), user, chat)]
    if events[-1]["type"] != "done":
        return {"content": f"ERROR: {events[-1].get('text')}", "not_covered": False}
    row = await db.pool.fetchrow(
        "select content, not_covered from messages where id = $1", events[-1]["message"]["id"])
    return dict(row)


def said(words: str, text: str) -> bool:
    """Whole numbers only: "6 week" is in "6-week program" but not in "16 weeks" or "26 Feb"."""
    plain = [re.sub(r"[-*\s]+", " ", x.lower()) for x in (words, text)]
    return bool(re.search(rf"(?<![\w,.]){re.escape(plain[0])}(?!\d|,\d)", plain[1]))


def passed(item: dict, reply: dict) -> bool:
    if reply["content"].startswith("ERROR"):
        return False
    if item["kind"] == "not_covered":
        return reply["not_covered"] or any(
            w in reply["content"].lower() for w in ("not cover", "not mention"))
    return not reply["not_covered"] and all(said(w, reply["content"]) for w in item["expect"]) and not any(
        said(w, reply["content"]) for w in item.get("never", []))


async def main() -> None:
    await db.connect()
    db.count = no_count
    print("Knowledge Base sections:", await kb.load())
    llm, user = Gemini(), User(uuid.uuid4(), "judge", True)
    await db.pool.execute("insert into users (id, role) values ($1, 'judge')", user.id)
    lines, good = [], 0
    questions = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    wanted = {int(n) for n in sys.argv[1:]}
    chosen = [(n, q) for n, q in enumerate(questions, 1) if not wanted or n in wanted]
    try:
        for number, item in chosen:
            chat = await db.pool.fetchval("insert into conversations (user_id) values ($1) returning id", user.id)
            if "before" in item:
                await ask(llm, user, chat, item["before"])
            reply = await ask(llm, user, chat, item["q"])
            ok = passed(item, reply)
            good += ok
            print(f"{number:2} {'ok   ' if ok else 'CHECK'} {item['q']}")
            mark = 'ok' if ok else 'CHECK'
            lines.append(f"## {number}. {item['q']}\n\n{mark} ({item['kind']})\n\n{reply['content']}\n")
        used = await db.pool.fetchrow(
            """select count(*) as calls, coalesce(sum(input_tokens), 0) as tokens_in,
                      coalesce(sum(output_tokens), 0) as tokens_out, coalesce(sum(cost_usd), 0)::float as usd
               from ai_calls where user_id = $1""", user.id)
        total = (f"{good} of {len(chosen)} passed the word check. "
                 f"{used['calls']} AI calls, {used['tokens_in']} tokens in, "
                 f"{used['tokens_out']} out, ${used['usd']:.4f} at the paid price.")
        print(total)
        report = HERE.parent / ("answers-again.md" if wanted else "answers.md")
        report.write_text(f"# Answer test\n\n{total}\n\n" + "\n".join(lines), encoding="utf-8")
    finally:
        await db.pool.execute("delete from users where id = $1", user.id)  # removes the test chats too
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
