"""Traffic shield: cheap checks that stop bots, spam and repeats before any AI call."""
import hashlib
import re

from . import db
from .auth import User
from .config import settings


class Blocked(Exception):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason, self.message = reason, message


def text_hash(text: str) -> str:
    return hashlib.sha256(re.sub(r"\W+", " ", text.lower()).strip().encode()).hexdigest()[:32]


def looks_like_spam(text: str) -> bool:
    if len(re.findall(r"https?://|www\.", text)) > 3:
        return True
    if re.search(r"(.)\1{24,}", text):
        return True
    words = text.lower().split()
    return len(words) >= 20 and len(set(words)) <= len(words) * 0.15


async def check_message(user: User, text: str) -> None:
    """Raise Blocked, and count it, when a message should not go further. No AI is used."""
    try:
        await _check(user, text)
    except Blocked as b:
        await db.count("blocked", b.reason)
        raise


async def _check(user: User, text: str) -> None:
    if not user.human:
        raise Blocked("human check", "Please complete the human check first.")
    if not text.strip():
        raise Blocked("empty", "Please type a message.")
    if len(text) > settings.max_message_chars:
        raise Blocked("too long", f"Please keep a message under {settings.max_message_chars} characters.")
    if looks_like_spam(text):
        raise Blocked("spam", "This looks like spam, so I did not process it. Please ask in your own words.")

    # Judges share one login, so their limits are wider.
    wide = 1 if user.role == "user" else 5
    row = await db.pool.fetchrow(
        """select count(*) filter (where created_at > now() - interval '1 minute') as minute,
                  count(*) as day,
                  count(*) filter (where text_hash = $2 and created_at > now() - interval '5 minutes') as same
           from messages where user_id = $1 and role = 'user' and created_at > now() - interval '1 day'""",
        user.id, text_hash(text),
    )
    if row["same"] >= 3 * wide:
        raise Blocked("repeat", "You have sent this message a few times. My earlier answer is above.")
    if row["minute"] >= settings.messages_per_minute * wide:
        raise Blocked("too fast", "You are sending messages very fast. Please wait a minute.")
    if row["day"] >= settings.messages_per_day * wide:
        raise Blocked("daily limit", "You have reached today's message limit. Please come back tomorrow.")


async def check_resume(user: User, size: int, confirmed_made_up: bool) -> None:
    try:
        if not user.human:
            raise Blocked("human check", "Please complete the human check first.")
        if size > settings.max_resume_mb * 1_000_000:
            raise Blocked("file too large", f"Please upload a file under {settings.max_resume_mb} MB.")
        if not settings.ai_paid_tier and not confirmed_made_up:
            raise Blocked("resume not confirmed",
                          "Please confirm that this is a made-up resume before you upload it.")
        used = await db.pool.fetchval(
            """select count(*) from ai_calls where user_id = $1 and stage = 'read_resume'
               and created_at > now() - interval '1 day'""", user.id)
        if used >= settings.resumes_per_day * (1 if user.role == "user" else 5):
            raise Blocked("daily limit", "You have reached today's resume limit. Please come back tomorrow.")
    except Blocked as b:
        await db.count("blocked", b.reason)
        raise
