"""Checks that every fee, date and duration in a reply really is in the source text."""
import re

_MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}

_MONEY = re.compile(
    r"(?:₹|\brs\.?|\binr|\$|\busd)\s*(\d[\d,]*(?:\.\d+)?)\s*(k\b|lakhs?\b|lpa\b|l\b|crores?\b)?"
    r"|(\d[\d,]*(?:\.\d+)?)\s*(k|lakhs?|lpa|crores?)?\s*(?:rupees|/-|inr)", re.I)
_SCALED = re.compile(r"(\d+(?:\.\d+)?)\s*(lakhs?|lpa|crores?)\b", re.I)
_DATE_DM = re.compile(rf"\b{_DAY}\s+(?:of\s+)?{_MONTH}\b", re.I)
_DATE_MD = re.compile(rf"\b{_MONTH}\.?\s+{_DAY}\b(?!\s*(?:weeks?|months?|days?))", re.I)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent)", re.I)
_SPAN = re.compile(
    r"(?<![\d.])\b(\d+(?:\.\d+)?|" + "|".join(_WORDS) + r")(?:\s*\+)?"
    r"[\s-]+(day|week|month|year|hour|session|seat)s?\b", re.I)
_CLOCK = re.compile(
    r"\b(\d{1,2}(?::\d\d)?)(?:\s*(?:to|-|–)\s*(\d{1,2}(?::\d\d)?))?\s*([ap])\.?m\b", re.I)
_SCALE = {"k": 1e3, "l": 1e5, "lakh": 1e5, "lpa": 1e5, "crore": 1e7}


def _amount(number: str, scale: str | None) -> str:
    value = float(number.replace(",", ""))
    value *= _SCALE.get((scale or "").lower().rstrip("s"), 1)
    return f"money {value:g}" if value < 1e6 else f"money {value:.0f}"


def find_facts(text: str) -> dict[str, str]:
    """Map each fact in a standard form ("date 19-1") to the words used in the text."""
    text = text.replace("\u00a0", " ").replace("*", "")
    facts: dict[str, str] = {}
    for m in _MONEY.finditer(text):
        facts[_amount(m[1] or m[3], m[2] or m[4])] = m[0].strip()
    for m in _SCALED.finditer(text):
        facts[_amount(m[1], m[2])] = m[0]
    for m in _DATE_DM.finditer(text):
        facts[f"date {int(m[1])}-{_MONTHS[m[2][:3].lower()]}"] = m[0]
    for m in _DATE_MD.finditer(text):
        facts[f"date {int(m[2])}-{_MONTHS[m[1][:3].lower()]}"] = m[0]
    for m in _PERCENT.finditer(text):
        facts[f"percent {float(m[1]):g}"] = m[0]
    for m in _SPAN.finditer(text):
        number = _WORDS.get(m[1].lower(), m[1])
        facts[f"{m[2].lower()} {float(number):g}"] = m[0]
    for m in _CLOCK.finditer(text):
        for hour in filter(None, (m[1], m[2])):  # "9 to 10 PM" holds two times
            facts[f"time {hour.removesuffix(':00')}{m[3].lower()}"] = m[0]
    return facts


def courses_in(text: str, courses: list[str], aliases: dict[str, list[str]] | None = None) -> list[str]:
    low = text.lower()
    return [c for c in courses if c and any(n.lower() in low for n in [c, *(aliases or {}).get(c, [])])]


def wrong_facts(
    reply: str, sections: list[dict], extra: str = "", topic: str = "",
    aliases: dict[str, list[str]] | None = None, plans: tuple[str, ...] = (),
) -> list[str]:
    """Facts in the reply that the sources do not support.

    sections: [{"course", "title", "content"}]. When a sentence names a course, its facts
    must come from a section that belongs to that course or mentions it by name.
    extra: other trusted text for this turn (the user's words, job results).
    topic: the course the user asked about, used when a sentence names none.
    aliases: short names of a course. plans: names of price plans; a fee in a sentence that
    names a plan must stand on a line about that plan.
    """
    courses = sorted({s["course"] for s in sections if s["course"]}, key=len, reverse=True)
    allowed_extra = set(find_facts(extra))
    everywhere = set()
    by_course: dict[str, set[str]] = {c: set() for c in courses}
    by_plan: dict[str, set[str]] = {p: set() for p in plans}
    for s in sections:
        body = f"{s['title']}\n{s['content']}"
        facts = set(find_facts(body))
        everywhere |= facts
        for line in body.splitlines():
            for p in plans:
                if p.lower() in line.lower():
                    by_plan[p] |= set(find_facts(line))
        for c in courses:
            if s["course"] == c:
                by_course[c] |= facts
            else:
                # A shared section (for example a fee table) counts line by line.
                for line in body.splitlines():
                    if courses_in(line, [c], aliases):
                        by_course[c] |= set(find_facts(line))
    wrong = []
    current = courses_in(topic, courses, aliases)
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", reply):
        named = courses_in(sentence, courses, aliases)
        current = named or current
        allowed = set().union(*(by_course[c] for c in current)) if current else everywhere
        named_plans = [p for p in plans if p.lower() in sentence.lower()]
        plan_facts = set().union(*(by_plan[p] for p in named_plans))
        for key, words in find_facts(sentence).items():
            if key.startswith("money") and any(by_plan[p] for p in named_plans):
                if key not in plan_facts and key not in allowed_extra:
                    wrong.append(words)
            elif key not in allowed and key not in allowed_extra:
                wrong.append(words)
    return wrong
