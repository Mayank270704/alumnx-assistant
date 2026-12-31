"""The web API. Each route is short: check the caller, do one thing, return."""
import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import agent, dashboard, db, insight, kb, resume, shield
from .auth import User, admin_user, current_user, local_token, verify_human
from .config import settings
from .jobs import JobsPortal
from .llm import AIBusy, CallContext, Gemini, QuotaReached
from .privacy import clean_message

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
for noisy in ("httpx", "httpx2", "mcp", "google_genai"):
    logging.getLogger(noisy).setLevel(logging.ERROR)  # their logs can contain private links
log = logging.getLogger("api")

_background: set[asyncio.Task] = set()


def in_background(work) -> asyncio.Task:
    task = asyncio.create_task(work)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.connect()
    log.info("Knowledge Base: %d sections", await kb.load())
    app.state.llm = getattr(app.state, "llm", None) or Gemini()
    app.state.portal = getattr(app.state, "portal", None) or JobsPortal()
    in_background(insight.loop(app.state.llm))
    yield
    for task in list(_background):
        task.cancel()
    await db.close()


app = FastAPI(title="Alumnx assistant", lifespan=lifespan,
              docs_url="/docs" if settings.is_local else None, redoc_url=None, openapi_url=
              "/openapi.json" if settings.is_local else None)
app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_methods=["*"],
                   allow_headers=["Authorization", "Content-Type"])


@app.exception_handler(shield.Blocked)
async def blocked(_: Request, e: shield.Blocked) -> JSONResponse:
    return JSONResponse({"detail": e.message, "reason": e.reason}, 429)


# ---- public ------------------------------------------------------------------------------


@app.api_route("/api/health", methods=["GET", "HEAD"])
async def health() -> dict:
    """The free uptime check calls this, which keeps the server and the database awake."""
    await db.pool.fetchval("select 1")
    return {"ok": True}


@app.get("/api/config")
async def public_config() -> dict:
    return {
        "supabase_url": settings.supabase_url, "supabase_key": settings.supabase_publishable_key,
        "turnstile_site_key": settings.turnstile_site_key if settings.turnstile_secret else "",
        "local_login": settings.is_local, "made_up_resumes_only": not settings.ai_paid_tier,
        "questions": [q["question"] for q in kb.saved_answers() if q.get("show")],
    }


class LocalLogin(BaseModel):
    email: str


@app.post("/api/local-login")
async def local_login(body: LocalLogin) -> dict:
    return {"token": local_token(body.email)}


# ---- user ----------------------------------------------------------------------------------


@app.get("/api/me")
async def me(user: User = Depends(current_user)) -> dict:
    return {"admin": user.is_admin, "human": user.human}


class HumanToken(BaseModel):
    token: str = Field(max_length=4096)


@app.post("/api/human")
async def human(body: HumanToken, user: User = Depends(current_user)) -> dict:
    if settings.turnstile_secret and not await verify_human(user, body.token):
        raise HTTPException(400, "The human check did not pass. Please try again.")
    return {"human": True}


async def own_chat(conversation_id: uuid.UUID, user: User = Depends(current_user)) -> uuid.UUID:
    """Every chat route uses this, so nobody can open another user's chat."""
    found = await db.pool.fetchval(
        "select id from conversations where id = $1 and user_id = $2", conversation_id, user.id)
    if not found:
        raise HTTPException(404, "Chat not found.")
    return conversation_id


@app.get("/api/conversations")
async def list_chats(before: str = "", user: User = Depends(current_user)) -> list[dict]:
    rows = await db.pool.fetch(
        """select c.id::text, c.title, c.last_message_at::text as at, m.content as last
           from conversations c
           join lateral (select content from messages where conversation_id = c.id order by id desc limit 1) m on true
           where c.user_id = $1 and ($2 = '' or c.last_message_at < nullif($2, '')::timestamptz)
           order by c.last_message_at desc limit 30""", user.id, before)
    return [{**dict(r), "last": r["last"][:80]} for r in rows]


@app.post("/api/conversations")
async def new_chat(user: User = Depends(current_user)) -> dict:
    # Reuse an empty chat, so repeated clicks do not fill the database.
    empty = await db.pool.fetchval(
        """select id from conversations c where user_id = $1
           and not exists (select 1 from messages where conversation_id = c.id) limit 1""", user.id)
    return {"id": str(empty or await db.pool.fetchval(
        "insert into conversations (user_id) values ($1) returning id", user.id))}


@app.delete("/api/conversations/{conversation_id}")
async def delete_chat(chat: uuid.UUID = Depends(own_chat)) -> dict:
    await db.pool.execute("delete from conversations where id = $1", chat)
    return {"deleted": True}


