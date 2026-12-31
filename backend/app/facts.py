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
_YEAR = re.compile(r"(?<![\d,.₹$])(20\d\d)(?![\d,]\d|\d)(?!\s*(?:rupees|/-|inr))")
_DATED = re.compile(rf"(?:\b{_DAY}\s+(?:of\s+)?{_MONTH}|\b{_MONTH}\.?\s+{_DAY})\b,?\s+(20\d\d)\b", re.I)
# "not ₹25,000", "instead of ₹25,000", and "₹25,000 is not the fee": the reply denies this number.
# Only short linking words may stand between, so "not refundable at ₹25,000" is not a denial of the price.
_LINKING = (r"cost|be|been|priced?|fees?|charged?|for|of|at|on|in|from|by|to|about|a|an|the|your|any|or|run|last|take"
            r"|start|begin|end|mention|cover|check|confirm|filter|say|state|list|show|jobs?|salary|paying"
            r"|monthly|payments?|instal?lments?")
_DENIED_BEFORE = re.compile(
    rf"(?:\b(?:can)?not|n['’]t|\binstead of|\brather than)(?:\s+(?:{_LINKING}))*\s*$", re.I)
_DENIED_AFTER = re.compile(
    r"^\s*(?:is|was)(?:\s+not|n['’]t)\s+(?:correct|right|true|accurate|for\b"
    r"|(?:the|its|our)\s+(?!\w+est\b|full|final|total|only)(?:\w+\s+){0,3}(?:fee|price|cost|amount|duration|date)\b)"
    r"|^\s*is (?:wrong|incorrect)\b", re.I)
# Numbers about the user, not about a course: "with your 3 years of experience".
_USER_YEARS = re.compile(r"\bexperience\b|\byou(?:'ve| have)? worked\b", re.I)
_USER_DATES = re.compile(r"\bgraduat|\bpass(?:ed|ing)? out\b|\bpassout\b", re.I)
_USER_MONEY = re.compile(r"\byour (?:budget|salary)\b|\byou earn\b", re.I)
_SCALE = {"k": 1e3, "l": 1e5, "lakh": 1e5, "lpa": 1e5, "crore": 1e7}


def _amount(number: str, scale: str | None, words: str = "") -> str:
    value = float(number.replace(",", ""))
    value *= _SCALE.get((scale or "").lower().rstrip("s"), 1)
    unit = "money usd" if re.search(r"\$|usd", words, re.I) else "money"
    return f"{unit} {value:g}" if value < 1e6 else f"{unit} {value:.0f}"


def _found(text: str) -> list[tuple[str, str, int, int]]:
    """Every fact as (standard form, words used, start, end)."""
    out = []

    def add(key: str, m: re.Match) -> None:
        out.append((key, m[0].strip(), m.start(), m.end()))
    for m in _MONEY.finditer(text):
        add(_amount(m[1] or m[3], m[2] or m[4], m[0]), m)
    money = [(m.start(), m.end()) for m in _MONEY.finditer(text)]
    for m in _SCALED.finditer(text):
        if not any(a <= m.start() < b for a, b in money):
            add(_amount(m[1], m[2]), m)
    for m in _DATE_DM.finditer(text):
        add(f"date {int(m[1])}-{_MONTHS[m[2][:3].lower()]}", m)
    for m in _DATE_MD.finditer(text):
        add(f"date {int(m[2])}-{_MONTHS[m[1][:3].lower()]}", m)
    for m in _PERCENT.finditer(text):
        add(f"percent {float(m[1]):g}", m)
    for m in _SPAN.finditer(text):
        add(f"{m[2].lower()} {float(_WORDS.get(m[1].lower(), m[1])):g}", m)
    for m in _CLOCK.finditer(text):
        for hour in filter(None, (m[1], m[2])):  # "9 to 10 PM" holds two times
            add(f"time {hour.removesuffix(':00')}{m[3].lower()}", m)
    return out


def _clean(text: str) -> str:
    return text.replace("\u00a0", " ").replace("*", "")


def find_facts(text: str) -> dict[str, str]:
    """Map each fact in a standard form ("date 19-1") to the words used in the text."""
    return {key: words for key, words, *_ in _found(_clean(text))}


def _dated(text: str) -> dict[str, set[str]]:
    """The years written next to each date: {"18-1": {"2027"}}."""
    years: dict[str, set[str]] = {}
    for m in _DATED.finditer(_clean(text)):
        day, month = (m[1], m[2]) if m[1] else (m[4], m[3])
        years.setdefault(f"{int(day)}-{_MONTHS[month[:3].lower()]}", set()).add(m[5])
    return years


def wrong_years(reply: str, source: str, asked: str = "", me: str = "") -> list[str]:
    """Years that no source has, and dates with another year than the source gives them.
    me: what the user told about themselves. Their years may be said back, but not as a year of a course."""
    known, dates, text = set(_YEAR.findall(_clean(source))), _dated(source), _clean(reply)
    wrong = []
    for m in _YEAR.finditer(text):
        if m[1] in known or m[1] in asked and _denied(text, m.start(), m.end()):
            continue
        sentence = re.split(r"[.!?]\s|\n", text[:m.start()])[-1] + re.split(r"[.!?](?:\s|$)|\n", text[m.start():])[0]
        mine = _USER_DATES.search(sentence) or (
            re.search(r"\byou", sentence, re.I)
            and not re.search(r"\b(?:start|begin|cohort|course|program|accelerator|mentorship)", sentence, re.I))
        if not (m[1] in asked + me and mine):
            wrong.append(m[1])
    for day, years in _dated(reply).items():
        if day in dates and not years <= dates[day] and not years & set(wrong):
            wrong.append(f"{day.replace('-', '/')}/{min(years)}")
    return wrong


