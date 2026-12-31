"""Load test for run_local.py: python -m tests.load
Gemini is a stand-in there, so this measures our server and database, not Gemini's speed."""
import asyncio
import statistics
import time
import uuid

import httpx

URL = "http://localhost:8000"


async def one_user(http: httpx.AsyncClient, times: list, errors: list) -> None:
    token = (await http.post("/api/local-login", json={"email": f"{uuid.uuid4()}@example.test"})).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    chat = (await http.post("/api/conversations", headers=headers)).json()["id"]
    questions = ("Tell me about Alpha", "Tell me about Beta", "Alpha again", "AI Engineer jobs", "Is Beta online?")
    for text in questions:
        started = time.perf_counter()
        reply = await http.post(f"/api/conversations/{chat}/messages", headers=headers, json={"text": text})
        times.append(time.perf_counter() - started)
        if '"type": "done"' not in reply.text:
            errors.append(reply.text[:200])


async def main() -> None:
    print("users  replies  errors  median  slowest")
    async with httpx.AsyncClient(base_url=URL, timeout=60) as http:
        for users in (1, 3, 5, 10):
            times, errors = [], []
            await asyncio.gather(*(one_user(http, times, errors) for _ in range(users)))
            middle, slowest = statistics.median(times), max(times)
            print(f"{users:5}  {len(times):7}  {len(errors):6}  {middle:5.2f}s  {slowest:5.2f}s", *errors[:1])


asyncio.run(main())
