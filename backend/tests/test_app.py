"""The whole app through its API, with a real PostgreSQL and stand-ins for Gemini and the portal."""
import asyncio
import uuid

import pytest
from google.genai import errors
from mcp.server.mcpserver import MCPServer

from app import db, insight, kb
from app.config import settings
from app.jobs import JobsPortal, JobsPortalDown, ToolNotAllowed, find_jobs, summary
from app.llm import CallContext
from app.resume import Profile

from .conftest import last
from .fakes import fake_portal
from .test_units import LONG, PORTAL_KEYWORD, PORTAL_RESUME, docx_bytes

FIND = ("find_jobs", {"keywords": ["AI Engineer"]})


async def upload(api, chat, made_up="true"):
    return await api.req("POST", f"/api/conversations/{chat}/resume", data={"made_up": made_up},
                         files={"file": ("priya.docx", docx_bytes(LONG))})


async def confirm(api, chat):
    profile = (await upload(api, chat)).json()["messages"][1]["payload"]["resume"]
    assert (await api.req("PUT", "/api/profile", json=profile)).status_code == 200


# ---- scope 1: knowledge base chat ---------------------------------------------------------


async def test_question_uses_one_call_and_shows_its_cost(api):
    await api.login("judge@example.test")
    client = api.script("The Alpha Course fee is ₹10,000.")
    reply = last(await api.say(await api.chat(), "What is the fee of Alpha Course?"))
    assert reply["content"] == "The Alpha Course fee is ₹10,000."
    assert len(client.calls) == 1
    assert "₹10,000" in client.calls[0][1][-1].parts[0].text  # the section was found before the call
    stage = reply["usage"]["stages"][0]
    assert (stage["stage"], stage["input"], stage["output"]) == ("write_answer", 100, 20)
    assert reply["usage"]["cost"] == pytest.approx((100 * 0.30 + 20 * 2.50) / 1e6)


async def test_wrong_fee_is_never_shown(api):
    api.script("Alpha Course costs ₹25,000.", "Alpha Course costs ₹10,000.")
    events = await api.say(await api.chat(), "Fee of Alpha Course?")
    assert last(events)["content"] == "Alpha Course costs ₹10,000."
    assert "25,000" not in str(events)


async def test_plain_not_covered_sentence_counts_as_not_covered(api):
    said = "The Knowledge Base does not cover the refund policy."
    client = api.script(said, said)
    reply = last(await api.say(await api.chat(), "What is the refund policy?"))
    assert "will not guess" in reply["content"] and "support@example.test" in reply["content"]
    assert len(client.calls) == 2


async def test_partly_covered_answer_is_kept(api):
    said = "The Alpha Course fee is ₹10,000, but the Knowledge Base does not cover EMI."
    client = api.script(said)
    assert last(await api.say(await api.chat(), "Alpha Course fee, and is there EMI?"))["content"] == said
    assert len(client.calls) == 1


async def test_not_covered_after_a_second_search(api):
    client = api.script("[NOT_COVERED]", "[NOT_COVERED]")
    reply = last(await api.say(await api.chat(), "Is there a hostel?"))
    assert "will not guess" in reply["content"] and "support@example.test" in reply["content"]
    assert len(client.calls) == 2
    await api.login("admin@example.test")
    seen = (await api.req("GET", "/api/admin/overview")).json()["unanswered"]
    assert seen[0]["question"] == "Is there a hostel?"


async def test_loop_stops_after_four_steps(api):
    search = ("search_knowledge_base", {"query": "x"})
    client = api.script(search, search, search, "[NOT_COVERED]")
    last(await api.say(await api.chat(), "Something odd"))
    assert len(client.calls) == 4 and client.calls[-1][2].tools is None


