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
_HEADINGS = {"resume", "curriculum vitae", "cv", "profile", "summary", "objective", "skills"}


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
    # The first line of a resume is nearly always the person's name.
    lines = text.splitlines()
    for i, line in enumerate(lines):
        words = line.split()
        if not words:
            continue
        if line.strip().lower() in _HEADINGS:
            continue
        if len(words) <= 5 and re.fullmatch(r"(?:name\s*[:\-]\s*)?[A-Za-z .'\-]+", line.strip(), re.I):
            lines[i] = "[name]"
            found.append("name")
        break
    return "\n".join(lines), found
