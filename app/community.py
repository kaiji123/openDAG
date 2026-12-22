"""Challenges to a paper or to OpenDAG's record of it, and applications to review them.

Stage one has no accounts and no stored submissions. A completed template is e-mailed to the maintainer
(COMMUNITY_EMAIL, or ALERT_EMAIL), who approves reviewers and assigns challenges by hand; the e-mail is the
only copy. Nothing a person types here is written to the database or the logs.

The first question separates two different problems: the paper may be wrong, or OpenDAG may have misread it.
Only a problem in the paper itself can become a letter to a journal. The letter is assembled from the person's
own answers with no model call, and OpenDAG never submits it anywhere.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import uuid
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from . import arrow_review, db

WHERE = {
    "paper": "The paper itself",
    "record": "OpenDAG's record of it",
    "unsure": "Not sure which",
}
PARTS = {
    "confounding": "Confounding or adjustment",
    "timing": "Timing or follow-up (such as immortal time)",
    "selection": "Who was included",
    "measurement": "How something was measured or defined",
    "analysis": "Statistical analysis",
    "interpretation": "Interpretation or conclusions",
    "extraction": "A number, name or definition OpenDAG got wrong",
    "diagram": "A variable or arrow in the diagram",
    "other": "Something else",
}
DIRECTIONS = {
    "bigger": "Makes the reported association look stronger than it is",
    "smaller": "Makes the reported association look weaker than it is",
    "reverse": "Could change its direction",
    "none": "Probably wouldn't change the main result",
    "unsure": "Not sure",
}
DIRECTION_SENTENCE = {
    "bigger": "This could make the reported association look stronger than it is.",
    "smaller": "This could make the reported association look weaker than it is.",
    "reverse": "This could change the direction of the reported association.",
    "none": "This may not change the main result, but it affects how the study should be read.",
    "unsure": "The likely direction of its effect on the result is unclear.",
}
AI_USE = {
    "none": "No AI tools were used to write this.",
    "wording": "AI tools helped with the wording only.",
    "argument": "AI tools helped find or develop the argument.",
}
EXPERTISE = {
    "epidemiology": "Epidemiology or causal inference",
    "biostatistics": "Biostatistics",
    "clinical": "Clinical medicine",
    "pharmacy": "Pharmacy or pharmacoepidemiology",
    "nursing": "Nursing or allied health",
    "public_health": "Public health",
    "nutrition": "Nutrition",
    "data_science": "Data science or informatics",
    "other": "Other",
}
CAPACITY = {"1": "1 a month", "2-3": "2 to 3 a month", "4+": "4 or more a month"}

FREE_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com", "yahoo.com", "ymail.com",
             "icloud.com", "me.com", "mac.com", "aol.com", "proton.me", "protonmail.com", "pm.me", "gmx.com", "gmx.net",
             "mail.com", "zoho.com", "yandex.com", "qq.com", "163.com", "126.com"}


WHOLE_DATASET = "dataset"      # record_id for a problem with OpenDAG's data in general


class Challenge(BaseModel):
    where: str = Field(default="", max_length=20)
    record_id: str = Field(default="", max_length=40)      # or WHOLE_DATASET
    part: str = Field(default="", max_length=20)
    statement: str = Field(default="", max_length=400)
    quote: str = Field(default="", max_length=300)
    problem: str = Field(default="", max_length=3000)
    impact: str = Field(default="", max_length=1500)
    direction: str = Field(default="", max_length=20)
    correction: str = Field(default="", max_length=1000)
    references: str = Field(default="", max_length=2500)
    name: str = Field(default="", max_length=120)
    email: str = Field(default="", max_length=254)
    role: str = Field(default="", max_length=120)
    institution: str = Field(default="", max_length=200)
    conflicts: str = Field(default="", max_length=1000)
    ai_use: str = Field(default="", max_length=20)
    confirm_read: bool = False
    confirm_privacy: bool = False
    website: str = Field(default="", max_length=200)       # hidden field: only automated forms fill it


class Application(BaseModel):
    name: str = Field(default="", max_length=120)
    email: str = Field(default="", max_length=254)
    institution: str = Field(default="", max_length=200)
    role: str = Field(default="", max_length=120)
    expertise: List[str] = Field(default_factory=list, max_length=len(EXPERTISE))
    specialty: str = Field(default="", max_length=200)
    orcid: str = Field(default="", max_length=60)
    profile: str = Field(default="", max_length=300)
    experience: str = Field(default="", max_length=1500)
    capacity: str = Field(default="", max_length=10)
    conflicts: str = Field(default="", max_length=1000)
    public: bool = False
    confirm: bool = False
    website: str = Field(default="", max_length=200)


class Invalid(ValueError):
    """Answers that need attention, by field name."""

    def __init__(self, fields: Dict[str, str]):
        super().__init__("Some answers need attention.")
        self.fields = fields


# ---------- cleaning and checking ----------

def _line(text: str) -> str:
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", text or "").split())


def _block(text: str) -> str:
    """Keep paragraphs, drop control characters and runs of blank lines."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", (text or "").replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(" ".join(l.split()) for l in text.split("\n"))).strip()