async def test_follow_up_keeps_context(api):
    client = api.script("Alpha Course teaches agents.", "Alpha Course starts on 5 February 2027.")
    chat = await api.chat()
    await api.say(chat, "Tell me about Alpha Course")
    last(await api.say(chat, "When does it start?"))
    sent = client.calls[1][1]
    assert sent[0].parts[0].text == "Tell me about Alpha Course"
    assert "5 February 2027" in sent[-1].parts[0].text


async def test_saved_answers_and_greetings_use_no_tokens(api):
    await api.login("judge@example.test")
    client = api.script()
    chat = await api.chat()
    for text in ("Hi!", "what courses do you offer", "Thank you"):
        assert last(await api.say(chat, text))["usage"]["input"] == 0
    assert client.calls == []


async def test_history_survives_and_is_private(api):
    api.script("Alpha Course teaches agents.")
    chat = await api.chat()
    await api.say(chat, "Tell me about Alpha Course")
    await api.login()  # a new session of the same user
    page = (await api.req("GET", f"/api/conversations/{chat}/messages")).json()
    assert [m["role"] for m in page["messages"]] == ["user", "assistant"]
    assert (await api.req("GET", "/api/conversations")).json()[0]["title"] == "Tell me about Alpha Course"
    await api.login("other@example.test")
    for method, path in (("GET", "messages"), ("POST", "retry")):
        assert (await api.req(method, f"/api/conversations/{chat}/{path}")).status_code == 404
    assert (await api.req("DELETE", f"/api/conversations/{chat}")).status_code == 404


async def test_long_chat_gets_a_summary(api):
    api.script(*["Alpha Course teaches agents."] * 12)
    chat = await api.chat()
    for i in range(12):
        await db.pool.execute("update messages set created_at = now() - interval '2 minutes'")
        last(await api.say(chat, f"Question number {i} about Alpha"))
    from app.main import _background
    await asyncio.gather(*_background)
    row = await db.pool.fetchrow("select summary, (select count(*) from messages) as n from conversations")
    assert row["summary"] and row["n"] == 24


async def test_customers_do_not_see_tokens_or_cost(api):
    api.script("Alpha Course teaches agents.")
    chat = await api.chat()
    assert last(await api.say(chat, "Tell me about Alpha Course"))["usage"] is None
    page = (await api.req("GET", f"/api/conversations/{chat}/messages")).json()
    assert page["usage"] is None and all(m["usage"] is None for m in page["messages"])
    assert (await upload(api, chat)).json()["messages"][1]["usage"] is None
    assert await db.pool.fetchval("select count(*) from ai_calls where input_tokens > 0") == 2  # still recorded


# ---- scope 2: resume and jobs ---------------------------------------------------------------


async def test_resume_to_scored_jobs(api):
    await api.login("judge@example.test")
    chat = await api.chat()
    api.script(FIND, "The AI Engineer role fits best. Docker is missing.")
    card = (await upload(api, chat)).json()["messages"][1]
    assert card["payload"]["resume"]["skills"] and card["usage"]["stages"][0]["stage"] == "read_resume"
    assert (await api.req("PUT", "/api/profile", json=card["payload"]["resume"])).status_code == 200

    reply = last(await api.say(chat, "Find jobs for me"))
    jobs = reply["payload"]["jobs"]
    best = jobs["jobs"][0]
    assert best["title"] == "AI Engineer" and best["link"] == "https://jobs.example.test/1?ref=portal"
    assert best["match"]["parts"] == {"skills": 40, "experience": 25, "preferences": 15}
    assert best["match"]["learn"] == [{"skill": "Docker", "course": "Alpha Course", "week": "Week 3"}]
    assert jobs["hidden"] == [{"title": "Lead Architect", "reason": "needs 8+ years of experience"}]
    assert {kind for kind, _ in api.portal_log} == {"resume", "keyword"}
    assert [s["stage"] for s in reply["usage"]["stages"]] == ["choose_tool", "job_requirements", "write_answer"]


