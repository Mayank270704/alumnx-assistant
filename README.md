# Alumnx AI Labs Assistant

A WhatsApp-style web assistant for Alumnx AI Labs. It does three jobs in one chat:

1. **Answers** questions about Alumnx, only from the official Knowledge Base. If something is not there, it says so.
2. **Finds jobs** on the Alumnx Jobs portal through MCP. It reads a PDF or Word resume, scores each job out of 100,
   and shows which Alumnx course week teaches a missing skill.
3. **Shows the team** what people ask, how they feel, and what each answer costs, on an admin dashboard.

## For evaluators

Please log in with the **test login** from the submission form, not with Google. A Google account is a normal customer:
it can chat and find jobs. The test login also shows the tokens and cost of each reply, and opens the dashboard.

## How it works

```
React chat -> FastAPI -> Traffic shield -> Agent (at most 4 steps) -> reply + tokens + rating buttons
                                             |- search_knowledge_base  PostgreSQL text search, no AI call
                                             |- read_resume            PDF, DOCX, DOC
                                             '- find_jobs              Alumnx Jobs MCP, scored in code
After 10 quiet minutes: one AI call per chat -> question types + sentiment -> dashboard
```

| File in `backend/app` | What it does |
|---|---|
| `main.py` | The web API |
| `shield.py` | Stops spam, repeats and very fast senders before any AI call |
| `agent.py` | The agent loop, the prompt and the three tools |
| `kb.py` | Loads and searches the Knowledge Base |
| `facts.py` | Checks each fee, date and duration against the right course before it is shown |
| `jobs.py` | MCP search, duplicates, must-haves, and the score |
| `resume.py`, `privacy.py` | Reads a resume and removes personal details |
| `insight.py` | Judges sentiment and question types after a chat goes quiet |
| `llm.py` | The only file that calls Gemini: queue, retry, tokens and cost |

## Why these choices

- **One agent and a short loop, no framework.** Three tools do not need more, and four steps limit the cost.
- **PostgreSQL text search, no vector database.** The document is short. A search costs no tokens.
- **Scores come from code, not from the AI.** Skills 60, experience 25, preferences 15. The same input always gives
  the same score, so it can be explained and tested.
- **Wrong facts are stopped by code.** If a reply gives a fee that belongs to another course, the user never sees it.
  A number that only the user said can be denied, but never confirmed. After repeated mistakes the user gets the line
  from the document instead.
- **A human rating always wins.** The AI only judges replies that the user did not rate, and the two are stored and
  shown separately as "Human Provided" and "AI Evaluated".

## Run it without any keys

Gemini and the jobs portal are replaced by simple stand-ins, and the Knowledge Base is made up. You need Python 3.11+,
Node 22+ and PostgreSQL with an empty database.

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate            # Mac or Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
set TEST_DATABASE_URL=postgresql://user:password@localhost/alumnx_test   # Mac or Linux: export
python -m tests.run_local
```

```bash
cd frontend                       # in a second terminal
npm install
npm run dev
```

Open http://localhost:5173 and log in with any email. `admin@example.test` can also open the dashboard.

## Put it online for free

1. **Supabase:** create a project. Copy the session pooler connection string, the project URL and the publishable key.
   Under Authentication, add 2 or 3 users with a password for the judges, so that they do not share chats and a resume.
   List them in `JUDGE_EMAILS`, separated by commas. Turn on Google login.
2. **Google AI Studio:** create an API key, and note the free limits it shows for the model.
3. **Alumnx Jobs:** copy your personal MCP link from https://alumnx.com/jobs.
4. **Render:** choose New > Blueprint and select this repository. Render asks for each secret value listed in
   `render.yaml`. `backend/.env.example` shows the same names.
5. Set `VITE_API_URL` on the static site to the API address, and `ALLOWED_ORIGINS` on the API to the site address.
   Add the site address to the redirect URLs in Supabase.
6. Use a free uptime monitor to open `/api/health` every 10 minutes, so the free server sleeps less.

Tables are created on the first start. Keys and the MCP link belong only in Render's settings, never in this repository.

## Tests

```bash
cd backend
python -m pytest        # needs PostgreSQL, antiword and LibreOffice
python -m tests.load    # while run_local is running
```

`tests/questions.json` holds 30 questions about the real Knowledge Base: 10 facts, 5 from tables, 5 follow-ups, 5 with no
answer and 5 misleading. The tests check that the search finds the right section for each question that has an answer.

Load test on a development machine, with a stand-in for Gemini. It measures this server and its database only:

| Users at once | Replies | Errors | Median | Slowest |
|---|---|---|---|---|
| 1 | 5 | 0 | 0.05 s | 0.08 s |
| 3 | 15 | 0 | 0.04 s | 0.06 s |
| 5 | 25 | 0 | 0.05 s | 0.09 s |
| 10 | 50 | 0 | 0.09 s | 0.15 s |

The server used about 133 MB of memory. Render's free plan gives 512 MB.

## Security and privacy

- Keys and the MCP link stay on the server. Errors and logs never include the link.
- Only the two search tools can be called. `post_job` is blocked in code, and a test checks it.
- Customers never see tokens or cost. Admin and judge logins see them in the chat and on the dashboard.
- Each user can open only their own chats. The dashboard needs an admin or judge email.
- Resume files are read in memory and never saved. Emails, phone numbers, links and the name at the top are removed before
  the AI reads the text. On the free AI plan the user must confirm that the resume is made up. The user can delete
  the saved resume, the resume cards and the job scores with one button. Deleting a chat removes its messages too.
- Text in resumes, job posts and documents is treated as data. No tool can post, delete or see another user.

## When there is a budget

| Part | Today, $0 | Next step |
|---|---|---|
| API | Render free, one server | Always-on, then several servers with a Redis queue |
| Database | Supabase free, 500 MB | Supabase Pro with backups, then read copies |
| AI | Gemini free tier, made-up resumes | Paid tier and higher limits, by changing settings |
| Search | PostgreSQL text search | Add vector search when there are many documents |