BLOCKS = {"problem", "impact", "correction", "references", "conflicts", "experience"}


def _clean(model):
    data = {k: (_block(v) if k in BLOCKS else _line(v)) if isinstance(v, str) else v for k, v in model.model_dump().items()}
    return type(model)(**data)


def valid_email(text: str) -> bool:
    return bool(re.fullmatch(r"[^@\s<>,;:\"()\[\]]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}", text or "")) and len(text) <= 254


def orcid(text: str) -> Optional[str]:
    """The iD as 0000-0000-0000-000X when its check digit is right (ISO 7064 mod 11-2), else None."""
    m = re.fullmatch(r"(?:https?://)?(?:www\.)?(?:orcid\.org/)?(\d{4})-?(\d{4})-?(\d{4})-?(\d{3}[\dXx])/?", (text or "").strip())
    if not m:
        return None
    digits = "".join(m.groups()).upper()
    total = 0
    for d in digits[:-1]:
        total = (total + int(d)) * 2
    check = (12 - total % 11) % 11
    return "-".join(m.groups()).upper() if digits[-1] == ("X" if check == 10 else str(check)) else None


def _person(m, bad: Dict[str, str]) -> None:
    if len(m.name) < 2:
        bad["name"] = "Add your name."
    if not valid_email(m.email):
        bad["email"] = "Add an email address we can reply to."
    if not m.role:
        bad["role"] = "Add your role, such as “nephrologist” or “PhD student”."
    if not m.conflicts:
        bad["conflicts"] = "List any conflicts of interest, or write “None”."