async def test_job_posts_are_read_only_once(api):
    await api.login("judge@example.test")
    chat = await api.chat()
    api.script(FIND, "Good fit.", FIND, "Good fit.")
    await confirm(api, chat)
    await api.say(chat, "Find jobs")
    second = last(await api.say(chat, "Find jobs again please"))
    assert "job_requirements" not in [s["stage"] for s in second["usage"]["stages"]]


async def test_job_title_only_gives_no_personal_score(api):
    api.script(FIND, "Here are the jobs.")
    jobs = last(await api.say(await api.chat(), "AI engineer jobs"))["payload"]["jobs"]
    assert jobs["personal_score"] is False and "match" not in jobs["jobs"][0]
    assert {kind for kind, _ in api.portal_log} == {"keyword"}


async def test_real_portal_format_needs_no_ai_to_read_posts(api):
    from app.main import app
    server = MCPServer("text portal")

    @server.tool()
    def search_jobs_by_keyword(keyword: str, topN: float = 10) -> str:
        return PORTAL_KEYWORD

    @server.tool()
    def search_jobs_by_resume(resumeText: str, topN: float = 10) -> str:
        return PORTAL_RESUME

    app.state.portal = JobsPortal(server)
    await api.login("judge@example.test")
    chat = await api.chat()
    find = ("find_jobs", {"keywords": ["AI"], "locations": ["Hyderabad"]})
    api.script(FIND, "Good fit.", find, "None for you there.")
    await confirm(api, chat)
    reply = last(await api.say(chat, "Find jobs"))
    jobs = reply["payload"]["jobs"]
    assert [j["company"] for j in jobs["jobs"]] == ["Example Labs"]
    assert jobs["jobs"][0]["match"]["have"] == ["Python"]
    assert jobs["hidden"] == [{"title": "AI Agent Engineer", "reason": "needs 5+ years of experience"}]
    assert "job_requirements" not in [s["stage"] for s in reply["usage"]["stages"]]


async def test_only_the_asked_place_is_shown(api):
    api.script(("find_jobs", {"keywords": ["AI Data Lead"], "locations": ["Hyderabad"]}), "One in Hyderabad.",
               ("find_jobs", {"keywords": ["AI Data Lead"], "locations": ["Chennai"]}), "None in Chennai.")
    chat = await api.chat()
    jobs = last(await api.say(chat, "jobs in Hyderabad"))["payload"]["jobs"]["jobs"]
    assert [j["location"] for j in jobs] == ["Hyderabad"]
    jobs = last(await api.say(chat, "jobs in Chennai"))["payload"]["jobs"]["jobs"]
    assert len(jobs) == 3
    told = api.llm.client.calls[-1][1][-1].parts[0].function_response.response
    assert told["none_fit_the_place_or_mode"] is True


async def test_remote_means_confirmed_remote_and_strangers_get_no_job(api):
    api.script()
    portal = JobsPortal(fake_portal(jobs=[
        {"title": "AI Engineer", "url": "https://a.test/1", "location": "Pune"},
        {"title": "Data Engineer", "url": "https://a.test/2", "location": "India", "mode": "remote"}]))
    ctx = CallContext()
    found = await find_jobs(api.llm, portal, None, ["Engineer"], ctx, work_mode="remote")
    assert [j["title"] for j in found["jobs"]] == ["Data Engineer"]
    chef = Profile(skills=["Cooking"], experience_years=1, target_roles=["Chef"])
    found = await find_jobs(api.llm, portal, chef, [], ctx)
    assert found["jobs"] == [] and len(found["hidden"]) == 2


@pytest.mark.parametrize("said", [
    ["[NOT_COVERED]"], ["The Knowledge Base does not mention this."], ["It pays ₹99,000."] * 3])