@app.get("/api/conversations/{conversation_id}/messages")
async def messages(before: int = 0, chat: uuid.UUID = Depends(own_chat),
                   user: User = Depends(current_user)) -> dict:
    """One page of 30 messages, newest page first. Only the team and judges get tokens and cost."""
    rows = await db.pool.fetch(
        """select m.id, m.role, m.content, m.payload, m.turn_id, m.answered, m.created_at,
                  f.rating, f.source
           from messages m left join feedback f on f.message_id = m.id
           where m.conversation_id = $1 and ($2 = 0 or m.id < $2) order by m.id desc limit 30""", chat, before)
    turns = [r["turn_id"] for r in rows if user.is_admin and r["role"] == "assistant" and r["turn_id"]]
    stages = await db.pool.fetch(
        """select turn_id, stage, count(*) as calls, sum(input_tokens) as input, sum(output_tokens) as output,
                  sum(cost_usd)::float as cost
           from ai_calls where turn_id = any($1) group by turn_id, stage order by min(id)""", turns)
    by_turn: dict = {}
    for s in stages:
        by_turn.setdefault(s["turn_id"], []).append({k: v for k, v in s.items() if k != "turn_id"})
    result = [{
        "id": r["id"], "role": r["role"], "content": r["content"], "payload": r["payload"],
        "answered": r["answered"], "created_at": r["created_at"].isoformat(),
        # The user sees only their own rating, not what the AI guessed.
        "rating": r["rating"] if r["source"] == "human" else None,
        "usage": agent.usage_total(by_turn.get(r["turn_id"], []))
        if user.is_admin and r["role"] == "assistant" else None,
    } for r in reversed(rows)]
    return {"messages": result, "more": len(rows) == 30,
            "usage": await dashboard.chat_usage(chat) if user.is_admin else None}


class NewMessage(BaseModel):
    text: str = Field(max_length=20_000)


async def _save_user_message(user: User, chat: uuid.UUID, text: str, answered: bool = False) -> dict:
    row = await db.pool.fetchrow(
        """insert into messages (conversation_id, user_id, role, content, text_hash, answered)
           values ($1, $2, 'user', $3, $4, $5) returning id, created_at""",
        chat, user.id, text, shield.text_hash(text), answered)
    await db.pool.execute(
        """update conversations set last_message_at = now(),
             title = case when title = 'New chat' then $2 else title end where id = $1""",
        chat, " ".join(text.split())[:60])
    await db.count("queries")
    return {"id": row["id"], "role": "user", "content": text, "created_at": row["created_at"].isoformat()}


@app.post("/api/conversations/{conversation_id}/messages")
async def send(body: NewMessage, request: Request, chat: uuid.UUID = Depends(own_chat),
               user: User = Depends(current_user)) -> StreamingResponse:
    await shield.check_message(user, body.text)
    saved = await _save_user_message(user, chat, clean_message(body.text.strip()))
    return _stream_answer(request, user, chat, {"type": "saved", "message": saved})


@app.post("/api/conversations/{conversation_id}/retry")
async def retry(request: Request, chat: uuid.UUID = Depends(own_chat),
                user: User = Depends(current_user)) -> StreamingResponse:
    if not user.human:
        raise shield.Blocked("human check", "Please complete the human check first.")
    return _stream_answer(request, user, chat)