def check_challenge(raw: Challenge) -> dict:
    """The cleaned challenge with its paper and passage check. Raises Invalid, or LookupError for an unknown paper."""
    ch = _clean(raw)
    bad: Dict[str, str] = {}
    if ch.where not in WHERE:
        bad["where"] = "Choose where the problem is."
    if ch.part not in PARTS:
        bad["part"] = "Choose what kind of problem it is."
    if len(ch.statement) < 10:
        bad["statement"] = "Say in one sentence what you're challenging."
    if len(ch.problem) < 40:
        bad["problem"] = "Explain what's wrong in at least a sentence or two."
    if ch.where == "paper" and len(ch.impact) < 20:
        bad["impact"] = "Explain why it matters for the result."
    if ch.where == "paper" and ch.direction not in DIRECTIONS:
        bad["direction"] = "Choose which way it might shift the result, or “Not sure”."
    if ch.where == "record" and len(ch.correction) < 3:
        bad["correction"] = "Say what the record should say instead."
    if ch.ai_use not in AI_USE:
        bad["ai_use"] = "Choose one."
    _person(ch, bad)
    if not ch.confirm_read:
        bad["confirm_read"] = "Please confirm this before continuing."
    if not ch.confirm_privacy:
        bad["confirm_privacy"] = "Please confirm this before continuing."

    record = None
    if not ch.record_id or (ch.record_id == WHOLE_DATASET and ch.where != "record"):
        bad["record_id"] = "Choose the paper."
    elif ch.record_id != WHOLE_DATASET:
        record = db.get_record(ch.record_id)
        if not record:
            raise LookupError("That paper isn't in OpenDAG.")

    words = len(ch.quote.split())
    passage = None
    if ch.quote:
        ch.quote = ch.quote.strip("“”\"' ")
        if not record:
            bad["quote"] = "Choose the paper this quote comes from."
        elif not 3 <= words <= 20:
            bad["quote"] = f"Quote 3 to 20 words. This has {words}."
        elif not bad:            # the paper is only fetched once everything else is in order
            passage = _find(record, ch.quote)
            if not passage:
                bad["quote"] = ("These words weren't found in the paper's main text. Copy them exactly. "
                                "Text in the abstract, tables and figures can't be checked.")
    elif ch.where == "paper":
        bad["quote"] = "Quote the words you're challenging, so reviewers can find them."
    if bad:
        raise Invalid(bad)
    return {"challenge": ch, "record": record, "passage": passage}


def _find(record: dict, quote: str) -> Optional[dict]:
    try:
        return arrow_review.locate(record, quote)
    except Exception:            # Europe PMC unreachable: say so instead of losing the person's work
        return {"section": "", "checked": ""}


def check_application(raw: Application) -> Application:
    ap = _clean(raw)
    bad: Dict[str, str] = {}
    _person(ap, bad)
    if not ap.expertise or any(e not in EXPERTISE for e in ap.expertise):
        bad["expertise"] = "Choose at least one area."
    if ap.capacity not in CAPACITY:
        bad["capacity"] = "Choose how many you could review."
    if ap.orcid:
        found = orcid(ap.orcid)
        if found:
            ap.orcid = found
        else:
            bad["orcid"] = "That isn't a valid ORCID iD. It looks like 0000-0002-1825-0097."
    if ap.profile and not re.fullmatch(r"https?://[^\s<>\"]+\.[^\s<>\"]+", ap.profile):
        bad["profile"] = "Add a full link, starting with https://."
    if "email" not in bad and not (ap.orcid or ap.profile) and _domain(ap.email) in FREE_MAIL:
        bad["orcid"] = "Add an ORCID iD or a profile link, or use an institutional email, so we can check who you are."
    if not ap.confirm:
        bad["confirm"] = "Please confirm this before applying."
    if bad:
        raise Invalid(bad)
    return ap


def _domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower()


# ---------- the templates ----------

def reference(prefix: str) -> str:
    return f"{prefix}-{dt.datetime.now(dt.timezone.utc):%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"


def _section(title: str, body: str) -> str:
    return f"{title.upper()}\n{body or 'Not given'}\n"


def _citation(paper: dict) -> str:
    bits = [str(paper.get("authors") or "").rstrip(". "), str(paper.get("title") or "").rstrip(". "),
            " ".join(str(x) for x in (paper.get("journal"), paper.get("year")) if x)]
    text = ". ".join(b for b in bits if b) + "."
    return text + (f" doi:{paper['doi']}" if paper.get("doi") else "")


def _reference_list(text: str) -> List[str]:
    return [r for r in (re.sub(r"^\s*(?:\[?\d{1,2}[\].)]|[-•*])\s+", "", l).strip() for l in text.split("\n")) if r]