def _denied(text: str, start: int, end: int) -> bool:
    before = re.split(r"\b(?:but|and|because|since|as|so)\b|(?<!\d)[,;:.](?!\d)", text[:start])[-1]
    return bool(_DENIED_BEFORE.search(re.sub(r"(?<=\d)[,.](?=\d)", "", before)) or _DENIED_AFTER.search(text[end:]))


def _owner(sentence: str, start: int, end: int, names: dict[str, list[str]]) -> str:
    """The name a fact belongs to, when a sentence has several: "₹10 for A and ₹20 for B", "A costs ₹10"."""
    low = sentence.lower()
    spots = [(m.start(), m.end(), owner) for owner, words in names.items() for w in words
             for m in re.finditer(rf"\b{re.escape(w.lower())}\b", low)]
    # "Accelerator" inside "AI FDE Accelerator" is the same place, so only the longest one counts.
    spots = [a for a in spots if not any(b[0] <= a[0] and a[1] <= b[1] and b[1] - b[0] > a[1] - a[0] for b in spots)]
    after = sorted(x for x in spots if x[0] >= end)
    before = sorted(x for x in spots if x[1] <= start)
    if after and re.fullmatch(r"[^,;]{0,30}\b(?:for|in|of|with)\s+(?:the\s+|our\s+)?|\s*\(\s*",
                              sentence[end:after[0][0]], re.I):
        return after[0][2]
    return before[-1][2] if before else after[0][2]


def courses_in(text: str, courses: list[str], aliases: dict[str, list[str]] | None = None) -> list[str]:
    low = text.lower()
    return [c for c in courses if c and any(n.lower() in low for n in [c, *(aliases or {}).get(c, [])])]


def wrong_facts(
    reply: str, sections: list[dict], extra: str = "", topic: str = "",
    aliases: dict[str, list[str]] | None = None, plans: tuple[str, ...] = (), asked: str = "",
    document: str = "", me: str = "",
) -> list[str]:
    """Facts in the reply that the sources do not support.

    sections: [{"course", "title", "content"}]. When a sentence names a course, its facts
    must come from a section that belongs to that course or mentions it by name.
    extra: other trusted text for this turn (job results).
    document: the whole Knowledge Base, because a section can give a date without its year.
    asked: the user's own words. A number found only there may be denied, never confirmed.
    topic: the course the user asked about, used when a sentence names none.
    aliases: short names of a course. plans: names of price plans; a fee in a sentence that
    names a plan must stand on a line about that plan.
    """
    # Every known course counts: a general section can give the fee of a course whose own section was not found.
    courses = sorted({s["course"] for s in sections if s["course"]} | set(aliases or {}), key=len, reverse=True)
    allowed_extra = set(find_facts(extra))
    # "Is the fee 30,000?" names an amount without a currency.
    bare = {_amount(n, None) for n in re.findall(r"(?<![\d,.])\d[\d,]{3,}", asked)}
    asked_facts = set(find_facts(asked)) | bare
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
    for sentence in re.split(r"(?<=[.!?])\s+(?!GST)|\n+", _clean(reply)):
        named = courses_in(sentence, courses, aliases)
        current = named or current
        named_plans = [p for p in plans if p.lower() in sentence.lower() and by_plan[p]]
        for key, words, start, end in _found(sentence):
            if key in allowed_extra:
                continue
            if key in asked_facts and (
                    _denied(sentence, start, end)
                    or key.startswith(("year", "month")) and _USER_YEARS.search(sentence)
                    or key.startswith("money") and _USER_MONEY.search(sentence)):
                continue
            owners = current
            if len(named) > 1:
                owners = [_owner(sentence, start, end, {c: [c, *(aliases or {}).get(c, [])] for c in named})]
            allowed = set().union(*(by_course[c] for c in owners)) if owners else everywhere
            if key.startswith("money") and named_plans:
                plan = named_plans[0]
                if len(named_plans) > 1:
                    plan = _owner(sentence, start, end, {p: [p] for p in named_plans})
                # The plan's own line decides, unless this fee belongs to another course in the sentence.
                if len(named) < 2 or any(k.startswith("money") for k in by_plan[plan] & allowed):
                    allowed = by_plan[plan]
            if key not in allowed:
                wrong.append(words)
    source = "\n".join([document, extra, *(f"{s['title']}\n{s['content']}" for s in sections)])
    return wrong + wrong_years(reply, source, asked, me)


def lines_with(kinds: set[str], sections: list[dict], courses: list[str]) -> list[str]:
    """The document's own lines that hold facts of these kinds ("money", "date"), for an honest fallback."""
    out = []
    for s in sections:
        if courses and s["course"] and s["course"] not in courses:
            continue
        for line in s["content"].splitlines():
            line = line.strip().lstrip("-| ").strip()
            if not any(k.split()[0] in kinds for k in find_facts(line)):
                continue
            if courses and not s["course"] and not courses_in(line, courses):
                continue
            if s["course"] and not courses_in(line, [s["course"]]):
                line = f"{s['course']}: {line}"
            if line not in out:
                out.append(line)
    return out[:5]
