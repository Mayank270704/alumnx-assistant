"""Pure rules: facts, scoring, parsing, privacy, document splitting. No network, no AI."""
import io
import subprocess

import pytest
from docx import Document

from app import kb, shield
from app.agent import _only_not_covered
from app.facts import find_facts, lines_with, wrong_facts
from app.jobs import _arguments, _max_years, _read_by_code, _years, broken_must_have, in_place, merge, parse_jobs, score
from app.privacy import clean_message, clean_resume
from app.resume import BadResume, Profile, extract_text

from .check_answers import said

A = {"course": "Alpha Course", "title": "Alpha Course", "content": "The fee is ₹10,000. It starts on 5 February 2027."}
B = {"course": "Beta Course", "title": "Beta Course", "content": "The fee is Rs. 25,000, over 12 weeks."}


def test_facts_are_the_same_in_any_format():
    assert find_facts("₹10,000") == {"money 10000": "₹10,000"}
    assert set(find_facts("Rs 10k")) == set(find_facts("INR 10,000/-")) == {"money 10000"}
    assert set(find_facts("₹1.5 lakh")) == set(find_facts("1,50,000 rupees"))
    assert set(find_facts("Feb 5th")) == set(find_facts("5 February 2027")) == {"date 5-2"}
    assert set(find_facts("1.5 years")) == {"year 1.5"}
    assert set(find_facts("twelve weeks")) == set(find_facts("12-week")) == {"week 12"}


def test_fee_from_the_wrong_course_is_caught():
    assert wrong_facts("Alpha Course costs ₹10,000.", [A, B]) == []
    assert wrong_facts("Alpha Course costs ₹25,000.", [A, B]) == ["₹25,000"]
    assert wrong_facts("It costs ₹25,000.", [A, B], topic="fee of alpha course?") == ["₹25,000"]
    assert wrong_facts("It costs ₹99,000.", [A, B]) == ["₹99,000"]


ACC = {"course": "AI FDE Accelerator", "title": "AI FDE Accelerator", "content":
       "It starts on 18 January 2027 and ends on 27 Feb 2027. It runs for 6 weeks.\n"
       "- Standard plan fee: ₹20,060 incl. GST (₹17,000 + 18% GST)\n- Placement Support plan fee: ₹25,000 "
       "incl. GST (₹21,186 + 18% GST)"}
MEN = {"course": "Personalised AI Mentorship", "title": "Personalised AI Mentorship", "content":
       "- Fee: ₹1,25,000 per participant (₹1,05,932 + 18% GST)"}
SHORT = {"AI FDE Accelerator": ["Accelerator"], "Personalised AI Mentorship": ["Mentorship"]}


def check(reply, asked=""):
    return wrong_facts(reply, [ACC, MEN], topic=asked, asked=asked, aliases=SHORT,
                       plans=("Standard", "Placement Support"))


FEE_ASKED = "The mentorship costs 25,000 rupees, right?"


@pytest.mark.parametrize("reply, asked", [
    ("No, it is ₹1,25,000, not ₹25,000.", FEE_ASKED),
    ("It costs ₹1,25,000 instead of ₹25,000.", FEE_ASKED),
    ("The mentorship fee of ₹25,000 is not correct. It is ₹1,25,000.", FEE_ASKED),
    ("The Mentorship isn't ₹25,000. It is ₹1,25,000.", FEE_ASKED),
    ("No, the Mentorship does not cost ₹25,000. It costs ₹1,25,000.", FEE_ASKED),
    ("₹25,000 is not the mentorship fee. It is ₹1,25,000 per participant.", FEE_ASKED),
    ("The Accelerator Standard plan costs ₹20,060 incl. GST, and the Mentorship costs ₹1,25,000.", ""),
    ("It is ₹20,060 for the Accelerator and ₹1,25,000 for the Mentorship.", ""),
    ("The fee for the *AI FDE Accelerator*, Standard plan is ₹20,060 incl. GST, and the fee for the AI FDE "
     "Accelerator, Placement Support plan is ₹25,000 incl. GST.", ""),
    ("The Accelerator has two plans: ₹20,060 (Standard) and ₹25,000 (Placement Support).", ""),
    # Both courses share the 18% GST, and only one of them has plans.
    ("The AI FDE Accelerator Standard plan costs ₹20,060 and the Personalised AI Mentorship costs ₹1,25,000.", "fees?"),
    ("The Personalised AI Mentorship costs ₹1,25,000 and the AI FDE Accelerator Standard plan costs ₹20,060.", "fees?"),
    ("The AI FDE Accelerator costs ₹20,060 (Standard) or ₹25,000 (Placement Support), and the Personalised AI "
     "Mentorship costs ₹1,25,000.", "fees?"),
    ("The Accelerator starts on 18 January 2027.", ""),
    ("The Accelerator starts on 18 January.", ""),
    ("It does not run for 12 weeks. The Accelerator runs for 6 weeks.", "Since it is 12 weeks long, when does it end?"),
    ("The Accelerator is a 6-week program, not 12 weeks.", "Since it is 12 weeks long, when does it end?"),
    ("With 3 years of experience, you can join the Accelerator.", "I have 3 years of experience. Can I join?"),
    ("The fee is not 30,000 rupees. The Accelerator Standard plan costs ₹20,060.", "Is the fee 30,000?"),
    ("It starts on 18 January 2027, not in 2030.", "Does the accelerator start in 2030?"),
])
def test_correct_replies_still_pass(reply, asked):
    assert check(reply, asked) == []