def challenge_text(checked: dict, ref: str = "", site: str = "") -> str:
    """The completed template: what the person sees before sending, and exactly what is e-mailed."""
    ch, rec, passage = checked["challenge"], checked["record"], checked["passage"]
    paper = (rec or {}).get("paper") or {}
    out = [f"OpenDAG challenge{' ' + ref if ref else ''}\n"]
    out.append(_section("1. Where the problem is", f"{WHERE[ch.where]}\n{PARTS[ch.part]}"))
    if rec:
        where = _citation(paper) + f"\nOpenDAG record: {rec['id']}" + (f"\n{site}/#/record/{rec['id']}" if site else "")
    else:
        where = "The dataset as a whole"
    out.append(_section("2. Paper", where))
    out.append(_section("3. What is being challenged", ch.statement))
    if ch.quote:
        if passage and passage["checked"]:
            note = f"Found in the paper's text{': ' + passage['section'] if passage['section'] else ''}."
        else:
            note = "NOT CHECKED: Europe PMC couldn't be reached. Compare it with the paper."
        out.append(_section("4. Quote from the paper", f"“{ch.quote}”\n{note}"))
    else:
        out.append(_section("4. Quote from the paper", ""))
    out.append(_section("5. What is wrong", ch.problem))
    if ch.where == "record":
        out.append(_section("6. What the record should say", ch.correction))
        if rec:
            out.append(_section("What the record says now", _record_facts(rec)))
    else:
        effect = DIRECTIONS.get(ch.direction, "")
        out.append(_section("6. Why it matters", "\n".join(x for x in (ch.impact, f"Effect on the result: {effect}" if effect else "") if x)))
    out.append(_section("7. Supporting references", "\n".join(_reference_list(ch.references))))
    out.append(_section("8. From", "\n".join(x for x in (ch.name, ch.role, ch.institution and f"{ch.institution} (as typed, not verified)", ch.email) if x)))
    out.append(_section("9. Conflicts of interest", ch.conflicts))
    out.append(_section("10. Use of AI", AI_USE[ch.ai_use]))
    out.append("The sender confirmed that they read the relevant part of the paper and that this contains no patient information.\n")
    out.append("-" * 40 + "\nFOR EACH REVIEWER\nDecision (accept, decline or need more information):\nReason:\nReviewer:\nConflicts of interest:\n")
    return "\n".join(out)


def _record_facts(rec: dict) -> str:
    s = rec.get("study") or {}
    e, o, eff = s.get("exposure") or {}, s.get("outcome") or {}, s.get("reported_effect") or {}
    rows = [("Participants", s.get("sample_size")), ("Follow-up", s.get("follow_up")),
            ("Exposure", ": ".join(x for x in (e.get("name"), e.get("definition")) if x)),
            ("Outcome", ": ".join(x for x in (o.get("name"), o.get("definition")) if x)),
            ("Reported effect", f"{eff.get('measure')} {eff.get('value')} (95% CI {eff.get('ci')})" if eff.get("measure") else "")]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)


def application_text(ap: Application, ref: str = "") -> str:
    domain = _domain(ap.email)
    checks = [f"Email domain: {domain}" + (" (a personal email provider)" if domain in FREE_MAIL else ""),
              f"ORCID: https://orcid.org/{ap.orcid} (valid number; check that the record is theirs)" if ap.orcid else "ORCID: not given",
              f"Profile: {ap.profile}" if ap.profile else "Profile: not given",
              "Institution: typed by the applicant, not verified" if ap.institution else "Institution: none given"]
    return "\n".join([
        f"OpenDAG reviewer application{' ' + ref if ref else ''}\n",
        _section("1. Applicant", "\n".join(x for x in (ap.name, ap.role, ap.institution or "No institution given", ap.email) if x)),
        _section("2. Expertise", "\n".join([EXPERTISE[e] for e in EXPERTISE if e in ap.expertise] + ([ap.specialty] if ap.specialty else []))),
        _section("3. Relevant experience", ap.experience),
        _section("4. Reviews", CAPACITY[ap.capacity]),
        _section("5. Conflicts of interest", ap.conflicts),
        _section("6. Being named", "Happy to be named publicly as a reviewer once approved" if ap.public else "Does not want to be named publicly"),
        "The applicant agreed to declare conflicts, and not to review their own work, their own challenges or papers by close colleagues.\n",
        "-" * 40 + "\nCHECK BEFORE APPROVING\n" + "\n".join(checks) + "\n"])


