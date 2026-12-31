-- Runs on every start; every statement is safe to repeat.
create extension if not exists pg_trgm;

create table if not exists users (
  id uuid primary key,
  role text not null default 'user',            -- user, judge, admin
  human_until timestamptz,
  created_at timestamptz not null default now()
);

create table if not exists conversations (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references users(id) on delete cascade,
  title text not null default 'New chat',
  summary text not null default '',
  summary_upto bigint not null default 0,       -- messages up to here are inside the summary
  -- Insight work is stored here, so a restart cannot lose it.
  insight_state text not null default 'none',   -- none, pending, done, failed
  insight_upto bigint not null default 0,
  insight_attempts int not null default 0,
  sentiment text,
  sentiment_reason text,
  created_at timestamptz not null default now(),
  last_message_at timestamptz not null default now()
);
create index if not exists conversations_user on conversations (user_id, last_message_at desc);
create index if not exists conversations_insight on conversations (insight_state, last_message_at);

create table if not exists messages (
  id bigint generated always as identity primary key,
  conversation_id uuid not null references conversations(id) on delete cascade,
  user_id uuid not null,
  role text not null check (role in ('user', 'assistant')),
  content text not null,
  payload jsonb,                                -- job cards, resume card, sources
  turn_id uuid,                                 -- links the question, the reply and its AI calls
  answered boolean not null default false,
  not_covered boolean not null default false,
  category text,
  text_hash text,
  created_at timestamptz not null default now()
);
create index if not exists messages_conversation on messages (conversation_id, id);
create index if not exists messages_user_time on messages (user_id, created_at) where role = 'user';
create index if not exists messages_time on messages (created_at);

create table if not exists feedback (
  message_id bigint primary key references messages(id) on delete cascade,
  conversation_id uuid not null references conversations(id) on delete cascade,
  rating text not null check (rating in ('happy', 'neutral', 'not_happy')),
  source text not null check (source in ('human', 'ai')),
  created_at timestamptz not null default now()
);
create index if not exists feedback_conversation on feedback (conversation_id);
create index if not exists feedback_time on feedback (created_at);

create table if not exists profiles (
  user_id uuid primary key references users(id) on delete cascade,
  profile jsonb not null,
  confirmed boolean not null default false,
  updated_at timestamptz not null default now()
);

create table if not exists job_requirements (
  listing_id text not null,
  content_hash text not null,
  requirements jsonb not null,
  created_at timestamptz not null default now(),
  primary key (listing_id, content_hash)
);

create table if not exists kb_sections (
  id text primary key,
  position int not null,
  course text not null default '',
  title text not null,
  content text not null,
  content_hash text not null,
  search tsvector generated always as (
    setweight(to_tsvector('english', title), 'A') || setweight(to_tsvector('english', content), 'B')
  ) stored
);
create index if not exists kb_search on kb_sections using gin (search);

create table if not exists ai_calls (
  id bigint generated always as identity primary key,
  user_id uuid,
  conversation_id uuid references conversations(id) on delete set null,
  turn_id uuid,
  stage text not null,
  model text not null,
  input_tokens int not null default 0,
  output_tokens int not null default 0,
  cost_usd numeric(12, 8) not null default 0,   -- at the public paid price
  paid_usd numeric(12, 8) not null default 0,   -- what was really paid
  retries int not null default 0,
  ok boolean not null default true,
  latency_ms int not null default 0,
  created_at timestamptz not null default now()
);
create index if not exists ai_calls_conversation on ai_calls (conversation_id);
create index if not exists ai_calls_turn on ai_calls (turn_id);
create index if not exists ai_calls_time on ai_calls (created_at);

-- Small daily counters, so the dashboard does not count every message each time it opens.
create table if not exists daily_totals (
  day date not null,
  kind text not null,                           -- queries, blocked, saved_answer, skill_gap, ...
  label text not null default '',
  n bigint not null default 0,
  primary key (day, kind, label)
);

-- Supabase exposes the public schema through its own API. Row level security with no
-- policy closes that door: only this backend can read or write these tables.
alter table users enable row level security;
alter table conversations enable row level security;
alter table messages enable row level security;
alter table feedback enable row level security;
alter table profiles enable row level security;
alter table job_requirements enable row level security;
alter table kb_sections enable row level security;
alter table ai_calls enable row level security;
alter table daily_totals enable row level security;