async def test_found_jobs_never_get_a_not_covered_reply(api, said):
    chat = await api.chat()
    api.script(FIND, *said)
    await confirm(api, chat)
    reply = last(await api.say(chat, "Find jobs for me"))
    assert reply["content"].startswith("*AI Engineer* at Test One fits you best, with a score of 80 out of 100.")
    assert "- You can learn Docker in the Alpha Course, Week 3" in reply["content"]


async def test_scores_and_years_may_be_said(api):
    chat = await api.chat()
    said = "The AI Engineer job is an 80% match. You have 1 year of experience."
    api.script(FIND, said)
    await confirm(api, chat)
    assert last(await api.say(chat, "Find jobs for me"))["content"] == said


async def test_what_if_i_learn_docker(api):
    chat = await api.chat()
    api.script(("find_jobs", {"skills_to_learn": ["Docker"]}), "Docker helps.")
    await confirm(api, chat)
    best = last(await api.say(chat, "What if I learn Docker?"))["payload"]["jobs"]["jobs"][0]["match"]
    assert (best["score"], best["score_if_learned"]) == (80, 100)


async def test_what_the_ai_sees_about_jobs(api):
    seen = []

    def look(contents):
        seen.append(contents[-1].parts[0].function_response.response)
        return "Here are your jobs."
    chat = await api.chat()
    api.script(("find_jobs", {"locations": ["Pune"]}), look,
               ("find_jobs", {"skills_to_learn": ["Docker"]}), look)
    await confirm(api, chat)
    # The button under the resume uses the confirmed details, not a place from an earlier search.
    await api.say(chat, "Find jobs that fit my resume")
    await api.say(chat, "What if I learn Docker?")
    assert "asked_for" not in seen[0]
    job = seen[1]["jobs"][0]
    assert "link" not in job and job["match"]["learned_covers"] == ["Docker"]
    assert job["match"]["taught_by_alumnx"] == {"Docker": "Alpha Course, Week 3"}
    assert job["match"]["no_course_mentioned"] == []


async def test_an_invented_job_link_is_removed(api):
    chat = await api.chat()
    api.script(FIND, "*AI Engineer* at Test One (https://alumnx.com/jobs/abc123) fits you. "
                     "See [link](https://alumnx.com/jobs/zzz).")
    await confirm(api, chat)
    events = await api.say(chat, "Find jobs for me")
    assert last(events)["content"] == "*AI Engineer* at Test One fits you. See."
    assert "abc123" not in str([e for e in events if e["type"] in ("text", "replace")])


async def test_a_message_sent_during_a_search_joins_the_same_reply(api):
    chat = await api.chat()
    user = await db.pool.fetchval("select user_id from conversations where id = $1", uuid.UUID(chat))
    seen = []

    async def write(text):
        await db.pool.execute("insert into messages (conversation_id, user_id, role, content) "
                              "values ($1, $2, 'user', $3)", uuid.UUID(chat), user, text)

    def look(contents):
        seen.append(contents)
        return "Two jobs. *Alpha Course* costs ₹10,000."

    from app.main import app
    portal = app.state.portal

    class Slow:
        async def call(self, *a):
            await write(extra)
            return await portal.call(*a)
    app.state.portal = Slow()
    extra = "And what is the fee of Alpha Course?"
    api.script(FIND, look)
    reply = last(await api.say(chat, "AI engineer jobs"))
    assert extra in seen[0][-1].parts[0].text and "₹10,000" in reply["content"]
    assert not await db.pool.fetchval("select count(*) from messages where role = 'user' and not answered")

    extra = "no stop"
    api.script(FIND)
    reply = last(await api.say(chat, "More AI engineer jobs"))
    assert reply["content"].startswith("Okay") and not reply["payload"]


