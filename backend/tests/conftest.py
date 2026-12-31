import os
from pathlib import Path

os.environ.update({
    "APP_ENV": "local",
    "DATABASE_URL": os.getenv("TEST_DATABASE_URL", "postgresql://app:app@localhost/alumnx_test"),
    "KNOWLEDGE_DIR": str(Path(__file__).parent / "knowledge"),
    "ADMIN_EMAILS": "admin@example.test", "JUDGE_EMAILS": "judge@example.test",
    "AI_CALLS_PER_MINUTE": "1000", "GEMINI_API_KEY": "", "ALUMNX_MCP_URL": "", "TURNSTILE_SECRET_KEY": "",
})

import json  # noqa: E402

import httpx  # noqa: E402
import pytest_asyncio  # noqa: E402

from app import db, kb  # noqa: E402
from app.jobs import JobsPortal  # noqa: E402
from app.llm import Gemini  # noqa: E402
from app.main import app  # noqa: E402

from .fakes import FakeClient, extraction, fake_portal  # noqa: E402


class Api:
    """A small client: logs in, sends a chat message, and collects the streamed events."""

    def __init__(self, http, llm, portal_log) -> None:
        self.http, self.llm, self.portal_log = http, llm, portal_log
        self.headers: dict = {}

    async def login(self, email="user@example.test"):
        token = (await self.http.post("/api/local-login", json={"email": email})).json()["token"]
        self.headers = {"Authorization": f"Bearer {token}"}
        return self

    async def req(self, method, path, **kw):
        return await self.http.request(method, path, headers=self.headers, **kw)

    async def chat(self):
        return (await self.req("POST", "/api/conversations")).json()["id"]

    async def say(self, chat, text):
        reply = await self.req("POST", f"/api/conversations/{chat}/messages", json={"text": text})
        if reply.status_code != 200:
            return reply
        return [json.loads(line[6:]) for line in reply.text.splitlines() if line.startswith("data: ")]

    def script(self, *answers):
        """Set what the model says, in order. Extraction calls are answered by themselves."""
        queue = list(answers)

        def handler(contents, config, _):
            if config.response_schema:
                return extraction(contents, config)
            out = queue.pop(0)
            if isinstance(out, Exception):
                raise out
            return out(contents) if callable(out) else out
        self.llm.client = FakeClient(handler)
        return self.llm.client


@pytest_asyncio.fixture
async def api():
    await db.connect()
    await db.pool.execute("truncate users, conversations, messages, feedback, profiles, job_requirements, "
                          "ai_calls, daily_totals, kb_sections cascade")
    await kb.load()
    log: list = []
    app.state.llm = Gemini()
    app.state.portal = JobsPortal(fake_portal(log))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield await Api(http, app.state.llm, log).login()
    from app.main import _background
    for t in list(_background):
        await t
    await db.close()


def last(events):
    """The final saved reply of a turn."""
    assert events[-1]["type"] == "done", events
    return events[-1]["message"]
