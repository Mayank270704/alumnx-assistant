"""Stand-ins for Gemini and the jobs portal. Used by tests and by run_local.py, never in production."""
import json
import re

from google.genai import types
from mcp.server.mcpserver import MCPServer


def chunk(text: str = "", call: tuple | None = None, tokens=(100, 20)) -> types.GenerateContentResponse:
    part = types.Part(function_call=types.FunctionCall(name=call[0], args=call[1])) if call else types.Part(text=text)
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=tokens[0], candidates_token_count=tokens[1]))


class FakeClient:
    """handler(contents, config, number_of_calls) returns text, a (tool, args) tuple, or raises."""

    def __init__(self, handler) -> None:
        self.handler, self.calls = handler, []
        self.aio = self.models = self

    async def generate_content_stream(self, model, contents, config):
        self.calls.append((model, contents, config))
        out = self.handler(contents, config, len(self.calls))

        async def chunks():
            if isinstance(out, tuple):
                yield chunk(call=out)
            else:
                for i in range(0, len(out), 25):
                    yield chunk(out[i:i + 25])
        return chunks()


JOBS = [
    {"id": "1", "title": "AI Engineer", "company": "Test One", "location": "Remote",
     "url": "https://jobs.example.test/1?ref=portal", "description": "Python, SQL and Docker needed. 1+ years."},
    {"id": "2", "title": "Data Analyst", "company": "Test Two", "location": "Hyderabad",
     "url": "https://jobs.example.test/2", "description": "Excel, SQL and Power BI. Freshers welcome."},
    {"id": "3", "title": "Lead Architect", "company": "Test Three", "location": "Pune",
     "url": "https://jobs.example.test/3", "description": "Python and Kubernetes. 8+ years."},
]
NEEDS = {"AI Engineer": (["Python", "SQL", "Docker"], 1), "Data Analyst": (["Excel", "SQL", "Power BI"], 0),
         "Lead Architect": (["Python", "Kubernetes"], 8)}


def fake_portal(log: list | None = None, jobs=JOBS) -> MCPServer:
    server = MCPServer("fake jobs")
    log = log if log is not None else []

    @server.tool()
    def search_jobs_by_keyword(keyword: str) -> str:
        log.append(("keyword", keyword))
        words = keyword.lower().split()
        return json.dumps({"jobs": [j for j in jobs if any(w in j["title"].lower() for w in words)]})

    @server.tool()
    def search_jobs_by_resume(resume_text: str) -> str:
        log.append(("resume", resume_text))
        return json.dumps({"jobs": jobs})

    @server.tool()
    def post_job(title: str) -> str:
        log.append(("post_job", title))
        return "posted"

    return server


PROFILE = {"skills": ["Python", "SQL", "Machine Learning"], "experience_years": 1,
           "experience": ["AI intern at Test Lab, 12 months"], "qualifications": ["B.Tech Computer Science"],
           "target_roles": ["AI Engineer"], "preferred_locations": [], "work_mode": "remote"}


def extraction(contents, config) -> str:
    """Believable structured output for each kind of extraction."""
    text = contents[0].parts[0].text
    shape = config.response_schema.__name__
    if shape == "Profile":
        return json.dumps(PROFILE)
    if shape == "RequirementList":
        found = re.findall(r'<job number="(\d+)">\nTitle: (.*)', text)
        return json.dumps({"jobs": [
            {"number": int(n), "required_skills": NEEDS.get(t, ([], 0))[0], "min_years": NEEDS.get(t, ([], 0))[1]}
            for n, t in found]})
    if shape == "ChatInsight":
        rows = re.findall(r"^\[(\d+)\] (user|assistant): (.*)$", text, re.M)
        kinds = [("job|resume", "Jobs & Resume"), ("fee|cost", "Fees & Payment"), ("start|when", "Cohorts & Dates"),
                 ("found", "Company & Founders"), ("course", "Programs & Courses")]
        return json.dumps({
            "questions": [{"message": int(n), "category": next(
                (c for k, c in kinds if re.search(k, t, re.I)), "Other")} for n, r, t in rows if r == "user"],
            "replies": [{"message": int(n), "rating": "not_happy" if "could not find" in t else "neutral"}
                        for n, r, t in rows if r == "assistant"],
            "overall": "neutral", "reason": "The user asked questions and gave no clear sign."})
    return json.dumps({"summary": "The user asked about courses."})