async def test_a_late_message_sees_the_reply_before_it(api):
    chat, seen = await api.chat(), []
    user = await db.pool.fetchval("select user_id from conversations where id = $1", uuid.UUID(chat))

    def first(_):
        return "Alpha Course teaches agents."

    def look(contents):
        seen.append(contents)
        return "Sure."
    api.script(first, look)
    await api.say(chat, "What is taught in Alpha Course?")
    # The second message was written before the first reply was saved, so its id is smaller.
    await db.pool.execute("insert into messages (id, conversation_id, user_id, role, content) overriding system value "
                          "values (0, $1, $2, 'user', 'Tell me more')", uuid.UUID(chat), user)
    await api.req("POST", f"/api/conversations/{chat}/retry", json={})
    assert [c.parts[0].text for c in seen[0]][1] == "Alpha Course teaches agents."


async def test_no_stop_is_not_a_new_search(api):
    client = api.script()
    reply = last(await api.say(await api.chat(), "no stop"))
    assert reply["content"].startswith("Okay") and not client.calls


async def test_resume_places_are_searched_but_hide_nothing(api):
    asked = []

    class Portal:
        async def call(self, tool, text, top):
            asked.append((text, top))
            return []
    me = Profile(skills=["Python"], experience_years=1, target_roles=["AI Engineer", "Data Engineer"],
                 preferred_locations=["Hyderabad", "India"])
    ctx = CallContext(uuid.uuid4())
    found = await find_jobs(api.llm, Portal(), me, [], ctx)
    assert asked[1:] == [("AI Engineer", 50), ("Hyderabad", 50)] and "asked_for" not in found


async def test_test_scripts_stay_out_of_the_dashboard(api):
    chat = await api.chat()
    await api.login("judge@example.test")
    api.script("Hello.")
    await api.say(chat, "Tell me something")
    before = (await api.req("GET", "/api/admin/overview")).json()
    await db.pool.execute("insert into ai_calls (user_id, stage, model, input_tokens) "
                          "values (gen_random_uuid(), 'write_answer', 'm', 500)")
    after = (await api.req("GET", "/api/admin/overview")).json()
    assert after["usage"] == before["usage"] and after["trend"] == before["trend"]
    assert after["quota"]["used"] == before["quota"]["used"] + 1


async def test_portal_down_is_not_no_jobs(api):
    from app.main import app
    app.state.portal = JobsPortal("http://127.0.0.1:9/mcp/secret-link")
    api.script(FIND, "I cannot reach the jobs portal, please try again.")
    reply = last(await api.say(await api.chat(), "AI engineer jobs"))
    assert reply["payload"] == {"jobs_error": True} and "secret-link" not in str(reply)


async def test_post_job_is_blocked():
    log: list = []
    with pytest.raises(ToolNotAllowed):
        await JobsPortal(fake_portal(log)).call("post_job", "x")
    assert log == []


async def test_resume_needs_the_made_up_tick(api):
    api.script()
    assert (await upload(api, await api.chat(), made_up="false")).status_code == 429


async def test_the_ai_never_sees_contact_details(api):
    client = api.script()
    text = "Priya Test\npriya@example.test\n+91 98765 43210\n" + LONG
    await api.req("POST", f"/api/conversations/{await api.chat()}/resume", data={"made_up": "true"},
                  files={"file": ("r.docx", docx_bytes(text))})
    sent = client.calls[0][1][0].parts[0].text
    assert "Priya" not in sent and "98765" not in sent and "two years" in sent


# ---- scope 3: feedback, sentiment, dashboard ---------------------------------------------------


async def test_human_rating_beats_ai(api):
    api.script("Alpha Course teaches agents.", "Beta Course teaches data.")
    chat = await api.chat()
    first = last(await api.say(chat, "What is Alpha Course?"))
    second = last(await api.say(chat, "What is Beta Course?"))
    await api.req("POST", f"/api/messages/{first['id']}/rating", json={"rating": "happy"})
    assert await insight.run_waiting(api.llm) == {"done": 0, "failed": 0}  # not quiet for 10 minutes yet
    await db.pool.execute("update conversations set last_message_at = now() - interval '11 minutes'")
    assert (await insight.run_waiting(api.llm))["done"] == 1
    rows = {r["message_id"]: (r["rating"], r["source"]) for r in await db.pool.fetch("select * from feedback")}
    assert rows == {first["id"]: ("happy", "human"), second["id"]: ("neutral", "ai")}
    # The user changes their mind about an AI-judged reply.
    await api.req("POST", f"/api/messages/{second['id']}/rating", json={"rating": "not_happy"})
    row = await db.pool.fetchrow("select rating, source from feedback where message_id = $1", second["id"])
    assert tuple(row) == ("not_happy", "human")