@pytest.mark.parametrize("reply, asked", [
    ("Yes, the mentorship costs ₹25,000.", FEE_ASKED),
    ("No, the mentorship costs ₹25,000.", FEE_ASKED),
    ("It is not ₹1,25,000. It is ₹25,000.", FEE_ASKED),
    ("Mentorship is not free and costs ₹25,000.", FEE_ASKED),
    ("The mentorship costs ₹25,000 and is not refundable.", FEE_ASKED),
    ("The mentorship costs ₹25,000, does not include travel.", FEE_ASKED),
    ("The mentorship is not refundable at ₹25,000.", FEE_ASKED),
    ("The mentorship at ₹25,000 is not the cheapest price.", FEE_ASKED),
    ("The Accelerator Standard plan costs ₹20,060 and the Mentorship costs ₹20,060.", ""),
    ("The Placement Support plan costs $25,000.", ""),
    ("The AI FDE Accelerator starts on 18 January 2030.", ""),
    ("The AI FDE Accelerator starts on 18 January 2026.", "Does it start in 2026?"),
    ("The Accelerator costs ₹1,25,000 and the Mentorship costs ₹20,060.", ""),
    ("It is ₹1,25,000 for the Accelerator and ₹20,060 for the Mentorship.", ""),
    ("The Standard plan is ₹25,000 and the Placement Support plan is ₹20,060.", ""),
    ("Yes, the Accelerator runs for 12 weeks.", "Since it is 12 weeks long, when does it end?"),
])
def test_wrong_replies_are_stopped(reply, asked):
    assert check(reply, asked)


def test_a_fee_from_a_general_section_counts_for_a_course_without_its_own_section():
    fees = {"course": "", "title": "All programs and fees", "content":
            "- AI FDE Accelerator, Standard plan: ₹20,060\n- Personalised AI Mentorship: ₹1,25,000"}

    def fee(reply):
        return wrong_facts(reply, [ACC, fees], aliases=SHORT, plans=("Standard", "Placement Support"))
    assert fee("- AI FDE Accelerator, Standard plan: ₹20,060\n- Personalised AI Mentorship: ₹1,25,000") == []
    assert fee("Personalised AI Mentorship: ₹20,060") and fee("The AI FDE Accelerator costs ₹1,25,000.")


def test_fee_table_is_checked_row_by_row():
    table = {"course": "", "title": "Fees", "content": "| Alpha Course | ₹10,000 |\n| Beta Course | ₹25,000 |"}
    assert wrong_facts("Beta Course is ₹10,000", [table, A | {"content": "x"}, B | {"content": "x"}]) == ["₹10,000"]
    assert wrong_facts("Beta Course is ₹25,000", [table, A | {"content": "x"}, B | {"content": "x"}]) == []


def job(needs, **kw):
    base = {"id": "1", "title": "Data Analyst", "company": "", "location": "Pune", "link": "https://x.test/1",
            "description": "", "skills": "", "experience": ""}
    return base | kw | {"needs": {"required_skills": [], "nice_skills": [], "min_years": 0,
                                  "required_degree": "", "work_mode": ""} | needs}