def _stream_answer(request: Request, user: User, chat: uuid.UUID, first: dict | None = None) -> StreamingResponse:
    """The answer is made in the background, so it is saved even if the browser disconnects."""
    llm, portal = request.app.state.llm, request.app.state.portal
    events: asyncio.Queue = asyncio.Queue()

    async def work() -> None:
        try:
            async for event in agent.answer(llm, portal, user, chat):
                events.put_nowait(event)
        except Exception:
            log.exception("Turn failed")
            events.put_nowait({"type": "error", "retry": True,
                               "text": "Something went wrong on my side. Your message is saved. Please try again."})
        finally:
            events.put_nowait(None)
        try:
            await agent.summarise_if_long(llm, user, chat)
        except (AIBusy, QuotaReached):
            pass  # tried again after the next message

    async def lines():
        if first:
            yield f"data: {json.dumps(first)}\n\n"
        while True:
            try:
                event = await asyncio.wait_for(events.get(), 15)
            except TimeoutError:
                yield ": still working\n\n"
                continue
            if event is None:
                return
            yield f"data: {json.dumps(event)}\n\n"

    in_background(work())
    return StreamingResponse(lines(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class Rating(BaseModel):
    rating: Literal["happy", "neutral", "not_happy"]


@app.post("/api/messages/{message_id}/rating")
async def rate(message_id: int, body: Rating, user: User = Depends(current_user)) -> dict:
    """A user's own rating always replaces the AI's estimate."""
    done = await db.pool.fetchval(
        """insert into feedback (message_id, conversation_id, rating, source)
           select id, conversation_id, $3, 'human' from messages
           where id = $1 and user_id = $2 and role = 'assistant'
           on conflict (message_id) do update set rating = excluded.rating, source = 'human', created_at = now()
           returning message_id""", message_id, user.id, body.rating)
    if not done:
        raise HTTPException(404, "Message not found.")
    return {"rating": body.rating}


# ---- resume -----------------------------------------------------------------------------------


@app.post("/api/conversations/{conversation_id}/resume")
async def upload_resume(request: Request, file: UploadFile = File(), made_up: bool = Form(False),
                        chat: uuid.UUID = Depends(own_chat), user: User = Depends(current_user)) -> dict:
    await shield.check_resume(user, file.size or 0, made_up)
    data = await file.read()
    turn_id = uuid.uuid4()
    ctx = CallContext(user.id, chat, turn_id, user.role)
    try:
        profile, removed = await resume.read_resume(request.app.state.llm, file.filename or "", data, ctx)
    except resume.BadResume as e:
        raise HTTPException(422, str(e)) from None
    except QuotaReached:
        raise HTTPException(503, "Today's free AI limit is used up. Please try again tomorrow.") from None
    except AIBusy:
        raise HTTPException(503, "The AI service is busy. Please upload the file again in a minute.") from None
    # File names often contain a person's name, so only the type is kept.
    kind = (file.filename or "resume.pdf").rsplit(".", 1)[-1].lower()[:4]
    question = await _save_user_message(user, chat, f"📎 Resume ({kind})", answered=True)
    text = "I read your resume. Please check these details and correct anything that is wrong."
    row = await db.pool.fetchrow(
        """insert into messages (conversation_id, user_id, role, content, payload, turn_id)
           values ($1, $2, 'assistant', $3, $4, $5) returning id, created_at""",
        chat, user.id, text, {"resume": profile.model_dump(), "removed": removed}, turn_id)
    await db.pool.execute("update messages set turn_id = $2 where id = $1", question["id"], turn_id)
    await db.pool.execute("update conversations set insight_state = 'pending' where id = $1", chat)
    return {"messages": [question, {
        "id": row["id"], "role": "assistant", "content": text, "created_at": row["created_at"].isoformat(),
        "payload": {"resume": profile.model_dump(), "removed": removed},
        "usage": await agent.turn_usage(turn_id) if user.is_admin else None}]}


class ProfileEdit(BaseModel):
    skills: list[str] = Field(max_length=60)
    experience_years: float = Field(ge=0, le=60)
    experience: list[str] = Field(default=[], max_length=30)
    qualifications: list[str] = Field(default=[], max_length=20)
    target_roles: list[str] = Field(default=[], max_length=5)
    preferred_locations: list[str] = Field(default=[], max_length=10)
    work_mode: Literal["", "remote", "hybrid", "onsite"] = ""
    message_id: int = 0  # the resume card, so a reopened chat shows the corrected details


@app.put("/api/profile")
async def confirm_profile(body: ProfileEdit, user: User = Depends(current_user)) -> dict:
    clean = {k: [clean_message(x)[:200] for x in v if x.strip()] if isinstance(v, list) else v
             for k, v in body.model_dump(exclude={"message_id"}).items()}
    await resume.save_profile(user.id, resume.Profile(**clean), confirmed=True)
    await db.pool.execute(
        """update messages set payload = payload || $3
           where id = $1 and user_id = $2 and payload ? 'resume'""",
        body.message_id, user.id, {"resume": clean, "confirmed": True})
    return {"confirmed": True, "resume": clean}


@app.delete("/api/profile")
async def delete_profile(user: User = Depends(current_user)) -> dict:
    """Remove the saved profile, the resume cards, and the job cards that were scored with the resume."""
    await db.pool.execute("delete from profiles where user_id = $1", user.id)
    await db.pool.execute(
        "update messages set payload = null, content = 'You deleted your resume details.' "
        "where user_id = $1 and payload ? 'resume'", user.id)
    await db.pool.execute(
        "update messages set payload = payload - 'jobs' "
        "where user_id = $1 and payload->'jobs'->>'personal_score' = 'true'", user.id)
    return {"deleted": True}


# ---- admin -------------------------------------------------------------------------------------


@app.get("/api/admin/overview")
async def admin_overview(days: int = 7, _: User = Depends(admin_user)) -> dict:
    return await dashboard.overview(min(max(days, 1), 90))


@app.get("/api/admin/conversations")
async def admin_chats(days: int = 7, offset: int = 0, _: User = Depends(admin_user)) -> list[dict]:
    return await dashboard.conversations(min(max(days, 1), 90), max(offset, 0))


@app.get("/api/admin/conversations/{conversation_id}")
async def admin_chat(conversation_id: uuid.UUID, _: User = Depends(admin_user)) -> dict:
    found = await dashboard.conversation(conversation_id)
    if not found:
        raise HTTPException(404, "Chat not found.")
    return found


@app.post("/api/admin/insights")
async def admin_insights(request: Request, _: User = Depends(admin_user)) -> dict:
    """Study waiting chats now, without the 10 minute wait."""
    return await insight.run_waiting(request.app.state.llm, now=True)


@app.get("/api/admin/jobs-check")
async def jobs_check(request: Request, user: User = Depends(admin_user)) -> dict:
    """Shows whether the jobs portal answers and which inputs its tools take. Never shows the link."""
    if user.role != "admin":
        raise HTTPException(403, "Only the owner can run this check.")
    portal: JobsPortal = request.app.state.portal
    try:
        tools = await portal.describe()
        jobs = await portal.call("search_jobs_by_keyword", "AI Engineer")
        return {"ok": True, "tools": tools, "jobs_found": len(jobs), "first": jobs[:1]}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}
