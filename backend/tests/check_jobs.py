"""Search the real Alumnx Jobs portal: python -m tests.check_jobs
Needs ALUMNX_MCP_URL in backend/.env. Only the two search tools are used, never post_job.
Writes jobs-check.md, with the private link removed. The resume below is made up."""
import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit

from mcp import Client

from app.config import settings
from app.jobs import ALLOWED_TOOLS, KEYWORD_TOOL, RESUME_TOOL, _arguments, parse_jobs

RESUME = """Aarav Example, made-up test candidate. Python developer with 1 year of experience.
Skills: Python, SQL, FastAPI, Docker, Git, machine learning, prompt engineering.
Experience: Junior Python Developer, Example Labs, 2025 to 2026. Built REST APIs and a RAG chatbot.
Education: B.Tech in Computer Science, 2025."""


def hide(text: str, link: str) -> str:
    """Remove the private link, and its secret part alone, from anything written down."""
    secrets = [link, *(p for p in urlsplit(link).path.split("/") if len(p) >= 6), urlsplit(link).query]
    for secret in filter(None, secrets):
        text = text.replace(secret, "[hidden]")
    return text


async def check(target, link: str) -> str:
    out = []
    async with asyncio.timeout(90), Client(target) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        out.append(f"Tools: {', '.join(sorted(tools))}")
        for name in sorted(ALLOWED_TOOLS & tools.keys()):
            out.append(f"\n## {name}: input\n\n{json.dumps(tools[name].input_schema, indent=1)}")
        for name, text in ((KEYWORD_TOOL, "Python"), (RESUME_TOOL, RESUME)):
            if name not in tools:
                out.append(f"\n## {name}: MISSING")
                continue
            result = await client.call_tool(name, _arguments(tools[name].input_schema, text, 20))
            texts = [c.text for c in result.content if getattr(c, "text", None)]
            jobs = [] if result.is_error else parse_jobs(result.structured_content, texts)
            out.append(f"\n## {name}: error={result.is_error}, jobs read by our app={len(jobs)}")
            out.append(json.dumps(jobs[:3], indent=1, ensure_ascii=False))
            out.append("\nRaw reply (first part):\n")
            out.append("\n".join(texts)[:5000])
            if result.structured_content:
                out.append("\nStructured (first part):\n")
                out.append(json.dumps(result.structured_content, ensure_ascii=False)[:3000])
    return hide("\n".join(out), link)


async def main() -> None:
    if not settings.mcp_url:
        print("ALUMNX_MCP_URL is empty in backend/.env")
        return
    try:
        report = await check(settings.mcp_url, settings.mcp_url)
    except Exception as e:
        # The error text can contain the private link, so only its type is shown.
        inner = e
        while isinstance(inner, BaseExceptionGroup):
            inner = inner.exceptions[0]
        status = getattr(getattr(inner, "response", None), "status_code", "")
        print(f"The portal did not answer: {type(inner).__name__} {status}")
        return
    Path("jobs-check.md").write_text(report, encoding="utf-8")
    print("\n".join(line for line in report.splitlines() if line.startswith(("Tools:", "## "))))
    print("Saved to jobs-check.md")


if __name__ == "__main__":
    asyncio.run(main())