async def test_reopened_chat_studies_only_new_messages(api):
    client = api.script("Alpha Course teaches agents.", "Beta Course teaches data.")
    chat = await api.chat()
    await api.say(chat, "What is Alpha Course?")
    await insight.run_waiting(api.llm, now=True)
    await api.say(chat, "What is Beta Course?")
    await insight.run_waiting(api.llm, now=True)
    text = client.calls[-1][1][0].parts[0].text
    assert "Earlier result: neutral" in text and "What is Alpha" not in text and "What is Beta" in text


async def test_dashboard_numbers(api):
    api.script("Alpha Course costs ₹10,000.")
    chat = await api.chat()
    reply = last(await api.say(chat, "What is the fee of Alpha Course?"))
    await api.req("POST", f"/api/messages/{reply['id']}/rating", json={"rating": "happy"})
    assert (await api.req("GET", "/api/admin/overview")).status_code == 403
    await api.login("judge@example.test")
    await api.req("POST", "/api/admin/insights")
    data = (await api.req("GET", "/api/admin/overview")).json()
    assert (data["conversations"], data["queries"]) == (1, 1)
    assert data["categories"] == [{"label": "Fees & Payment", "n": 1}]
    assert data["feedback"] == [{"source": "human", "rating": "happy", "n": 1}]
    assert {s["stage"] for s in data["stages"]} == {"write_answer", "insight"}
    assert data["usage"]["paid"] == 0 and data["usage"]["cost"] > 0 and len(data["trend"]) == 7
    row = (await api.req("GET", "/api/admin/conversations")).json()[0]
    assert (row["queries"], row["human"], row["human_rating"]) == (1, 1, "happy")
    detail = (await api.req("GET", f"/api/admin/conversations/{chat}")).json()
    assert len(detail["messages"]) == 2 and len(detail["calls"]) == 2


# ---- shield, queue and failures ------------------------------------------------------------------


async def test_repeated_and_fast_messages_are_blocked_without_ai(api):
    client = api.script(*["Alpha Course teaches agents."] * 10)
    chat = await api.chat()
    codes = [r if isinstance(r, list) else r.json()["reason"]
             for r in [await api.say(chat, "Tell me about Alpha") for _ in range(5)]]
    assert codes[3:] == ["repeat", "repeat"] and len(client.calls) == 3
    replies = [await api.say(chat, f"Alpha question {i}") for i in range(6)]
    assert replies[-1].json()["reason"] == "too fast"
    await api.login("admin@example.test")
    blocked = (await api.req("GET", "/api/admin/overview")).json()["blocked"]
    assert blocked == [{"label": "repeat", "n": 2}, {"label": "too fast", "n": 1}]


async def test_messages_sent_together_become_one_turn(api):
    slow = asyncio.Event()
    client = api.script("Alpha Course teaches agents.", "Beta Course teaches data.")
    real = client.generate_content_stream

    async def wait_first(**kw):
        if not client.calls:
            await slow.wait()
        return await real(**kw)
    client.generate_content_stream = wait_first
    chat = await api.chat()
    first = asyncio.create_task(api.say(chat, "Tell me about Alpha"))
    await asyncio.sleep(0.2)
    others = [asyncio.create_task(api.say(chat, t)) for t in ("and Beta?", "is it online?")]
    await asyncio.sleep(0.2)
    slow.set()
    results = await asyncio.gather(first, *others)
    assert len(client.calls) == 2
    assert sorted(r[-1]["type"] for r in results) == ["done", "done", "joined"]


