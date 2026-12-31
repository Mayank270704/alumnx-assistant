"""Finds and removes personal details before anything is saved or sent to the AI."""
import re

_RULES = [
    ("[email]", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("[link]", re.compile(
        r"\b(?:https?://|www\.)\S+|\b(?:linkedin|github)\.com/\S+", re.I)),
    ("[id number]", re.compile(
        r"\b[A-Z]{5}\d{4}[A-Z]\b"
        r"|\b(?!(?:19|20)\d\d[ -](?:19|20)\d\d)[2-9]\d{3}[ -]\d{4}[ -]\d{4}\b")),
    # 10 to 13 digits with single spaces or dashes; ranges of years are not phone numbers.
    ("[phone]", re.compile(
        r"(?<![\w.,])(?!(?:19|20)\d\d[ -](?:19|20)\d\d)\+?\(?\d(?:[ ()-]{0,2}\d){9,12}(?![\w,]|\.\d)")),
]
_RESUME_ONLY = [
    ("[date of birth]", re.compile(r"(?im)^.*\b(?:date of birth|d\.?o\.?b)\b.*$")),
    ("[address]", re.compile(r"(?im)^.*\baddress\b\s*[:\-].*$|^.*\b[1-9]\d{5}\b\s*$")),
    ("[family]", re.compile(r"(?im)^.*\b(?:father|mother)'?s? name\b.*$")),
]
_HEADINGS = {"resume", "curriculum vitae", "cv", "profile", "summary", "objective", "name", "professional summary",
             "career summary", "career objective", "personal details", "personal information", "personal profile",
             "professional profile", "about me", "about", "contact", "contact details"}
# The name never comes after the start of these.
_SECTIONS = {"skills", "technical skills", "key skills", "experience", "work experience", "professional experience",
             "education", "projects", "certifications"}
_PLACE = re.compile(
    r"(?:(?:new |navi |greater )?(?:delhi|mumbai|noida)|hyderabad|bengaluru|bangalore|chennai|pune|kolkata|gurugram"
    r"|gurgaon|ghaziabad|lucknow|kanpur|jaipur|ahmedabad|kochi|indore|bhopal|nagpur|patna|chandigarh|visakhapatnam"
    r"|coimbatore|telangana|andhra pradesh|karnataka|tamil nadu|kerala|maharashtra|gujarat|rajasthan|haryana|punjab"
    r"|uttar pradesh|madhya pradesh|west bengal|bihar|odisha|india)", re.I)
_SEPARATOR = re.compile(r"\s*(?:[|,•·:;/()–—]|\s-\s|\[[^\]]*\]|\t|\s{2,})\s*")
_JOB_WORD = re.compile(r"\b(?:engineer|developer|analyst|scientist|manager|designer|architect|intern|consultant|student"
                       r"|fresher|tester|administrator|lead|specialist|trainee)\b", re.I)


def clean_message(text: str) -> str:
    """Contact details typed in chat are not needed, so they are not kept."""
    for label, rule in _RULES:
        if label != "[link]":
            text = rule.sub(label, text)
    return text


def clean_resume(text: str) -> tuple[str, list[str]]:
    """Return the resume without personal details, and the kinds of detail that were found."""
    found = []
    for label, rule in _RULES + _RESUME_ONLY:
        text, n = rule.subn(label, text)
        if n:
            found.append(label.strip("[]"))
    lines = text.splitlines()
    if found_at := _find_name(lines):
        i, name = found_at
        found.append("name")
        lines[i] = lines[i].replace(name, "[name]", 1)
        if len(name.split()) > 1 and not _JOB_WORD.search(name):
            rest = "\n".join(lines[i + 1:])
            lines[i + 1:] = re.sub(rf"\b{re.escape(name)}(?!\w)", "[name]", rest, flags=re.I).splitlines()
    return "\n".join(lines), found


def _find_name(lines: list[str]) -> tuple[int, str] | None:
    """The name is in the first lines, but a job title, a place or a heading can stand above it."""
    fallback = None  # "Priya Data Analyst": a name and a job title that cannot be told apart
    for i in [i for i, line in enumerate(lines) if line.strip()][:6]:
        parts = [p for p in map(str.strip, _SEPARATOR.split(lines[i])) if p]
        if parts and parts[0].lower() in _SECTIONS:
            break
        has_place = any(_PLACE.fullmatch(p) for p in parts)
        for p in parts:
            words = len(p.split())
            if (words > 5 or p.lower() in _HEADINGS or _PLACE.fullmatch(p) or (words == 1 and has_place)
                    or not re.fullmatch(r"(?:[^\W\d_]|[ .'’\-])+", p)):
                continue
            if not _JOB_WORD.search(p):
                return i, p
            fallback = fallback or (i, p)
    return fallback