def test_score_matches_the_example_in_the_design():
    me = Profile(skills=["Python", "SQL", "Excel"], experience_years=2, target_roles=["Data Analyst"],
                 preferred_locations=["Pune"], work_mode="remote")
    result = score(job({"required_skills": ["Python", "SQL", "Excel", "Docker"], "min_years": 2,
                        "work_mode": "onsite"}), me)
    assert result["parts"] == {"skills": 45, "experience": 25, "preferences": 10}
    assert result["score"] == 80 and result["missing"] == ["Docker"]


def test_must_haves_and_skill_names():
    me = Profile(skills=["JS", "Postgres"], experience_years=1, qualifications=["B.Tech"])
    assert broken_must_have(job({"min_years": 5}), me)
    assert not broken_must_have(job({"min_years": 2}), me)
    assert broken_must_have(job({"required_degree": "Master's degree"}), me)
    assert score(job({"required_skills": ["JavaScript", "PostgreSQL", "Java/JavaScript"]}), me)["missing"] == []


def test_portal_replies_in_different_shapes():
    row = {"job_title": "AI Engineer", "companyName": "X", "apply_url": "https://a.test/1?x=1"}
    assert parse_jobs({"result": [row]}, [])[0]["link"] == "https://a.test/1?x=1"
    assert parse_jobs(None, ['{"data": {"jobs": [{"title": "T", "url": "https://a.test/2"}]}}'])[0]["title"] == "T"
    text = "1. **AI Engineer**\nCompany: Test\nLocation: Pune\nhttps://a.test/3\n\n2. Data Analyst\nhttps://a.test/4"
    found = parse_jobs(None, [text])
    assert [(j["title"], j["link"]) for j in found] == [
        ("AI Engineer", "https://a.test/3"), ("Data Analyst", "https://a.test/4")]
    assert found[0]["company"] == "Test"
    assert parse_jobs(None, ["No jobs found"]) == []


PORTAL_KEYWORD = """Here are jobs matching "Python":

1. **AI Agent Engineer**
   Mode: hybrid | Location: Bengaluru, India | Hyderabad, India | Experience: 5-8 yrs
   Apply: https://a.test/jobs/1

2. **AI Engineer Intern (Content)**
   Mode: office | Location: Bengaluru, India | Experience: Fresher
   Apply: https://a.test/jobs/2"""
PORTAL_RESUME = """Here are jobs matching your resume's skills and experience:

1. **AI Engineer Intern (Content)** at Example Labs
   Experience: Fresher | Location: Bengaluru, India | India | Skills: LLMS, Python, Prompt Engineering
   Apply: https://a.test/jobs/2"""


def test_the_real_portal_format():
    agent, intern = parse_jobs(None, [PORTAL_KEYWORD])
    assert (agent["title"], agent["location"], agent["experience"], agent["mode"]) == (
        "AI Agent Engineer", "Bengaluru, India, Hyderabad, India", "5-8 yrs", "hybrid")
    [full] = parse_jobs(None, [PORTAL_RESUME])
    assert (full["title"], full["company"], full["location"], full["skills"]) == (
        "AI Engineer Intern (Content)", "Example Labs", "Bengaluru, India", "LLMS, Python, Prompt Engineering")
    both = merge([intern, full])  # the same job from both searches: each fills the other's gaps
    assert len(both) == 1 and (both[0]["company"], both[0]["mode"]) == ("Example Labs", "office")
    assert _read_by_code(both[0]) == {
        "required_skills": ["LLMS", "Python", "Prompt Engineering"], "nice_skills": [], "min_years": 0,
        "max_years": 1, "required_degree": "", "work_mode": "onsite"}
    assert _read_by_code(agent)["min_years"] == 5
    assert in_place(agent, ["Bangalore"]) and in_place(agent, ["Hyderabad, Telangana"])
    assert not in_place(agent, ["Pune"]) and not in_place(agent, ["Pune", "India"]) and in_place(agent, ["India"])


