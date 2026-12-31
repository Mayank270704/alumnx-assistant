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
_HEADINGS = {"resume", "curriculum vitae", "cv", "profile", "summary", "objective", "skills", "name"}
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
    # The first line of a resume is nearly always the person's name, often with a job title: "Asha Verma | AI Engineer".
    lines = text.splitlines()
    for i, line in enumerate(lines):
        parts = [p.strip() for p in _SEPARATOR.split(line)]
        parts = [p for p in parts if p and p.lower() not in _HEADINGS]
        if not parts:
            continue
        names = [p for p in parts if len(p.split()) <= 5 and re.fullmatch(r"(?:[^\W\d_]|[ .'’\-])+", p)]
        # "AI Engineer | Asha Verma": the part without a job word is the name.
        name = next((p for p in names if not _JOB_WORD.search(p)), names[0] if names else "")
        if name:
            lines[i] = line.replace(name, "[name]", 1)
            found.append("name")
            if len(name.split()) > 1 and not _JOB_WORD.search(name):
                rest = "\n".join(lines[i + 1:])
                lines[i + 1:] = re.sub(rf"\b{re.escape(name)}(?!\w)", "[name]", rest, flags=re.I).splitlines()
        break
    return "\n".join(lines), found