# ---------- the letter to a journal ----------

def _first_author(paper: dict) -> str:
    names = [a.strip(" .") for a in str(paper.get("authors") or "").split(",") if a.strip(" .")]
    if not names:
        return "the authors"
    surname = names[0].rsplit(" ", 1)[0]
    return surname if len(names) == 1 else f"{surname} et al."


def letter_paragraphs(checked: dict) -> List[str]:
    """The body of the letter, from the person's own answers."""
    ch, rec, passage = checked["challenge"], checked["record"], checked["passage"]
    if ch.where != "paper":
        raise ValueError("A letter is only for a problem in the paper itself. Send problems with the record to OpenDAG.")
    p = rec["paper"]
    when = " in ".join(str(x) for x in (p.get("journal"), p.get("year")) if x)
    published = f", published in {when}" if when else ""
    stop = lambda t: t if t[-1:] in ".?!" else t + "."
    where = f" ({passage['section']})" if passage and passage.get("section") else ""
    note = "" if passage and passage["checked"] else " [Check this quote against the paper.]"
    return ["To the Editor,",
            f"I am writing about “{str(p.get('title') or '').rstrip('.')}” by {_first_author(p)}{published} (reference 1).",
            f"My concern is with this point: {stop(ch.statement)} The relevant passage reads: “{ch.quote}”{where}.{note}",
            *[stop(x) for x in ch.problem.split("\n") if x],
            *[stop(x) for x in ch.impact.split("\n") if x],
            DIRECTION_SENTENCE[ch.direction] + " I would welcome a response from the authors."]


CHECKLIST = [
    "Read the whole paper, including its limitations, corrections and any letters already published about it.",
    "Check the journal's rules for letters: many set a short word limit and only accept them soon after publication. "
    "If the time has passed, consider a commentary or a preprint.",
    "Fill in everything in [square brackets], and check every quote, number and reference yourself.",
    "Agree on the final text with every co-author.",
    "Follow the journal's policy on declaring the use of AI tools.",
    "Submit it yourself through the journal's website. OpenDAG doesn't submit letters or endorse them.",
]


def letter_docx(checked: dict) -> bytes:
    from docx import Document
    from docx.shared import Pt

    ch, paper = checked["challenge"], checked["record"]["paper"]
    body = letter_paragraphs(checked)
    doc = Document()
    doc.styles["Normal"].font.name = "Times New Roman"
    doc.styles["Normal"].font.size = Pt(12)
    doc.core_properties.author = ch.name
    doc.core_properties.title = "Draft letter to the editor"
    doc.core_properties.comments = ""

    def heading(text):
        run = doc.add_paragraph().add_run(text)
        run.bold = True

    heading(f"Comment on “{str(paper.get('title') or '').rstrip('.')}”")
    for text in body:
        doc.add_paragraph(text)
    doc.add_paragraph("\n".join(x for x in (ch.name, ch.role, ch.institution, ch.email) if x))
    heading("Conflicts of interest")
    doc.add_paragraph(ch.conflicts)
    heading("Funding")
    doc.add_paragraph("[Add your funding, or “None”.]")
    heading("Use of AI tools")
    doc.add_paragraph(AI_USE[ch.ai_use] + " The draft was laid out with OpenDAG from the author's own answers.")
    heading("References")
    for i, r in enumerate([_citation(paper), *_reference_list(ch.references)], 1):
        doc.add_paragraph(f"{i}. {r}")
    doc.add_page_break()
    heading("Before you submit (delete this page)")
    for item in CHECKLIST:
        doc.add_paragraph(item, style="List Bullet")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def options() -> dict:
    return {"where": WHERE, "parts": PARTS, "directions": DIRECTIONS, "ai_use": AI_USE,
            "expertise": EXPERTISE, "capacity": CAPACITY}