def test_broader_skills_and_fresher_roles():
    senior = Profile(skills=["LangGraph", "RAG"], experience_years=6)
    needs = {"required_skills": ["GENAI", "Agentic AI", "Vector Databases"]}
    assert score(job(needs), senior)["missing"] == ["Vector Databases"]
    assert broken_must_have(job({}, title="Trainee - AI (Freshers)"), senior)
    assert not broken_must_have(job({}, title="Internal Tools Engineer"), senior)


def test_portal_inputs_are_filled():
    schema = {"properties": {"resumeText": {"type": "string"}, "topN": {"type": "number"}},
              "required": ["resumeText"]}
    assert _arguments(schema, "x", 20) == {"resumeText": "x", "topN": 20}


def test_replies_that_answer_nothing():
    nothing = "The knowledge base does not mention the refund policy."
    assert _only_not_covered(nothing)
    assert _only_not_covered(nothing + " \n\nI can help you with Alumnx courses and finding jobs!")
    assert not _only_not_covered("The Knowledge Base does not mention Bangalore. Our office is in Hyderabad.")
    assert not _only_not_covered("The fee is ₹20,060, but the Knowledge Base does not cover EMI.")


def test_duplicates_are_removed():
    one = {"id": "1", "title": "Dev", "company": "X", "location": "Pune", "link": "https://a.test/1"}
    assert len(merge([one, one | {"link": "https://a.test/1/"}, one | {"link": "https://b.test/9"}])) == 1
    assert len(merge([one | {"company": ""}, one | {"company": "", "link": "https://b.test/9"}])) == 2


def test_personal_details_are_removed():
    text = ("Priya Test\npriya@example.test | +91 98765 43210\nlinkedin.com/in/priya\nDate of Birth: 1/1/2000\n"
            "Address: 12 Test Road\nPython developer, 2020 - 2024, CGPA 8.5")
    clean, found = clean_resume(text)
    for secret in ("Priya", "example.test", "98765", "linkedin", "2000", "Test Road"):
        assert secret not in clean
    assert "Python developer, 2020 - 2024, CGPA 8.5" in clean
    assert {"name", "email", "phone"} <= set(found)
    assert clean_message("fee is 25,000 for 2026 or 1,50,000?") == "fee is 25,000 for 2026 or 1,50,000?"
    assert clean_message("2019-2021 2021-2023") == "2019-2021 2021-2023"
    for phone in ("9876543210", "+91 98765 43210", "+91-9876543210", "(987) 654-3210", "040 2345 6789"):
        assert clean_message(f"call {phone}") == "call [phone]"


def docx_bytes(text):
    d, out = Document(), io.BytesIO()
    d.add_paragraph(text)
    d.save(out)
    return out.getvalue()


LONG = "Skills Python and SQL. Experience of two years as an analyst at a made-up company in Pune, India."


def test_word_and_pdf_files(tmp_path):
    (tmp_path / "r.docx").write_bytes(docx_bytes(f"{LONG}\n" * 10))  # antiword refuses tiny files
    assert "two years" in extract_text("r.docx", docx_bytes(LONG))
    for kind in ("pdf", "doc"):
        subprocess.run(["soffice", "--headless", "--convert-to", kind, "--outdir", str(tmp_path),
                        str(tmp_path / "r.docx")], check=True, capture_output=True)
        assert "two years" in extract_text(f"r.{kind}", (tmp_path / f"r.{kind}").read_bytes())


@pytest.mark.parametrize("data", [b"MZ program", b"%PDF-1.4 broken", b"PK broken", docx_bytes("short")])
def test_bad_files_get_a_clear_message(data):
    with pytest.raises(BadResume):
        extract_text("resume.pdf", data)


def test_document_is_split_by_course():
    sections = kb.split_sections((kb.FOLDER / "alumnx.md").read_text())
    owner = {s["title"].split(" > ")[-1]: s["course"] for s in sections}
    assert owner["Alpha Course"] == "Alpha Course" and owner["Success stories"] == ""
    assert {s["course"] for s in sections if "Curriculum" in s["title"]} == {"Alpha Course", "Beta Course"}
    assert len({s["id"] for s in sections}) == len(sections)


def test_spam_rules():
    assert shield.looks_like_spam("buy now " * 20)
    assert shield.looks_like_spam("a" * 60)
    assert not shield.looks_like_spam("Which course should I pick if I know Python and want an AI job in 2027?")


