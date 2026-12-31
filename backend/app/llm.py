"""The only place that talks to Gemini. Every call is queued, counted, priced and logged."""
import asyncio
import logging
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, TypeVar

from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from . import db
from .config import settings

log = logging.getLogger("llm")
M = TypeVar("M", bound=BaseModel)


class AIBusy(Exception):
    """Gemini did not answer, even after a retry."""


class QuotaReached(Exception):
    """The daily free quota kept for this kind of user is used up."""


@dataclass
class CallContext:
    """Who and what an AI call is for, so its tokens can be shown in the right place."""
    user_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    turn_id: uuid.UUID | None = None
    role: str = "user"


@dataclass
class Step:
    """One model reply: text, or tool calls to run."""
    text: str = ""
    calls: list[types.FunctionCall] = field(default_factory=list)
    content: types.Content | None = None


class Gate:
    """A queue sized to the free plan: a few calls at once, and a fixed number each minute."""

    def __init__(self, per_minute: int, parallel: int) -> None:
        self.per_minute = per_minute
        self.slots = asyncio.Semaphore(parallel)
        self.recent: deque[float] = deque()
        self.lock = asyncio.Lock()

    async def __aenter__(self) -> None:
        await self.slots.acquire()
        try:
            async with self.lock:
                while True:
                    now = time.monotonic()
                    while self.recent and now - self.recent[0] > 60:
                        self.recent.popleft()
                    if len(self.recent) < self.per_minute:
                        self.recent.append(now)
                        return
                    await asyncio.sleep(60 - (now - self.recent[0]) + 0.05)
        except BaseException:
            self.slots.release()
            raise

    async def __aexit__(self, *_: Any) -> None:
        self.slots.release()


async def calls_today(user_id: uuid.UUID | None = None) -> int:
    """Google resets the free quota at midnight Pacific time."""
    return await db.pool.fetchval(
        """select coalesce(sum(1 + retries), 0) from ai_calls
           where created_at >= date_trunc('day', now() at time zone 'America/Los_Angeles')
                               at time zone 'America/Los_Angeles'
             and ($1::uuid is null or user_id = $1)""", user_id
    )


def cost(input_tokens: int, output_tokens: int) -> float:
    return (input_tokens * settings.price_in + output_tokens * settings.price_out) / 1_000_000


class Gemini:
    def __init__(self) -> None:
        self.client = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else None
        self.gate = Gate(settings.ai_calls_per_minute, settings.ai_max_parallel)

    # ---- the two ways the app uses the model ------------------------------------------

    async def stream(
        self, stage: str, system: str, contents: list[types.Content],
        tools: list[types.Tool] | None, ctx: CallContext,
    ) -> AsyncIterator[str | Step]:
        """Yield text as it is written, then one Step with the full result."""
        config = types.GenerateContentConfig(
            system_instruction=system, tools=tools, temperature=0.2, max_output_tokens=2048,
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        async for item in self._attempts(stage, contents, config, ctx):
            yield item

    async def extract(
        self, stage: str, system: str, text: str, shape: type[M], ctx: CallContext,
    ) -> M:
        """Turn text into a checked object."""
        config = types.GenerateContentConfig(
            system_instruction=system, temperature=0, max_output_tokens=8192,
            response_mime_type="application/json", response_schema=shape,
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
        )
        contents = [types.Content(role="user", parts=[types.Part(text=text)])]
        async for item in self._attempts(stage, contents, config, ctx):
            if isinstance(item, Step):
                try:
                    return shape.model_validate_json(item.text)
                except ValueError as e:
                    raise AIBusy("The AI reply had the wrong format") from e
        raise AIBusy("Empty AI reply")

    # ---- queue, retry, backup model, logging ------------------------------------------

    async def _attempts(self, stage, contents, config, ctx) -> AsyncIterator[str | Step]:
        if not self.client:
            raise AIBusy("GEMINI_API_KEY is not set")
        # First try, one retry, then the backup model when one is set.
        plan = [settings.gemini_model] * 2
        if settings.gemini_backup_model:
            plan.append(settings.gemini_backup_model)
        await self._check_quota(ctx)
        async with self.gate:
            await self._check_quota(ctx)  # again, because others may have used the last calls during the wait
            started = time.monotonic()
            for attempt, model in enumerate(plan):
                sent_text = False
                step, usage = Step(), None
                try:
                    parts: list[types.Part] = []
                    async with asyncio.timeout(60):
                        async for chunk in await self.client.aio.models.generate_content_stream(
                            model=model, contents=contents, config=config
                        ):
                            usage = chunk.usage_metadata or usage
                            candidate = (chunk.candidates or [None])[0]
                            if not candidate or not candidate.content:
                                continue
                            for part in candidate.content.parts or []:
                                parts.append(part)
                                if part.function_call:
                                    step.calls.append(part.function_call)
                                elif part.text and not part.thought:
                                    step.text += part.text
                                    sent_text = True
                                    yield part.text
                    if not step.text and not step.calls:
                        raise AIBusy("Empty AI reply")
                    step.content = types.Content(role="model", parts=parts)
                    name = "choose_tool" if step.calls else stage
                    await self._log(name, model, usage, attempt, True, started, ctx)
                    yield step
                    return
                except (errors.APIError, TimeoutError, AIBusy) as e:
                    code = getattr(e, "code", None)
                    log.warning("AI call failed: stage=%s model=%s code=%s", stage, model, code)
                    can_retry = code in (None, 408, 429, 500, 502, 503, 504)
                    if sent_text or not can_retry or attempt == len(plan) - 1:
                        await self._log(stage, model, usage, attempt, False, started, ctx)
                        raise AIBusy(str(code or "timeout")) from e
                    await asyncio.sleep(2 if attempt == 0 else 0.5)

    async def _check_quota(self, ctx: CallContext) -> None:
        limit = settings.ai_calls_per_day
        if ctx.role == "user":
            limit = limit * (100 - settings.judge_reserve_percent) // 100
            # One heavy user must not use up the day for everybody.
            if ctx.user_id and await calls_today(ctx.user_id) >= settings.ai_calls_per_user:
                raise QuotaReached
        if await calls_today() >= limit:
            raise QuotaReached

    async def _log(self, stage, model, usage, retries, ok, started, ctx: CallContext) -> None:
        tokens_in = (usage and usage.prompt_token_count) or 0
        # Thinking tokens are billed as output, so they are counted as output.
        tokens_out = ((usage and usage.candidates_token_count) or 0) + (
            (usage and usage.thoughts_token_count) or 0)
        await log_call(stage, model, tokens_in, tokens_out, retries, ok,
                       int((time.monotonic() - started) * 1000), ctx)


async def log_call(stage, model, tokens_in, tokens_out, retries, ok, ms, ctx: CallContext) -> None:
    price = cost(tokens_in, tokens_out)
    await db.pool.execute(
        """insert into ai_calls (user_id, conversation_id, turn_id, stage, model, input_tokens,
             output_tokens, cost_usd, paid_usd, retries, ok, latency_ms)
           values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)""",
        ctx.user_id, ctx.conversation_id, ctx.turn_id, stage, model, tokens_in, tokens_out,
        price, price if settings.ai_paid_tier else 0, retries, ok, ms,
    )