async def test_busy_ai_is_retried_then_explained(api):
    busy = errors.ServerError(503, {"error": {"message": "busy"}})
    api.script(busy, "Alpha Course teaches agents.")
    chat = await api.chat()
    last(await api.say(chat, "Tell me about Alpha"))
    assert await db.pool.fetchval("select retries from ai_calls") == 1
    api.script(busy, busy, "Beta Course teaches data.")
    failed = await api.say(chat, "Tell me about Beta")
    assert failed[-1] == {"type": "error", "retry": True, "text": failed[-1]["text"]}
    again = await api.req("POST", f"/api/conversations/{chat}/retry")
    assert "Beta Course teaches data." in again.text


async def test_quota_keeps_a_share_for_judges(api):
    limit = settings.ai_calls_per_day * 80 // 100
    await db.pool.execute("insert into ai_calls (stage, model) select 'x', 'y' from generate_series(1, $1)", limit)
    api.script("Alpha Course teaches agents.")
    events = await api.say(await api.chat(), "Tell me about Alpha")
    assert events[-1]["type"] == "error" and "limit" in events[-1]["text"]
    await api.login("judge@example.test")
    last(await api.say(await api.chat(), "Tell me about Alpha"))


async def test_login_is_required(api):
    api.headers = {}
    for path in ("/api/me", "/api/conversations", "/api/admin/overview"):
        assert (await api.req("GET", path)).status_code == 401


async def test_loading_the_document_twice_changes_nothing(api):
    before = await db.pool.fetchval("select count(*) from kb_sections")
    assert await kb.load() == before == await db.pool.fetchval("select count(*) from kb_sections")


# ---- mistakes found in the team review -----------------------------------------------------------


async def test_repeated_wrong_fees_show_the_line_of_the_document(api):
    api.script(*["Alpha Course costs ₹25,000."] * 4)
    events = await api.say(await api.chat(), "Alpha Course costs 25,000 rupees, right?")
    reply = last(events)["content"]
    assert "₹10,000" in reply and "Alpha Course" in reply and "25,000" not in str(events[1:])
    assert not await db.pool.fetchval("select bool_or(not_covered) from messages")


async def test_a_new_upload_keeps_the_confirmed_resume(api):
    chat, seen = await api.chat(), []
    api.script()
    card = (await upload(api, chat)).json()["messages"][1]
    edited = card["payload"]["resume"] | {"skills": ["Python", "Rust"], "message_id": card["id"]}
    assert (await api.req("PUT", "/api/profile", json=edited)).json()["resume"]["skills"] == ["Python", "Rust"]
    page = (await api.req("GET", f"/api/conversations/{chat}/messages")).json()["messages"]
    assert page[1]["payload"]["resume"]["skills"] == ["Python", "Rust"] and page[1]["payload"]["confirmed"]

    await upload(api, chat)
    row = await db.pool.fetchrow("select profile, confirmed from profiles")
    assert row["confirmed"] and row["profile"]["skills"] == ["Python", "Rust"]

    def look(contents):
        seen.append(contents[-1].parts[0].text)
        return "Please confirm the new resume."
    api.script(look)
    await api.say(chat, "Which resume do you use?")
    assert "newer resume" in seen[0] and "Rust" in seen[0]


async def test_nobody_can_confirm_or_change_the_card_of_another_user(api):
    chat = await api.chat()
    api.script()
    card = (await upload(api, chat)).json()["messages"][1]
    await api.login("other@example.test")
    await api.req("PUT", "/api/profile", json=card["payload"]["resume"] | {"message_id": card["id"]})
    await api.req("DELETE", "/api/profile")
    payload = await db.pool.fetchval("select payload from messages where id = $1", card["id"])
    assert payload["resume"] and "confirmed" not in payload


