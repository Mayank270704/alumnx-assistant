"""Numbers for the admin dashboard. Reads small totals and indexed tables; never waits for AI."""
import uuid

from . import db
from .agent import usage_total
from .config import settings
from .llm import calls_today

_SINCE = "((now() at time zone 'Asia/Kolkata')::date - ($1::int - 1))"
_SINCE_TIME = f"({_SINCE}::timestamp at time zone 'Asia/Kolkata')"


async def overview(days: int) -> dict:
    async def rows(sql: str) -> list[dict]:
        return [dict(r) for r in await db.pool.fetch(sql, days)]

    counts = {(r["kind"], r["label"]): r["n"] for r in await rows(
        f"select kind, label, sum(n)::bigint as n from daily_totals where day >= {_SINCE} group by 1, 2")}

    def labelled(kind: str, limit: int = 8) -> list[dict]:
        items = [{"label": label, "n": n} for (k, label), n in counts.items() if k == kind]
        return sorted(items, key=lambda i: -i["n"])[:limit]

    usage = dict(await db.pool.fetchrow(
        f"""select coalesce(sum(input_tokens), 0) as input, coalesce(sum(output_tokens), 0) as output,
                   coalesce(sum(cost_usd), 0)::float as cost, coalesce(sum(paid_usd), 0)::float as paid,
                   count(*) as calls, coalesce(sum(retries), 0) as retries
            from ai_calls where user_id in (select id from users) and created_at >= {_SINCE_TIME}""", days))
    # The test scripts remove their user at the end. Their calls count for the
    # daily limit below, but not in the numbers above.
    used = await calls_today()
    queries = counts.get(("queries", ""), 0)
    return {
        "days": days,
        "conversations": await db.pool.fetchval(
            f"select count(*) from conversations where last_message_at >= {_SINCE_TIME} "
            "and exists (select 1 from messages m where m.conversation_id = conversations.id)", days),
        "queries": queries,
        "usage": usage,
        "cost_per_query": usage["cost"] / queries if queries else 0,
        "blocked": labelled("blocked"),
        "saved_answers": counts.get(("saved_answer", ""), 0),
        "not_covered": await db.pool.fetchval(
            f"select count(*) from messages where not_covered and created_at >= {_SINCE_TIME}", days),
        "facts_stopped": counts.get(("fact_check", "stopped"), 0),
        "skill_gaps": labelled("skill_gap"),
        "categories": await rows(
            f"""select category as label, count(*) as n from messages
                where role = 'user' and category is not null and created_at >= {_SINCE_TIME}
                group by 1 order by n desc"""),
        "feedback": await rows(
            f"""select source, rating, count(*) as n from feedback
                where created_at >= {_SINCE_TIME} group by 1, 2"""),
        "chat_sentiment": await rows(
            f"""select sentiment as rating, count(*) as n from conversations
                where sentiment is not null and last_message_at >= {_SINCE_TIME} group by 1"""),
        "stages": await rows(
            f"""select stage, count(*) as calls, sum(input_tokens) as input, sum(output_tokens) as output,
                       sum(cost_usd)::float as cost
                from ai_calls where user_id in (select id from users) and created_at >= {_SINCE_TIME}
                group by 1 order by cost desc"""),
        "trend": await rows(
            f"""select d::date::text as day, coalesce(sum(a.input_tokens + a.output_tokens), 0) as tokens,
                       coalesce(sum(a.cost_usd), 0)::float as cost
                from generate_series({_SINCE}::timestamp,
                                     (now() at time zone 'Asia/Kolkata')::date::timestamp, interval '1 day') d
                left join ai_calls a on (a.created_at at time zone 'Asia/Kolkata')::date = d::date
                     and a.user_id in (select id from users)
                group by 1 order by 1"""),
        "unanswered": await rows(
            f"""select q.content as question, a.created_at::text as at, a.conversation_id::text as conversation
                from messages a join messages q on q.turn_id = a.turn_id and q.role = 'user'
                where a.not_covered and a.created_at >= {_SINCE_TIME}
                order by a.id desc limit 10"""),
        "pending_insights": await db.pool.fetchval(
            "select count(*) from conversations where insight_state in ('pending', 'failed')"),
        "quota": {"used": used, "limit": settings.ai_calls_per_day,
                  "alert": used >= settings.ai_calls_per_day * 0.8},
    }


async def conversations(days: int, offset: int) -> list[dict]:
    rows = await db.pool.fetch(
        f"""select c.id::text, c.title, c.sentiment, c.sentiment_reason, c.insight_state,
                   c.last_message_at::text as at, m.queries, f.human, f.ai, f.human_rating,
                   u.input, u.output, u.cost
            from conversations c
            join lateral (select count(*) filter (where role = 'user') as queries from messages
                          where conversation_id = c.id) m on m.queries > 0
            left join lateral (select count(*) filter (where source = 'human') as human,
                                      count(*) filter (where source = 'ai') as ai,
                                      (array_agg(rating order by created_at desc)
                                        filter (where source = 'human'))[1] as human_rating
                               from feedback where conversation_id = c.id) f on true
            left join lateral (select coalesce(sum(input_tokens), 0) as input,
                                      coalesce(sum(output_tokens), 0) as output,
                                      coalesce(sum(cost_usd), 0)::float as cost
                               from ai_calls where conversation_id = c.id) u on true
            where c.last_message_at >= {_SINCE_TIME}
            order by c.last_message_at desc limit 20 offset $2""", days, offset)
    return [dict(r) for r in rows]


async def conversation(conversation_id: uuid.UUID) -> dict | None:
    chat = await db.pool.fetchrow(
        "select title, sentiment, sentiment_reason, insight_state from conversations where id = $1",
        conversation_id)
    if not chat:
        return None
    messages = await db.pool.fetch(
        """select m.id, m.role, m.content, m.category, m.not_covered, m.turn_id::text, m.created_at::text as at,
                  f.rating, f.source
           from messages m left join feedback f on f.message_id = m.id
           where m.conversation_id = $1 order by m.id limit 200""", conversation_id)
    calls = await db.pool.fetch(
        """select turn_id::text, stage, model, input_tokens as input, output_tokens as output,
                  cost_usd::float as cost, retries, ok, latency_ms
           from ai_calls where conversation_id = $1 order by id""", conversation_id)
    return {**dict(chat), "messages": [dict(m) for m in messages], "calls": [dict(c) for c in calls],
            "usage": await chat_usage(conversation_id)}


async def chat_usage(conversation_id: uuid.UUID) -> dict:
    rows = await db.pool.fetch(
        """select stage, count(*) as calls, sum(input_tokens) as input, sum(output_tokens) as output,
                  sum(cost_usd)::float as cost
           from ai_calls where conversation_id = $1 group by stage order by min(id)""", conversation_id)
    return usage_total([dict(r) for r in rows])