def test_years_from_the_document_and_from_the_user():
    whole = ACC["content"] + "\nOpen to graduates of 2026 or earlier."
    short = {"course": ACC["course"], "title": "Dates", "content": "It starts on 18 January."}

    def years(reply, asked="", me=""):
        return wrong_facts(reply, [short], topic=asked, asked=asked, document=whole, me=me)
    assert years("The AI FDE Accelerator starts on 18 January 2027.") == []
    assert years("You graduate in 2028, and it is open to graduates of 2026 or earlier.", "I graduate in 2028") == []
    assert years("Your work in 2023 helps.", me="worked at Test Lab in 2023") == []
    assert years("The program starts in 2028.", "I graduate in 2028")
    assert years("The AI FDE Accelerator starts on 18 January 2026.")


def test_document_lines_name_their_course():
    assert lines_with({"money"}, [ACC, MEN], [MEN["course"]]) == [
        "Personalised AI Mentorship: Fee: ₹1,25,000 per participant (₹1,05,932 + 18% GST)"]
    assert len(lines_with({"money"}, [ACC, MEN], [])) == 3


def test_a_framework_shows_its_language_but_not_the_other_way():
    def skills(mine, wanted):
        return score(job({"required_skills": [wanted]}), Profile(skills=[mine]))["parts"]["skills"]
    for mine, wanted in (("React.js", "JavaScript"), ("Node.js", "JavaScript"), ("MySQL", "SQL"),
                         ("PostgreSQL", "SQL"), ("Django", "Python"), ("FastAPI", "Python")):
        assert (skills(mine, wanted), skills(wanted, mine)) == (60, 0), mine


@pytest.mark.parametrize("text, least, most", [
    ("0-2 yrs", 0, 2), ("5+ yrs", 5, 0), ("5-8 yrs", 5, 8), ("Fresher", 0, 1), ("6-12 months", 0.5, 1), ("", 0, 0)])
def test_experience_limits(text, least, most):
    assert (_years(text), _max_years(text)) == (least, most)


def test_too_much_experience_lowers_only_the_experience_points():
    needs = job({"required_skills": ["Python"], "min_years": 0, "max_years": 2})
    parts = [score(needs, Profile(skills=["Python"], experience_years=y))["parts"] for y in (2, 3, 10)]
    assert [p["experience"] for p in parts] == [25, 25, 5] and {p["skills"] for p in parts} == {60}
    senior = Profile(skills=["Python"], experience_years=10)
    assert not broken_must_have(needs, senior)
    intern = job({}, title="AI Engineer Intern")
    assert broken_must_have(intern, senior) and not broken_must_have(intern, senior, wants_junior=True)


def test_cpp_and_csharp_jobs_are_two_jobs():
    base = {"company": "X", "location": "Pune", "skills": "", "experience": "", "mode": ""}
    assert len(merge([base | {"title": "C++ Developer", "link": "https://a.test/1"},
                      base | {"title": "C# Developer", "link": "https://a.test/2"}])) == 2


@pytest.mark.parametrize("line", [
    "Asha Verma | AI Engineer", "Asha Verma", "Name: Asha Verma", "Asha Verma - AI Engineer",
    "AI Engineer | Asha Verma", "Asha Verma asha@example.test +91 98765 43210", "Resume - Asha Verma",
    "ASHA VERMA, B.Tech", "Python Developer\nAsha Verma", "Hyderabad, India\nAsha Verma",
    "Professional Summary\nAsha Verma", "Asha Verma, Kota, Rajasthan"])
def test_the_name_line_is_removed(line):
    text, found = clean_resume(f"{line}\nSkills: Python\nDeclaration by Asha Verma")
    assert "asha" not in text.lower() and "name" in found and "Skills: Python" in text


def test_other_first_lines_are_kept():
    text, _ = clean_resume("Kota, Rajasthan\nPython Developer\nAsha Verma\nSkills\nMachine Learning")
    assert text == "Kota, Rajasthan\nPython Developer\n[name]\nSkills\nMachine Learning"


def test_the_answer_checker_reads_whole_numbers():
    assert said("6 week", "It is a 6-week program.") and not said("6 week", "It runs for 12 weeks until 26 Feb.")
    assert said("20,060", "It costs ₹20,060.") and not said("25,000", "It costs ₹1,25,000.")