async def test_resume_details_can_be_deleted(api):
    chat = await api.chat()
    api.script(FIND, "Good fit.")
    await confirm(api, chat)
    assert last(await api.say(chat, "Find jobs for me"))["payload"]["jobs"]["personal_score"]
    await api.req("DELETE", "/api/profile")
    page = (await api.req("GET", f"/api/conversations/{chat}/messages")).json()["messages"]
    assert page[1]["payload"] is None and "jobs" not in page[3]["payload"] and "Machine Learning" not in str(page)
    assert await db.pool.fetchval("select count(*) from profiles") == 0


async def test_a_second_search_without_jobs_removes_the_first_cards(api):
    api.script(FIND, ("find_jobs", {"keywords": ["Chef"]}), "I found no chef job.")
    assert not last(await api.say(await api.chat(), "AI jobs, or chef jobs"))["payload"]


async def test_a_job_link_typed_by_the_user_is_not_repeated(api):
    api.script("You can apply at https://alumnx.com/jobs/fake99 today.")
    events = await api.say(await api.chat(), "Is https://alumnx.com/jobs/fake99 a good job?")
    assert "fake99" not in str(events[1:])


async def test_inner_talk_and_claims_about_other_courses_are_removed(api):
    api.script("The user states something wrong about Alumnx, so let's correct it. Alpha Course costs ₹10,000.\n"
               "The Knowledge Base does not mention fees for any other course.")
    events = await api.say(await api.chat(), "Alpha Course costs ₹9,000, right?")
    assert last(events)["content"] == "Alpha Course costs ₹10,000."
    assert "The user" not in str(events) and "other course" not in str(events)


class HalfPortal:
    """The resume search fails; the keyword search finds what it is given."""
    def __init__(self, found):
        self.found = found

    async def call(self, tool, *_):
        if tool == "search_jobs_by_resume":
            raise JobsPortalDown
        return self.found


async def test_a_failed_search_is_not_no_jobs(api):
    me = Profile(skills=["Python"], experience_years=1, target_roles=["AI Engineer"])
    with pytest.raises(JobsPortalDown):
        await find_jobs(api.llm, HalfPortal([]), me, [], CallContext())


def test_what_if_text_names_the_true_best_job():
    result = {"what_if": {"skills": ["Docker"], "best_now": {"title": "Data Analyst", "score": 85}}, "jobs": [
        {"title": "AI Engineer", "company": "", "match": {"score": 50, "score_if_learned": 70}}]}
    text = summary(result)
    assert "*AI Engineer* goes from 50 to 70" in text and "*Data Analyst*, with a score of 85" in text


async def test_analyse_now_may_use_the_calls_kept_for_judges(api):
    chat = await api.chat()
    api.script("Alpha Course teaches agents.")
    await api.say(chat, "What is Alpha Course?")
    await db.pool.execute("insert into ai_calls (stage, model) select 'x', 'm' from generate_series(1, $1)",
                          settings.ai_calls_per_day * 80 // 100)
    assert (await insight.run_waiting(api.llm, now=True))["done"] == 1


async def test_one_user_cannot_use_the_whole_day(api):
    chat = await api.chat()
    user = await db.pool.fetchval("select user_id from conversations")
    await db.pool.execute("insert into ai_calls (user_id, stage, model) "
                          "select $1, 'x', 'm' from generate_series(1, $2)", user, settings.ai_calls_per_user)
    api.script("Alpha Course teaches agents.")
    assert (await api.say(chat, "What is Alpha Course?"))[-1]["type"] == "error"
    # The older message still waits, but a ready question is answered.
    assert "Alpha" in last(await api.say(chat, "what courses do you offer"))["content"]
    assert await db.pool.fetchval("select count(*) from messages where role = 'user' and not answered") == 1
    await api.login("other@example.test")
    last(await api.say(await api.chat(), "What is Alpha Course?"))
