"""Run the app on this computer without any key: python -m tests.run_local
Gemini and the jobs portal are replaced by simple stand-ins, and the Knowledge Base is made up."""
# ruff: noqa: I001  (the settings must load before the app)
import re

import uvicorn

from . import conftest  # noqa: F401
from app.jobs import JobsPortal
from app.llm import Gemini
from app.main import app
from .fakes import FakeClient, extraction, fake_portal



def handler(contents, config, _):
    if config.response_schema:
        return extraction(contents, config)
    parts = contents[-1].parts
    if parts[0].function_response:
        return "*AI Engineer* fits you best.\n- You already know Python and SQL.\n- Docker is missing."
    text = next(c.parts[0].text for c in reversed(contents) if "User message:\n" in (c.parts[0].text or ""))
    question = text.rsplit("User message:\n", 1)[-1]
    if m := re.search(r"what if i learn (.+?)\?", question, re.I):
        return "find_jobs", {"skills_to_learn": [m[1]]}
    if re.search(r"\bjobs?\b", question, re.I):
        return "find_jobs", {"keywords": ["AI Engineer"]}
    for course in ("Alpha", "Beta"):
        if course.lower() in question.lower():
            found = re.search(rf"^{course} Course teaches.*$", text, re.M)
            return found[0] if found else "[NOT_COVERED]"
    return "[NOT_COVERED]"


if __name__ == "__main__":
    app.state.llm, app.state.portal = Gemini(), JobsPortal(fake_portal())
    app.state.llm.client = FakeClient(handler)
    uvicorn.run(app, port=8000)
