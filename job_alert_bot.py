#!/usr/bin/env python3
"""
Job-alert bot — watches target companies' ATS boards and emails you new matches.

Sources supported out of the box:
  Greenhouse · Lever · Ashby · SmartRecruiters · Workable · Personio · Workday
  · Amazon (custom board)

Everything else (Google, Meta, Apple, Netflix, TikTok custom boards) is flagged
and skipped gracefully — extend fetch_custom() when you want them.

Matching keys off THREE things:
  1. role keywords   2. location prefs   3. skills auto-loaded from your resume

It remembers what it has seen (seen_jobs.json) and emails only NEW matches,
attaching the right resume (India-style vs US-style) per job region.

    pip install -r requirements.txt
    python job_alert_bot.py

Fill the CONFIG block + SMTP env vars first. Runs without SMTP too (prints digest).
"""

import base64
import collections
import csv
import hashlib
import html
import io
import json
import os
import random
import re
import smtplib
import ssl
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

import requests

try:                      # optional: without it, challenged boards are reported, not read
    from curl_cffi import requests as _cffi
except ImportError:
    _cffi = None

HERE = Path(__file__).parent

# --------------------------------------------------------------------------- #
# CONFIG
# --------------------------------------------------------------------------- #

CSV_PATH = HERE / "career-pages.csv"
SEEN_PATH = HERE / "seen_jobs.json"
# Per-source posting counts from the last run, so a board that quietly starts
# returning 0 (a redesign broke its parser) gets named in the email instead of
# just shrinking the digest. Committed by CI next to seen_jobs.json.
HEALTH_PATH = HERE / "source_health.json"
HEALTH_MIN_POSTINGS = 5      # only watch sources that used to list at least this many
HEALTH_ALERT_DAYS = 7        # stop repeating a zero alert after a week (assume real)
HEALTH_DROP_RATIO = 0.2      # a fall to <20% of a 20+ board is flagged too

# Point this at your actual resume (.pdf, .txt, or .md). Skills are extracted
# from it automatically, so matching stays in sync when you update the resume.
RESUME_FOR_SKILLS = HERE / "resumes" / "Prakhar_Mittal.pdf"

# Committed snapshot of the skills extracted from the resume. `resumes/` is
# gitignored and the PDFs are far too big for GitHub Actions secrets (48 KB cap),
# so CI has no resume to read — without this it would silently fall back to
# BASE_SKILLS and the skill gate would go slack. Contains skill tokens only, no
# personal detail. Regenerate after editing the resume:  python job_alert_bot.py --dump-skills
SKILLS_SNAPSHOT = HERE / "resume_skills.txt"

# A hit here is decisive: any title carrying one of these ALWAYS reaches the
# digest, provided it clears the hard filters (level, specialisation, freshness,
# location, sponsorship). Profile fit only ranks from here on, it never rejects.
ROLE_KEYWORDS = [
    "frontend", "front end", "front-end", "full stack", "fullstack",
    "full-stack", "software engineer", "senior software",
    "react", "web engineer", "ui engineer", "product engineer", "web",
    "javascript", "typescript", "graphql", "web developer", "software developer",
    # Amazon/Adobe/Workday never say "software engineer": "Software Dev
    # Engineer II", "SDE-II", "Software Development Engineer 3". Without these
    # every Amazon and Adobe engineering role was invisible.
    "software development engineer", "software dev engineer",
    # mid-level IC title at Adobe/Nutanix/Salesforce/Broadcom ("MTS 2")
    "member of technical staff", "ui developer", "next.js", "nextjs",
    "design system",
    # the rest of the frontend family (owner: "everything in frontend")
    "remix", "svelte", "micro-frontend", "micro frontend",
    "web platform", "ux engineer",
    # generic like "software developer" — the smart gate judges the description
    "application developer", "applications developer",
    # Broadcom/VMware never say "software": "Senior Engineer", "Staff Engineer",
    # "R&D Engineer Software 5". Generic, so the description must show the stack.
    "senior engineer", "staff engineer", "lead engineer", "r&d engineer",
    "software engineering",
    # AI product / app-layer roles (owner, 2027-01-01: frontend-first, moving
    # into AI engineering). They qualify through ai_product_evidence(); ML
    # research / training / MLOps stay out (ML_RESEARCH_RE, SPECIALISATION_EXCLUDE).
    "ai engineer", "applied ai", "ai software engineer", "ai developer", "llm engineer",
    "genai engineer", "gen ai engineer", "generative ai engineer", "ai product",
    "founding engineer", "agent engineer", "agents engineer", "ai full stack",
    "ai full-stack", "ai fullstack", "ai application",
    # (Local-language titles — Entwickler, Développeur... — were search terms
    # until 2026-10-06; the owner works in English/Hindi only, so they now
    # EXCLUDE a role instead: see LOCAL_LANGUAGE_TITLE_TERMS.)
]
# Short keywords that must match as whole words: "sde" is inside "Dresden".
ROLE_TOKEN_KEYWORDS = ["sde"]

# Matched as whole TOKENS, not substrings: "intern" must not eat "Internal
# Tools" / "International Payments" (Cohere lost a Toronto full-stack role
# that way), and "vp" must not hit "MVP".
ROLE_EXCLUDE = [
    # never wanted: internships, co-ops, students, associates (owner's call)
    "intern", "internship", "co-op", "coop", "werkstudent", "working student",
    "praktikum", "stagiaire", "alternance", "apprentice", "apprenticeship",
    "associate",
    "director", "recruiter", "head of", "vp",
    # Senior, Staff and SDE II/III are the target band (owner, 2026-10-24);
    # principal/distinguished sit above it
    "principal", "distinguished", "fellow", "fellowship", "architect",
    "qa", "sdet", "data entry",
    # roles whose real skills are SQL, prompts, BI or a low-code platform
    # (owner, 2026-10-24): "AI Trainer - React", "Prompt Engineer", "Power BI"
    "prompt", "prompting", "ai trainer", "ai tutor", "trainer", "tutor", "rlhf",
    "annotator", "annotation", "labeling", "labelling", "evaluator", "sql",
    "bi developer", "power bi", "tableau", "copilot studio", "low-code", "low code",
    "no-code", "power platform", "n8n", "zapier", "make.com", "sharepoint", "wordpress", "drupal", "sitecore",
    "aem", "magento", "pega", "appian", "mulesoft", "servicenow developer",
    "netsuite", "bi", "erp",
    # contract / temp roles are no step up in quality of life
    "contract", "contractor", "freelance", "freelancer", "temporary", "fixed term",
    # never wanted: QA / test / automation roles (owner, 2026-10-06)
    "quality assurance", "quality engineer", "quality engineering", "qe", "test",
    "tests", "tester", "testing", "in test", "qa/qc",
    "embedded", "support engineer", "sales engineer", "solutions engineer",
    "advocate", "evangelist", "devrel",
    # chip-making "front end" is wafer processing / RTL, not web UI — Micron's
    # "Global Front End Planning" and Samsung's "GPU Front-End" slipped through
    "rtl", "asic", "vlsi", "fpga", "silicon", "physical design", "dft", "analog",
    "mixed signal", "wafer", "lithography", "etch", "fab", "front end planning",
    "front-end integration", "front-end design engineer",
    # a grocery or pharmacy "front end" is the checkout lanes (Loblaw's
    # careers sitemap, 2026-12-16: hundreds of "Front End Clerk/Supervisor"
    # roles used up the page-call budget before the software roles)
    "clerk", "cashier", "cashiers", "part time", "part-time", "store manager",
    "department manager", "front end supervisor", "front end manager",
    # below your level (5+ yrs) — keeps new-grad/entry pipelines out of the digest
    "new grad", "new graduate", "graduate", "university grad", "campus",
    "trainee", "junior", "entry level", "entry-level", "graduate program",
    "graduate programme", "data annotation", "early career", "launchpad", "residency",
    "bootcamp",
]
# A title naming a backend language/stack and no frontend term is a backend
# role: "Lead Software Engineer (Java)", "Java Development Lead - VP",
# "Senior Software Engineer - SAP ABAP". "Full Stack Java + React" stays.
LANGUAGE_TITLE_TERMS = ["java", "c++", "c#", ".net", "dotnet", "golang", "go", "scala",
                        "kotlin", "rust", "php", "abap", "sap", "cobol", "ruby", "python",
                        "salesforce", "mainframe", "c/c++", "rails", "ruby on rails", "django",
                        "laravel", "spring", "elixir"]
# Backend is off-profile, but "Software Engineer - Frontend & Backend" is a
# full-stack role: only reject backend when no frontend term rides along.
BACKEND_TERMS = ["backend", "back end", "back-end"]
FRONTEND_TITLE_TERMS = [
    "frontend", "front end", "front-end", "full stack", "fullstack",
    "full-stack", "react", "ui", "web", "javascript", "typescript",
    "design system", "design systems",
]
# Titles that name the frontend / full-stack family outright. Every title
# still has to pass the smart gate (profile_evidence); these only decide how
# strictly — see matches().
EXPLICIT_TITLE_TERMS = FRONTEND_TITLE_TERMS + [
    "product engineer", "next.js", "nextjs", "graphql",
    # Meta's full-stack product role; its page summary is too short to judge
    "software engineer, product", "software engineer - product",
    "software engineer (product)", "product software engineer",
]
# Mobile-only is out (owner, 2026-10-24) unless the title also names web /
# frontend / full-stack work ("Senior Engineer, Web & Mobile").
MOBILE_TITLE_TERMS = ["mobile", "ios", "android", "react native", "flutter", "swift",
                      "xamarin"]

# --- Smart gate (owner, 2026-10-24) ---------------------------------------- #
# Every posting mentions "AI", so loose AI words never qualify a job: AI
# product / app-layer work does, through ai_product_qualifies() (owner,
# 2027-01-01). The stack gate in profile_evidence() passes only when React, TypeScript, Next.js, JavaScript
# or GraphQL is part of the REQUIRED skills or core responsibilities: not a
# nice-to-have, not "work with our frontend team", and not one name in a list
# of alternative languages ("Java, C++, C#, Python, JavaScript or Go" is in
# every Google/Microsoft backend post).
_CORE_STACK_RE = re.compile(r"(?<![a-z0-9.])(react(?:\.?js)?|typescript|next\.?js|javascript"
                            r"|graphql)(?![a-z0-9])")
CORE_STACK_PRETTY = {"react": "React", "reactjs": "React", "react.js": "React",
                     "typescript": "TypeScript", "next.js": "Next.js", "nextjs": "Next.js",
                     "javascript": "JavaScript", "graphql": "GraphQL"}
# Languages that turn a JavaScript mention into a laundry list when 3+ sit near it
_OTHER_LANG_RE = re.compile(r"(?<![a-z0-9])(java|c\+\+|c#|c|python|go|golang|ruby|scala|kotlin"
                            r"|rust|php|objective[\s-]c|swift|perl|haskell|elixir|erlang)(?![a-z0-9+#])")
# A sentence with one of these cues is optional, not required
_OPTIONAL_CUE_RE = re.compile(r"nice[\s-]to[\s-]have|a plus\b|is a plus|are a plus|bonus|preferred|"
                              r"good to have|desirable|advantageous|an advantage|not required|"
                              r"familiarity with|exposure to|would be great|optional|ideally")
# Section headings that start an optional block; it runs to the next heading
_OPTIONAL_HEAD_RE = re.compile(r"(nice[\s-]to[\s-]haves?|bonus points?|preferred qualifications|"
                               r"preferred skills|desired skills|desirable skills|bonus skills|"
                               r"pluses|extra credit|good[\s-]to[\s-]haves?|it'?s a plus if|"
                               r"what would make you stand out|you'?ll stand out if|stand out if)\s*:?")
_SECTION_HEAD_RE = re.compile(r"(responsibilities|requirements|minimum qualifications|"
                              r"basic qualifications|what you'?ll do|what you will do|who you are|"
                              r"what we'?re looking for|about you|benefits|what we offer|about us|"
                              r"compensation|perks|why join|salary|pay range|equal opportunity)\s*:?")
# A posting shorter than this has no real description to judge (Meta's page
# summary, SmartRecruiters' list view): a frontend-family title stands on its
# own there, a generic one can't be confirmed and is dropped.
SHORT_DESC = 300
SHORT_DESC_TITLE_TERMS = [
    "frontend", "front end", "front-end", "full stack", "fullstack", "full-stack", "react",
    "typescript", "javascript", "next.js", "nextjs", "ui engineer", "ui developer",
    "web developer", "web engineer", "software engineer, product", "software engineer - product",
    "software engineer (product)", "product software engineer"]
# Labels for the AI terms a post names (explain_match). Qualifying AI product
# work is judged by ai_product_qualifies() / ai_app_signals() (2027-01-01).
AI_BOOST_TERMS = {
    "llm": "LLM", "llms": "LLM", "large language model": "LLM", "large language models": "LLM",
    "ai agent": "Agents", "ai agents": "Agents", "agentic": "Agents", "llm agents": "Agents",
    "agent framework": "Agents", "agent skills": "Agents",
    "mcp": "MCP", "model context protocol": "MCP", "rag": "RAG",
    "retrieval-augmented": "RAG", "retrieval augmented": "RAG", "ai sdk": "AI SDK",
    "vercel ai sdk": "AI SDK", "langchain": "LangChain", "langgraph": "LangChain",
    "generative ai": "GenAI", "genai": "GenAI", "gen ai": "GenAI",
    # AI-assisted development is part of the owner's skill set
    "claude code": "AI-assisted dev", "cursor ai": "AI-assisted dev", "cursor ide": "AI-assisted dev",
    "github copilot": "AI-assisted dev", "windsurf": "AI-assisted dev",
    "ai-assisted": "AI-assisted dev", "ai assisted": "AI-assisted dev",
}
AI_BOOST_EACH, AI_BOOST_CAP = 4, 12
# Kept for boilerplate_terms(): strong frontend words are a company's real
# stack, never its template.
STRONG_EVIDENCE_TERMS = [
    "frontend", "front end", "front-end", "react", "reactjs", "typescript",
    "next.js", "nextjs", "remix", "svelte", "web components",
    "micro-frontend", "micro-frontends", "micro frontends",
]
# Agency/spam title tells: "Up to £350k", "🚨 Urgent Hiring", "Immediate Joiner".
SPAM_TITLE_RE = re.compile(r"up to [£$€]|[£$€]\s?\d|\d\s?k\s?(?:tc|\+)|urgent|immediate joiner"
                           r"|🚨|hiring now|walk-?in", re.I)
# The owner speaks English and Hindi only (2026-10-06). A role that needs any
# other language is out — said in the title ("Software Engineer, Agent (German
# speaking)"), implied by a local-language title ("Frontend-Entwickler",
# "Développeur Front-End (H/F)"), required in the description ("Fluent in both
# English and French (required)"), or written in it entirely.
OTHER_LANGUAGES = [
    "German", "French", "Spanish", "Portuguese", "Italian", "Dutch", "Flemish", "Swedish",
    "Norwegian", "Danish", "Finnish", "Icelandic", "Polish", "Czech", "Slovak", "Slovenian",
    "Croatian", "Serbian", "Hungarian", "Romanian", "Bulgarian", "Greek", "Turkish", "Russian",
    "Ukrainian", "Lithuanian", "Latvian", "Estonian", "Arabic", "Hebrew", "Farsi", "Persian",
    "Japanese", "Korean", "Mandarin", "Cantonese", "Chinese", "Vietnamese", "Thai",
    "Indonesian", "Bahasa", "Malay", "Tagalog", "Filipino", "Tamil", "Telugu", "Kannada",
    "Malayalam", "Marathi", "Bengali", "Gujarati", "Punjabi", "Odia", "Urdu", "Catalan",
    "Basque", "Swahili", "Deutsch", "Deutschkenntnisse", "Svenska", "Suomi",
]
_LANGS = "|".join(OTHER_LANGUAGES)
_LANG_TITLE_RE = re.compile(
    rf"\b(?:{_LANGS})[\s-]*(?:speak(?:ing|ers?)|fluent|native|language)\b"
    rf"|\b(?:fluent|native|speaking)\s+(?:{_LANGS})\b|\(\s*(?:{_LANGS})\s*\)"
    # "Senior Full Stack Engineer with German (f/m/x)" (Arbeitnow, 2027-01-01)
    rf"|\b(?:with|and|\+)\s+(?:{_LANGS})\b(?!\s+(?:market|customers?|office|team|compan))", re.I)
LOCAL_LANGUAGE_TITLE_TERMS = [
    "entwickler", "softwareentwickler", "software-entwickler", "softwareingenieur",
    "informatiker", "développeur", "developpeur", "ingénieur", "programmeur", "desarrollador",
    "ingeniero", "programador", "ontwikkelaar", "utvecklare", "utvikler", "udvikler",
    "sviluppatore", "programmatore", "h/f", "f/h", "m/f/x",
    # Swedish / Finnish (eligible countries since 2026-10-24)
    "systemutvecklare", "mjukvaruutvecklare", "webbutvecklare", "frontendutvecklare",
    "ohjelmistokehittäjä", "kehittäjä", "ohjelmistosuunnittelija", "ohjelmistoinsinööri",
]
# A language named (case-sensitive: "polish the UI" isn't Polish) in the same
# sentence as a LANGUAGE cue, with no "a plus / nice to have". Generic words
# like "required" don't count alone — Elastic's sanctions boilerplate names
# "Ukrainian" next to "requirements", Doctolib integrates "German" services.
_LANG_NAME_RE = re.compile(rf"\b({_LANGS})\b")
_LANG_NEED_RE = re.compile(r"\b(?:fluent|fluency|native|proficien\w*|business[- ](?:level|fluent)"
                           r"|fließend|verhandlungssicher\w*|sehr gute"
                           r"|mother tongue|spoken|written|speak(?:s|ing|er|ers)?|language skills?"
                           r"|[BC][12])\b", re.I)
_LANG_OPTIONAL_RE = re.compile(r"\b(?:plus|nice[- ]to[- ]have|bonus|advantage|advantageous|preferred"
                               r"|beneficial|desirable|asset|ideally|optional|welcome|appreciated)\b", re.I)
_STOPWORDS = {lang: words.split() for lang, words in {
    "en": "the and with you we our for are will your this that have of to is",
    "de": "und der die das mit für wir sie ist nicht auf zu von eine ein bei oder auch werden du dein deine unsere unser",
    "fr": "et le les des une pour avec vous nous est dans sur du au aux qui votre notre sont être",
    "es": "y el los las con para una que por del tu tus nuestro nuestra somos eres como más",
    "nl": "het een van voor je wij zijn met ook niet jouw onze bij naar wordt worden",
    "it": "il di che per con gli sono della del nel una alla siamo tuo nostro",
    "pt": "os com uma para você nosso nossa são como mais não pelo pela",
    "sv": "och att det som med för på är vi du har till av ett kommer",
    "fi": "ja on että ei se hän kanssa tai sekä jos kun mutta myös olla meillä sinä",
    "pl": "w z na do się jest oraz dla że nie jak",
}.items()}


def needs_other_language(title, desc):
    """Does the role need a language other than English/Hindi?"""
    title = title or ""
    if _LANG_TITLE_RE.search(title):
        return True
    # A local-language title implies the language — unless it is bilingual
    # ("Développeur(-euse) de logiciels III / Software Developer III": Quebec
    # law wants French titles even for English-speaking teams). Then the
    # description decides.
    if (_has_token(title, LOCAL_LANGUAGE_TITLE_TERMS)
            and not _has_token(title, ["engineer", "developer", "software engineer"])):
        return True
    text = desc or ""
    # Language name NEAR a language cue. Bullet lists flatten into 1,000-char
    # "sentences", so proximity — not sentence membership — is the test
    # (Doctolib's "integration with German health services" sat in the same
    # flattened blob as an unrelated "native").
    for m in _LANG_NAME_RE.finditer(text):
        near = text[max(0, m.start() - 60):m.end() + 60]
        around = text[max(0, m.start() - 100):m.end() + 100]
        # "Fluency in German or English" — English alone is enough
        either = re.search(r"\bor\s+English\b|\bEnglish\s+or\b", near)
        if _LANG_NEED_RE.search(near) and not _LANG_OPTIONAL_RE.search(around) and not either:
            return True
    words = re.findall(r"[a-zà-ÿäöüßåøæœçñąćęłńóśźż]+", text.lower())
    if len(words) >= 40:                          # written mostly in another language
        counts = collections.Counter(words)
        score = {lang: sum(counts[w] for w in sw) for lang, sw in _STOPWORDS.items()}
        other = max(v for k, v in score.items() if k != "en")
        if other >= 12 and other > 1.5 * score["en"]:
            return True
    return False


# Gulf employers post roles reserved for their own citizens ("Network Engineer
# (UAEN only)", "Specialist UI Design (UAE National)", Emiratisation
# programmes). The owner isn't a Gulf national, so those are dead leads. Plain
# "we support Emiratisation" boilerplate doesn't count — the description test
# needs "only" / "reserved" / "restricted" next to the nationality.
_GULF = r"(?:UAE|Emirati|Saudi|Omani|Qatari|Kuwaiti|Bahraini)"
_NATIONALS_TITLE_RE = re.compile(
    rf"\bUAENs?\b|\b{_GULF}\s+nationals?\b|\bEmiratis?\b|\bEmirati[sz]ation\b|\bSaudi[sz]ation\b"
    r"|\bnationals?\s+only\b|\(\s*nationals?\s*\)|\bNafis\b", re.I)
_NATIONALS_DESC_RE = re.compile(
    rf"\b(?:only|exclusively|solely)\s+(?:for\s+|to\s+|open\s+to\s+)?{_GULF}\s+nationals?\b"
    rf"|\b{_GULF}\s+nationals?\s+(?:candidates\s+)?only\b"
    rf"|\b(?:open|restricted|reserved|limited|available)\s+(?:only\s+)?(?:to|for)\s+{_GULF}\s+nationals?\b",
    re.I)


def nationals_only(title, desc):
    """Is the role reserved for UAE / Gulf citizens?"""
    return bool(_NATIONALS_TITLE_RE.search(title or "") or _NATIONALS_DESC_RE.search(desc or ""))


# Roles that need a citizenship or a security clearance are out (owner,
# 2026-10-24): defence and government work in Germany ("Sicherheitsüberprüfung"),
# Canada ("Reliability Status", "Secret clearance") and US export-control jobs.
_CITIZEN = r"(?:u\.?s\.?|us|american|canadian|german|eu|e\.u\.|swedish|finnish|british|uk|nato)"
_CLEARANCE_RE = re.compile(
    rf"\bmust\s+(?:be|hold)\s+(?:a\s+|an\s+)?{_CITIZEN}?\s*(?:citizen|citizenship|national)\b"
    rf"|\b(?:{_CITIZEN}\s+)?citizenship\s+(?:is\s+)?(?:required|mandatory|needed|a\s+must)\b"
    r"|\b(?:requires?|requiring)\s+(?:\w+\s+){0,2}citizenship\b"
    r"|\bonly\s+(?:open|available)\s+to\s+(?:\w+\s+){0,2}citizens\b"
    r"|\bsecurity\s+clearance|\bclearance\s+(?:is\s+)?(?:required|needed)\b"
    r"|\b(?:active|current|valid)\s+(?:\w+\s+){0,2}clearance\b|\bts/sci\b|\btop\s+secret\b"
    r"|\b(?:obtain|maintain|hold|eligible\s+for)\s+(?:a\s+|an\s+)?(?:\w+\s+){0,2}clearance\b"
    r"|\breliability\s+status\b|\b(?:sc|dv|nv1|nv2|secret)\s+clearance\b|\bnato\s+secret\b"
    r"|\bsicherheitsüberprüfung|\bsicherheitsueberpruefung|\bsecurity\s+vetting\b"
    # ITAR only as a requirement: Google lists "compliance frameworks such as
    # FedRAMP, IL5, or ITAR" as experience
    r"|\bsubject\s+to\s+itar\b|\bitar[\s-](?:controlled|restricted|requirements?\s+apply)"
    r"|\bu\.?s\.?\s+persons?\b", re.I)
_CLEARANCE_TITLE_RE = re.compile(r"\b(?:cleared|clearance|ts/sci|top secret|secret)\b", re.I)
# "No security clearance required" must not trip the same words
_CLEARANCE_NEGATED_RE = re.compile(
    r"\b(?:no|not|without|doesn'?t|does\s+not|don'?t|do\s+not)\s+(?:\w+\s+){0,3}"
    r"(?:security\s+clearance|clearance|citizenship)(?:\s+(?:is\s+)?(?:required|needed))?", re.I)


def needs_citizenship_or_clearance(title, desc):
    """Does the role need a citizenship or a security clearance?"""
    if _CLEARANCE_TITLE_RE.search(title or ""):
        return True
    return bool(_CLEARANCE_RE.search(_CLEARANCE_NEGATED_RE.sub(" ", desc or "")))


# Level-1 titles are entry level: "Software Engineer I", "SDE-1", "SDE I".
LEVEL_ONE_RE = re.compile(r"\b(?:engineer|developer|sde|mts|technologist)[\s-]*(?:i|1)\b(?![-.]?\d)")

# Function words: "Product Manager" / "Engineering Manager" / "Sales Lead" are
# out, but "Sr Software Engineer II - Ads Manager (Front End)" (Instacart,
# Canada) is an IC engineering role about a product called Ads Manager. So
# these only reject when the title has no "engineer"/"developer" token —
# "engineering" deliberately doesn't count, so Engineering Manager stays out.
FUNCTION_EXCLUDE = ["manager", "mgr", "management", "sales", "marketing", "support",
                    "recruiting", "designer", "researcher", "scientist",
                    "analyst", "consultant", "writer", "specialist"]
SENIORITY_HINTS = ["senior", "sr.", "staff", "lead", "5+ years", "6+ years",
                   "7+ years", "8+ years"]
REQUIRE_SENIORITY = False

# --- Profile fit weighting ------------------------------------------------- #
# A bare "software engineer" title matches half the internet, which is how
# GPU/Kafka/security roles kept surfacing. Weight the frontend stack heavily and
# require a minimum score, so the digest ranks by how much a role looks like YOU.
CORE_WEIGHT = 6         # every core term is worth the same — all-or-nothing
CORE_TERMS = {t: CORE_WEIGHT for t in [
    "frontend", "front end", "front-end", "react", "reactjs",
    "typescript", "javascript", "next.js", "nextjs",
    "ui engineer", "web engineer", "web", "html", "css",
    "tailwind", "redux", "web performance", "core web vitals",
    "accessibility", "a11y", "design system", "ssr",
    "full stack", "fullstack", "full-stack", "product engineer",
    "graphql", "apollo federation",
    "remix", "svelte", "web components", "micro-frontend",
    "micro-frontends", "micro frontends",
]}
SUPPORTING_TERMS = {    # true but not differentiating — mild credit only
    "apollo": 2, "node": 2, "node.js": 2, "jest": 1,
    "storybook": 1, "playwright": 1, "cypress": 1, "vite": 1, "webpack": 1,
    "i18n": 1, "seo": 1,
    "zustand": 2, "react query": 2, "tanstack": 2, "pwa": 2, "webgl": 1,
    "three.js": 1, "d3": 1, "gatsby": 2, "electron": 1,
    # (AI terms moved to AI_BOOST_TERMS on 2026-10-24: they rank, never qualify)
}
TITLE_WEIGHT = 3        # a term in the title counts far more than in the body
# NOTE: fit_score no longer gates anything — a ROLE_KEYWORDS title always wins
# through. It exists purely to ORDER the digest, best match first. If volume
# ever gets uncomfortable, reinstating a floor here is the cleanest lever.

# Specialisations you would not realistically win — these outrank a generic
# "Software Engineer" title match, so they are rejected outright. Skipped when
# the title is explicitly frontend: "Frontend Infrastructure", "Design Systems
# Engineer" and "Full-Stack, Storage Platform" are squarely in profile.
SPECIALISATION_EXCLUDE = [
    "machine learning", " ml ", "ml engineer", "deep learning", "nlp",
    "data engineer", "data scientist", "data platform", "analytics engineer",
    "security engineer", "security software", "cryptograph", "malware",
    "infrastructure", "site reliability", " sre", "devops", "platform engineer",
    "network", "kernel", "compiler", "database", "distributed systems",
    "storage", "gpu", "hpc", "hardware", "firmware", "robotics",
    "blockchain", "solidity", "protocol engineer", "quantitative",
    "systems engineer", "cloud engineer", "observability engineer",
    # data/ML research and ops (owner, 2026-10-24)
    "research", "applied scientist", "mlops", "llmops", "ai/ml", "data engineering",
    "reliability engineer", "dev ops", "release engineer", "build engineer",
    "cloud security", "product security", "security assurance", "application security",
    "security lead", "data pipeline",
    # hardware "product engineers" (NVIDIA's "Mechanical Product Engineer")
    "mechanical", "electrical", "manufacturing", "thermal", "process engineer",
    "system software", "systems software", "device driver", "gpu driver", "cuda driver",
    "kernel driver", "automotive", "autosar",
]

# --- Freshness ------------------------------------------------------------- #
# Only alert on recently-posted roles; anything older has usually moved on.
# Every ATS here exposes a real posted date (verified 100% coverage), so this is
# reliable. Set to 3 so each run only surfaces genuinely brand-new postings —
# note this is much narrower than the 6h schedule needs, so most runs send
# nothing. Raise to 7/14/45 if the digest feels too quiet.
MAX_AGE_DAYS = 3
# The FIRST time a company is checked, everything it lists is new to the owner,
# so its matches are shown regardless of age, once. Without it,
# long-open roles at a newly added company — Meta's "Software Engineer,
# Product" in London has been open since 2025 — would never be alerted.
# "<Company>:__checked__" in seen_jobs.json marks it done. Boards that page
# newest-first (Microsoft, Apple, Oracle, Goldman) only reach their own cutoff.
BACKFILL_DAYS = 10_000   # i.e. no age limit — the board still lists the role
# Bumped on 2026-10-24 when the matching rules and regions changed, and again
# on 2026-10-25 when UK/Europe/APAC/UAE were restored, so every
# board re-backfills once: roles that match only under the new rules (Staff
# titles, NVIDIA beyond its first 600, DoorDash Canada/India) get alerted.
# Roles already alerted stay deduped by their own keys.
CHECKED_MARK = "__checked_2027-01-01__"
# A board that was blocked or broken (Workday's bot check, an error, a parser
# that silently returned 0) misses every role posted while it was down: once
# it answers again, MAX_AGE_DAYS alone would show only the last 3 days. So a
# returning board is judged over the whole gap since its last good read
# (source_health.json ok_at / nonzero_at) — capped, since a board down for
# months would otherwise flood the digest with roles long filled. Roles
# already alerted stay deduped by seen_jobs.json.
CATCHUP_MAX_DAYS = 30
# Rows that just got a fetcher or moved to a new source were marked checked
# while they returned nothing (a "custom" row with no fetcher still counts as
# checked), so they would never show the roles already open. Each name here
# gets one first check — every open matching role, any age — under the mark;
# add rows (and bump the mark) whenever a row's source changes.
RECHECK_MARK = "__source_2026-12-16__"
RECHECK = {"Kinaxis", "Co-operators", "Criteo", "Manulife", "Upgrade (acquired Uplift)",
           "LayerZero Labs", "AlphaGrep", "ServiceNow"}

# --- Experience band ------------------------------------------------------- #
# 3-7 years is the *ideal* overlap, not a hard requirement: a role that overlaps
# earns EXP_BONUS toward its fit score and ranks higher, but one that doesn't is
# still shown. Only a clearly out-of-reach ask (EXP_HARD_MAX+) is rejected, and
# roles that state no range at all are always kept.
EXP_MIN_YEARS = 3
EXP_MAX_YEARS = 7
EXP_BONUS = 6           # same as one core term — a real signal, not decisive
# Anything asking for MORE than EXP_HARD_MAX is rejected outright. Staff is in
# the target band since 2026-10-24 and Staff posts usually say "8+ years", so
# 8 passes and "10+ years" does not. Roles stating no range are still kept.
EXP_HARD_MAX = 8
# An unlevelled title whose only ask is 0-2 years is a junior role.
EXP_JUNIOR_MAX = 2

# --- Visa sponsorship ------------------------------------------------------ #
# Drop posts that explicitly rule out sponsoring. Phrased as regexes because
# "we DO offer sponsorship" must not trip the same words.
NO_SPONSORSHIP_RE = [
    re.compile(p) for p in [
        r"\b(?:do(?:es)?\s+not|don'?t|cannot|can'?t|unable\s+to|not\s+able\s+to|"
        r"no(?:t)?\s+in\s+a\s+position\s+to)\s+(?:\w+\s+){0,3}sponsor",
        r"\bno\s+(?:visa\s+|immigration\s+|employment\s+)?sponsorship",
        r"\bsponsorship\s+is\s+not\s+(?:available|offered|provided)",
        r"\bwithout\s+(?:the\s+need\s+for\s+)?(?:visa\s+|current\s+or\s+future\s+)?"
        r"(?:employment\s+)?sponsorship",
        r"\bnot\s+(?:currently\s+)?(?:offer|provide|support)(?:ing)?\s+"
        r"(?:\w+\s+){0,3}sponsorship",
        r"\bwe\s+are\s+unable\s+to\s+(?:provide|offer)\s+(?:\w+\s+){0,3}sponsor",
    ]
]

# Single source of truth for "where is this job": the location gate accepts
# any of these and region_for() files the role under the matching region.
# Matched as whole TOKENS — substring matching let "india" hit "Indiana".
# Owner's target regions (2026-10-25): India, Canada, Germany, Sweden, Finland,
# the UK, Ireland and western/northern Europe (NL, FR, ES, PT, IT, DK, NO, BE,
# AT, CH, LU), Australia, Singapore, Hong Kong and the UAE, plus remote roles
# open to any of them. Eastern Europe (incl. Poland), the Baltics, Greece,
# Malta, Cyprus and Iceland are out (owner, 2026-10-25). Avoided on purpose
# because they collide with US places: cambridge, athens, birmingham, reading,
# oxford, victoria. ISO-3 codes cover Amazon ("IND", "DEU", "GBR").
REGION_KEYWORDS = {
    "india": [
        "india", "ind", "delhi", "new delhi", "ncr", "noida", "gurgaon",
        "gurugram", "bengaluru", "bangalore", "hyderabad", "mumbai", "pune",
        "chennai", "kolkata", "ahmedabad", "jaipur", "kochi", "cochin",
        "coimbatore", "chandigarh", "mohali", "indore", "thiruvananthapuram",
        "trivandrum", "nagpur", "vadodara", "visakhapatnam", "bhubaneswar",
        "karnataka", "telangana", "maharashtra", "tamil nadu", "haryana",
        "uttar pradesh", "kerala", "gujarat", "west bengal", "gandhinagar", "gift city",
        "hyderbad",                       # DoorDash India's own typo
    ],
    "canada": [
        "canada", "toronto", "waterloo", "kitchener", "ottawa", "vancouver",
        "burnaby", "montreal", "montréal", "calgary", "edmonton", "winnipeg",
        "halifax", "mississauga", "markham", "quebec", "québec", "ontario",
        "british columbia", "alberta", "nova scotia", "manitoba",
        "saskatchewan", "new brunswick", "victoria, bc", "richmond, bc",
        # province codes as SuccessFactors ("London, ON, CA") and Job Bank
        # ("Dundas (ON)") write them - "London, ON" is Ontario, not the UK
        "on, ca", "bc, ca", "qc, ca", "ab, ca", "mb, ca", "sk, ca", "ns, ca", "nb, ca",
        "nl, ca", "pe, ca", "(on)", "(bc)", "(qc)", "(ab)", "(mb)", "(sk)", "(ns)", "(nb)",
        "(nl)", "(pe)",
    ],
    "germany": [
        "germany", "deu", "deutschland", "berlin", "munich", "münchen", "muenchen",
        "hamburg", "frankfurt", "cologne", "köln", "koeln", "düsseldorf", "dusseldorf",
        "duesseldorf", "stuttgart", "leipzig", "dresden", "nuremberg", "nürnberg",
        "nuernberg", "hannover", "karlsruhe", "bonn", "regensburg", "würselen",
        "wuerselen", "aachen", "heidelberg", "mannheim", "darmstadt", "bremen",
        "dortmund", "freiburg", "potsdam", "walldorf", "erlangen", "ingolstadt",
        "wolfsburg", "bavaria", "bayern", "baden-württemberg", "hesse", "hessen",
    ],
    "sweden": [
        "sweden", "swe", "sverige", "stockholm", "gothenburg", "göteborg", "goteborg",
        "malmö", "malmo", "lund", "uppsala", "linköping", "linkoping", "västerås",
        "umeå", "kista", "solna", "karlskrona",
    ],
    "finland": [
        "finland", "suomi", "helsinki", "espoo", "tampere", "oulu", "turku", "vantaa",
        "jyväskylä", "jyvaskyla",
    ],
    # UK, Ireland and western/northern Europe (restored 2026-10-25)
    "europe": [
        "united kingdom", "uk", "england", "scotland", "wales", "northern ireland",
        "great britain", "gbr", "london", "manchester", "edinburgh", "glasgow", "bristol",
        "leeds", "belfast", "cardiff", "sheffield", "newcastle", "nottingham", "brighton",
        "ireland", "irl", "dublin", "cork", "galway", "limerick",
        "netherlands", "nederland", "noord-holland", "zuid-holland", "nld", "amsterdam", "rotterdam", "utrecht", "eindhoven", "the hague",
        "delft", "france", "fra", "paris", "lyon", "toulouse", "marseille", "lille",
        "nantes", "bordeaux", "grenoble", "sophia antipolis", "spain", "esp", "madrid",
        "barcelona", "valencia", "malaga", "málaga", "seville", "sevilla", "bilbao",
        "portugal", "prt", "lisbon", "lisboa", "porto", "braga", "italy", "ita", "milan",
        "milano", "rome", "roma", "turin", "torino", "bologna", "denmark", "dnk",
        "copenhagen", "aarhus", "norway", "oslo", "trondheim", "belgium", "brussels",
        "antwerp", "ghent", "austria", "vienna", "wien", "graz", "linz", "switzerland",
        "zurich", "zürich", "geneva", "genève", "lausanne", "basel", "bern", "luxembourg",
    ],
    # Australia, Singapore, Hong Kong (restored 2026-10-25)
    "apac": [
        "australia", "aus", "sydney", "melbourne", "brisbane", "perth", "adelaide",
        "canberra", "new south wales", "queensland", "singapore", "sgp", "hong kong",
        "hkg", "kowloon", "apac", "asia pacific",
    ],
    # UAE / Dubai (restored 2026-10-25); nationals-only roles are still dropped
    "uae": ["uae", "united arab emirates", "dubai", "abu dhabi", "sharjah", "ajman",
            "ras al khaimah", "ras al-khaimah", "fujairah", "al ain", "u.a.e"],
}
LOCATION_KEYWORDS = [k for ks in REGION_KEYWORDS.values() for k in ks]
# Umbrella areas that contain an eligible country: "Remote - Europe", "EMEA",
# "DACH", "Nordics", "North America" (Canada). They count only when no
# ineligible place is named next to them — "London, EMEA" is a UK role.
REMOTE_AREA_TERMS = ["europe", "emea", "eu", "eea", "european union", "dach", "nordics",
                     "nordic", "north america"]
# Fully-remote-anywhere roles are welcome, but these words are weak: "Anywhere
# in the United States" is still US-only. So they pass only when no
# LOCATION_EXCLUDE term is present — unlike LOCATION_KEYWORDS, which win.
REMOTE_ANYWHERE = ["worldwide", "anywhere", "global", "globally",
                   "work from anywhere", "any location", "fully remote"]
ALLOW_REMOTE = True

# Not eligible to work there, so a role tied ONLY to these is dead on arrival
# even when it says "Remote" — "Remote - USA" is still US-only.
LOCATION_EXCLUDE = [
    # bare "us" is safe now matching is token-based, and catches the
    # "US, CA, Remote" / "Remote (US)" strings that used to pass as remote
    "us", "united states", "usa", "u.s.", "us-remote", "remote-us", "remote - us",
    "remote, us", "us remote", "america", "americas", "latam", "brazil",
    "mexico", "argentina", "colombia", "chile", "japan",
    "new zealand", "china", "korea", "philippines", "vietnam", "indonesia",
    "israel", "taiwan", "malaysia", "thailand", "saudi", "qatar",
    # US states/cities that show up as bare location strings
    "california", "new york", "washington", "texas", "massachusetts",
    "illinois", "colorado", "georgia", "arizona", "oregon", "seattle",
    "san francisco", "sunnyvale", "mountain view", "palo alto", "austin",
    "chicago", "boston", "atlanta", "denver", "los angeles", "san jose",
    "bay area", "nyc", "remote us",
    # outside the target regions (owner, 2026-10-25): eastern Europe incl. Poland,
    # the Baltics, Greece, Malta, Cyprus, Iceland, non-EU Europe, the rest of the
    # Gulf, Africa, South Asia beyond India ("athens" alone is often Georgia, US)
    "poland", "pol", "warsaw", "warszawa", "krakow", "kraków", "wroclaw", "wrocław",
    "gdansk", "gdańsk", "poznan", "poznań", "lodz", "łódź", "katowice", "czech",
    "czechia", "cze", "prague", "praha", "brno", "romania", "rou", "bucharest", "cluj",
    "iasi", "iași", "timisoara", "estonia", "tallinn", "tartu", "latvia", "riga",
    "lithuania", "vilnius", "kaunas", "hungary", "budapest", "greece", "grc", "athens",
    "thessaloniki", "bulgaria", "sofia", "plovdiv", "slovakia", "bratislava", "slovenia",
    "ljubljana", "croatia", "zagreb", "malta", "cyprus", "limassol", "nicosia",
    "iceland", "reykjavik", "serbia", "belgrade", "albania", "tirana", "turkey",
    "istanbul", "ukraine", "kyiv", "armenia", "yerevan", "kuwait", "bahrain", "oman",
    "riyadh", "doha", "south africa", "egypt", "cairo", "nigeria", "kenya", "pakistan",
    "karachi", "lahore", "sri lanka", "bangladesh",
]

# Base skills (used if no resume file is found). The resume extends this set.
# (Bare "ai" was dropped on 2026-10-24: every posting says it.)
BASE_SKILLS = [
    "react", "next.js", "nextjs", "typescript", "javascript", "node",
    "graphql", "apollo", "frontend", "design system", "java", "docker",
    "kubernetes", "llm", "rag", "mcp", "html", "css",
    # AI-assisted development (owner, 2026-10-06)
    "claude code", "cursor", "github copilot", "windsurf", "ai-assisted",
]
SKILL_MIN = 2  # no longer a gate — resume-skill hits are ranking credit in
               # fit_score(). Kept as the knob if you reinstate a hard floor.

# Vocabulary the resume parser looks for (single source of truth for "a skill").
SKILL_VOCAB = sorted(set(BASE_SKILLS + [
    "vue", "angular", "svelte", "redux", "zustand", "tailwind", "css", "html",
    "webpack", "vite", "jest", "cypress", "playwright", "storybook",
    "web performance", "accessibility", "a11y", "micro-frontend", "ssr",
    "python", "go", "golang", "rust", "kotlin", "spring", "microservices",
    "rest", "grpc", "kafka", "postgres", "postgresql", "mongodb", "redis",
    "aws", "gcp",
    "azure", "terraform", "ci/cd", "system design", "apollo federation",
    "langchain", "vector", "embeddings", "openai", "anthropic",
    "context engineering", "model routing",
    # from the resume: languages/data, AI-eng, and web-platform terms
    "sql", "django", "pgvector", "sqlalchemy",
    "agentic", "rag pipeline", "llm application", "prompt engineering",
    "model context protocol", "ollama", "gemini",
    "core web vitals", "lcp", "inp", "seo", "i18n", "internationalization",
    "web vitals", "code splitting", "server components", "react testing library",
    "github actions", "splunk", "grafana", "observability",
    "graphql federation", "apollo client", "node.js",
    # added from the October 2026 resume
    "tanstack query", "tanstack", "agent skills", "ai agents", "vercel ai sdk",
    "ai sdk", "html5", "css3", "tailwind css", "wcag", "screen readers", "oauth",
    "code-splitting", "mcp server", "mcp servers", "llm pipeline",
]))

# Digest order is REFERRAL first, then score; regions only label each role.
REGION_ORDER = ["india", "canada", "germany", "sweden", "finland", "europe", "apac", "uae",
                "remote", "default"]
REGION_LABELS = {
    "india": "India", "canada": "Canada", "germany": "Germany", "sweden": "Sweden",
    "finland": "Finland", "europe": "UK & Europe", "apac": "Australia · Singapore · Hong Kong",
    "uae": "UAE / Dubai", "remote": "Remote", "default": "Other",
}

# Strong referrals (owner, 2026-10-24): tagged REFERRAL and listed first.
# Matched against the CSV `company` column, case-insensitive. REFERRAL_GROUP
# maps companies owned by one of them: Wolt and Deliveroo are DoorDash's,
# VMware is Broadcom's — check the referrer can submit there before relying on it.
STRONG_REFERRALS = {"broadcom", "nvidia", "doordash"}
REFERRAL_GROUP = {"wolt": "DoorDash", "deliveroo": "DoorDash", "vmware": "Broadcom"}
# The wider referral network: a ★ and a small score bump, no pinning.
REFERRAL_NETWORK = {"google", "workday", "apple", "microsoft", "uber", "nutanix",
                    "coinbase", "linkedin"}
NETWORK_BONUS = 5

# India roles count only at companies that plausibly pay 50 LPA+ for a senior
# frontend/full-stack engineer (owner, 2026-10-24). Salaries are rarely posted,
# so the CSV `pay_tier` column carries it: top (big tech, top trading firms,
# frontier AI), high (well-funded product companies), mid (decent but rarely
# 50 LPA in India), low (bank / financial-services GCCs, IT services).
INDIA_PAY_TIERS = {"top", "high"}
# "lead" (owner, 2026-12-16): banks, card networks and Sprinklr pay 50 LPA+ in
# India only from Lead / Staff / VP up (levels.fyi: Visa Staff ~57L, Goldman
# VP ~67L, JPMorgan VP ~60L, Morgan Stanley VP ~58L, Mastercard Lead ~49L,
# Sprinklr Lead ~70L; their Senior levels sit at 30-45L). Their India roles
# count only when the title carries one of these levels.
LEAD_LEVEL_TERMS = ["lead", "staff", "vice president", "vp", "senior staff", "lead product engineer"]
PAY_TIER_BONUS = {"top": 10, "high": 6, "lead": 4, "mid": 2, "low": 0}

RESUME_FILE = "resumes/Prakhar_Mittal.pdf"     # one resume for every region now
# Country names as boards' location facets spell them (Workday filter)
ELIGIBLE_COUNTRIES = [
    "India", "Canada", "Germany", "Sweden", "Finland", "United Kingdom", "Ireland",
    "Netherlands", "France", "Spain", "Portugal", "Italy", "Denmark", "Norway", "Belgium",
    "Austria", "Switzerland", "Luxembourg", "Australia", "Singapore", "Hong Kong",
    "United Arab Emirates"]

SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
EMAIL_TO  = os.getenv("EMAIL_TO", SMTP_USER)

REQUEST_TIMEOUT = 25
# Pause between boards, per worker: a random 0.5-2.5 s rather than a fixed
# beat, so request timing has no machine-regular rhythm. Patience only; the
# bot never disguises itself or works around a block.
BOARD_PAUSE = (0.5, 2.5)
FETCH_WORKERS = 8      # boards fetched concurrently (distinct hosts)

# Paging caps. Workday is limited to 20 rows/request by the API, so a 2,000-role
# board like NVIDIA costs 100 round-trips — bound it. Boards return newest first,
# and MAX_AGE_DAYS is 3, so the tail is stale anyway.
WORKDAY_MAX_POSTINGS = 600
SMARTRECRUITERS_MAX_POSTINGS = 600
# Self-hosted boards. The newest-first ones (Microsoft, Apple, Oracle, Goldman)
# also stop at the freshness cutoff, so these only bound a pathological run.
EIGHTFOLD_MAX_POSTINGS = 600
APPLE_MAX_PAGES = 40
ORACLE_MAX_POSTINGS = 600
TIKTOK_MAX_POSTINGS = 6000
DEEL_MAX_POSTINGS = 200
SEA_MAX_POSTINGS = 2500
DEUTSCHEBANK_MAX_POSTINGS = 1000
PHENOM_MAX_POSTINGS = 600

# Workday needs per-company host + site. Add rows here, OR just put the company's
# *.myworkdayjobs.com careers URL in career-pages.csv and the parser resolves it.
# Find them by opening the company's Workday careers page: the URL looks like
#   https://{tenant}.{dc}.myworkdayjobs.com/{lang}/{SITE}
WORKDAY_BOARDS = {
    "NVIDIA": ("nvidia.wd5.myworkdayjobs.com", "NVIDIAExternalCareerSite"),
    # "Adobe": ("adobe.wd5.myworkdayjobs.com", "external_experienced"),
    # "Snowflake": ("snowflake.wd1.myworkdayjobs.com", "Snowflake_Careers"),
    # add more as you confirm them...
}

UA = {"User-Agent": "personal-job-alert-bot/2.0",
      "Accept": "application/json"}


# --------------------------------------------------------------------------- #
# Resume -> skills
# --------------------------------------------------------------------------- #

def read_resume_text(path: Path) -> str:
    if not path.exists():
        return ""
    if path.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader
            return " ".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages)
        except Exception as e:
            print(f"  (couldn't parse PDF resume: {e})")
            return ""
    return path.read_text(encoding="utf-8", errors="ignore")


def _skill_pattern(skill):
    """Match a skill as a whole token, not a substring.

    Plain `"ai" in text` fires on "email"/"available"/"maintain", "go" on "good",
    and "rest" on "interest" — which let unrelated roles clear SKILL_MIN. Guard
    both sides with alphanumerics only, so "node" still matches "Node.js" and
    "java" correctly does NOT match "javascript".
    """
    return re.compile(r"(?<![a-z0-9])" + re.escape(skill.lower()) + r"(?![a-z0-9])")


_token_re = lru_cache(maxsize=None)(_skill_pattern)


def _has_token(text, terms):
    """Whole-token version of _has_any — same guard as skills use."""
    t = (text or "").lower()
    return any(_token_re(term).search(t) for term in terms)


def _role_title(title):
    """Does the title name a role we search for at all?"""
    return _has_any(title or "", ROLE_KEYWORDS) or _has_token(title or "", ROLE_TOKEN_KEYWORDS)


def _role_excluded(title):
    """Level/function filter shared by matches() and the detail fetchers."""
    t = title.lower().replace("member of technical staff", "mts")
    t = re.sub(r"\bweb\s?3\b", "blockchain", t)       # "Web 3 Wallet" is crypto, not web dev
    if _has_token(t, ROLE_EXCLUDE):
        return True
    # "Backend Developer (TypeScript)" is a Node backend: a language alone
    # doesn't make a backend title full-stack, a UI term does
    if _has_token(t, BACKEND_TERMS) and not _has_token(
            t, [x for x in FRONTEND_TITLE_TERMS if x not in ("javascript", "typescript")]):
        return True
    # A backend language in the title needs a real frontend technology beside
    # it: "Java + React.js" stays, "Java Full Stack Developer" (Philips) goes —
    # "full stack" alone doesn't make a Java-titled role frontend work.
    if (_has_token(t, LANGUAGE_TITLE_TERMS)
            and not _has_token(t, FRONTEND_ONLY_TITLE_TERMS)):
        return True
    if _has_token(t, DOTNET_TERMS):                      # ".Net/React Full Stack" too
        return True
    # mobile-only: "Senior React Native Engineer", "Software Engineer, iOS",
    # "Senior Frontend Developer (React Native)" — React Native is mobile unless
    # the title also says web; other mobile words yield to frontend/full-stack
    if _has_token(t, ["react native"]) and not _has_token(t, ["web"]):
        return True
    if (_has_token(t, MOBILE_TITLE_TERMS)
            and not _has_token(t, ["web", "frontend", "front end", "front-end", "full stack",
                                   "fullstack", "full-stack"])):
        return True
    if _ANGULAR_VUE_RE.search(t) and not _REACT_FAMILY_RE.search(t):
        return True
    if (_has_token(t, FUNCTION_EXCLUDE)
            and not _has_token(t, ["engineer", "developer"])):
        return True
    # people managers whose title also says engineer: "Software Engineer
    # Manager - Billing" (Constant Contact), "Manager, Software Engineering".
    # "Sr Software Engineer II - Ads Manager (Front End)" is a product name, kept.
    if re.search(r"\b(?:engineer(?:ing)?|software|development|developer)\s+manager\b"
                 r"|\bmanager\s*[,-]?\s*(?:of\s+)?(?:software|engineering|development)\b", t):
        return True
    # "automation" is an automation-engineering role ("Software Engineer II –
    # System Automation") unless the title is plainly frontend: Celonis' "Sr.
    # Frontend Software Engineer - Orchestration and Automation" builds UI for
    # a product called Automation. Test/QA words above stay a hard exclusion.
    if _has_token(t, ["automation", "automated"]) and not _has_token(t, FRONTEND_ONLY_TITLE_TERMS):
        return True
    # "Senior Software Engineer I" is level 1 of the SENIOR band, not entry level
    if LEVEL_ONE_RE.search(t) and not _has_token(t, ["senior", "sr", "lead"]):
        return True
    if SPAM_TITLE_RE.search(title):
        return True
    # "Staff FullStack Engineer - Backend Focused (Java & React)" (Okta)
    if _BACKEND_FOCUS_RE.search(t):
        return True
    return False


def load_skills():
    text = read_resume_text(RESUME_FOR_SKILLS).lower()
    if text:
        found = [s for s in SKILL_VOCAB if _skill_pattern(s).search(text)]
        skills = list(dict.fromkeys(BASE_SKILLS + found))
        print(f"Loaded {len(skills)} skills from resume "
              f"(e.g. {', '.join(skills[:8])}...).")
        return skills
    if SKILLS_SNAPSHOT.exists():
        snap = [ln.strip().lower() for ln in
                SKILLS_SNAPSHOT.read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.startswith("#")]
        if snap:
            skills = list(dict.fromkeys(BASE_SKILLS + snap))
            print(f"No resume file — loaded {len(skills)} skills from "
                  f"{SKILLS_SNAPSHOT.name}.")
            return skills
    print("No resume and no skills snapshot — falling back to BASE_SKILLS. "
          "Matching will be loose; run --dump-skills locally and commit it.")
    return list(dict.fromkeys(BASE_SKILLS))


def dump_skills():
    """Write the resume-derived skills to SKILLS_SNAPSHOT so CI can use them."""
    if not read_resume_text(RESUME_FOR_SKILLS).strip():
        sys.exit(f"No readable resume at {RESUME_FOR_SKILLS} — nothing to dump.")
    SKILLS_SNAPSHOT.write_text(
        "# Generated by `python job_alert_bot.py --dump-skills` — do not edit.\n"
        "# Skill tokens extracted from the resume; no personal detail. Safe to commit.\n"
        + "\n".join(sorted(SKILLS)) + "\n", encoding="utf-8")
    print(f"Wrote {len(SKILLS)} skills to {SKILLS_SNAPSHOT.name}.")


SKILLS = load_skills()


# --------------------------------------------------------------------------- #
# Fetch helpers
# --------------------------------------------------------------------------- #

# Per-host pacing: a short random gap between requests to the same host, and
# a host that rate-limited us is slowed down for the rest of the run. Being a
# patient, irregular client is what keeps a board from blocking the bot.
# Bot checks are handled by the browser fingerprint (_send), not by retrying.
_HOST_LOCK = threading.Lock()
_HOST_NEXT = {}             # host -> earliest time the next request may go
_HOST_GAP = {}              # host -> current base gap in seconds
HOST_GAP_MIN, HOST_GAP_MAX = 0.3, 8.0
# Every Workday tenant (nvidia.wd5..., broadcom.wd1...) sits behind the same
# Workday edge, which rate-limits per client IP across ALL tenants. Paced per
# host, 8 workers hit 8 tenants at once, and from late Nov 2026 ~36 of 44
# Workday boards got 429s on GitHub's runners every run. So all tenants share
# one pacing key with a slower base gap (~1.2-3.2 s between requests after
# _pace's jitter) and run one at a time in their own lane. A board that still
# gets 429s is retried once at the end of the run, after WORKDAY_COOLDOWN.
# Workday's edge allowed ~1 request per 20-30 s per IP in 2026-11 tests, so
# its shared key paces at 20 s (12-32 s with jitter) and may slow to 60 s.
# 2027-01-02: most of those "rate limits" were the bot check (below), which
# the browser fingerprint now passes, so the base gap is back to 4 s (2.4-6.4
# s with jitter); a real 429 still silences the key for WORKDAY_PENALTY.
WORKDAY_KEY, WORKDAY_GAP_MIN, WORKDAY_GAP_MAX = "myworkdayjobs.com", 4.0, 30.0
WORKDAY_RETRIES = 3                 # per request; the end-of-run pass covers the rest
# Since 2026-11-16 most Workday 429s are NOT rate limits: Workday's
# Cloudflare serves a bot check ("managed challenge") as HTTP 429 with
# `cf-mitigated: challenge`, per tenant, to non-browser clients — Broadcom,
# Visa, TD, CIBC get it, Salesforce and Zendesk don't, from the same machine
# in the same minute; slowing down or another IP changes nothing (also hit
# other job tools: github.com/career-ops-hq/career-ops/issues/7182). Since
# 2027-01-02 these requests go out with a browser TLS fingerprint
# (FINGERPRINT_HOSTS, below), which the check lets through; a request that is
# still challenged fails at once — no retry, no wait — and the board is
# named in the email. A real 429 (no such header) still gets
# WORKDAY_PENALTY of silence on the whole Workday key before its retry.
WORKDAY_PENALTY = (90, 150)         # seconds of silence after a real Workday 429
WORKDAY_RETRY_ROUNDS = 2            # end-of-lane passes over refused boards
WORKDAY_COOLDOWN = (60, 150)        # seconds, random, before that second pass
# The rest of the boards finish in ~10 minutes, but from GitHub's runners the
# Workday edge refused ~60% of sitemap requests even at 20-60 s gaps, and the
# one-board-at-a-time lane ran for 5 h: every run from 2026-11-28 to 12-03
# hit the step timeout and sent NO email. So the lane gets a wall-clock
# budget; boards it doesn't reach are reported and go first next run (least
# recently fetched first, referral boards always first). After
# WORKDAY_BREAKER rate-limited boards in a row it pauses WORKDAY_BREAK.
WORKDAY_LANE_MINUTES = float(os.environ.get("WORKDAY_LANE_MINUTES", 90))
WORKDAY_BREAKER, WORKDAY_BREAK = 3, (180, 360)
_WD_DEADLINE = [float("inf")]       # time.time() after which no new Workday request starts


def _rate_key(url):
    host = urlparse(url).netloc
    return WORKDAY_KEY if host.endswith("." + WORKDAY_KEY) else host


# Hosts built to be hit once per board (CDN-cached public APIs) that the
# Greenhouse search reads thousands of times a run.
FAST_HOST_GAPS = {"boards-api.greenhouse.io": 0.05}


def _base_gap(key):
    return WORKDAY_GAP_MIN if key == WORKDAY_KEY else FAST_HOST_GAPS.get(key, HOST_GAP_MIN)


def _pace(url):
    host = _rate_key(url)
    with _HOST_LOCK:
        gap = _HOST_GAP.get(host, _base_gap(host))
        now = time.time()
        start = max(now, _HOST_NEXT.get(host, 0))
        _HOST_NEXT[host] = start + gap * random.uniform(0.6, 1.6)
    if start > now:
        time.sleep(start - now)


def _slow_down(host):
    with _HOST_LOCK:
        cap = WORKDAY_GAP_MAX if host == WORKDAY_KEY else HOST_GAP_MAX
        _HOST_GAP[host] = min(cap, _HOST_GAP.get(host, _base_gap(host)) * 2.5)


def _speed_up(host):
    """Ease back toward the base gap after a success, so one 429 early in the
    run doesn't leave every later Workday board crawling at 8 s a request."""
    with _HOST_LOCK:
        if host in _HOST_GAP:
            _HOST_GAP[host] = max(_base_gap(host), _HOST_GAP[host] * 0.9)


# Bot checks (owner, 2027-01-02, revoking the 2026-10-25 "never get past a
# block" policy): Workday's and Rippling's Cloudflare challenge non-browser
# TLS/HTTP-2 fingerprints. These hosts — and any host that challenges us
# during a run — are asked through curl_cffi with Chrome's fingerprint. The
# bot keeps its own User-Agent (that still passes), its pacing and its
# one-thread Workday lane; nothing behind a login, no challenge solving.
FINGERPRINT_HOSTS = ("myworkdayjobs.com", "ats.rippling.com")
# Browser profiles tried in turn when one is challenged: from GitHub's
# runners Rippling refuses every Chrome profile but lets Safari, Firefox and
# Edge through (probe, 2027-01-02); from a home line Chrome passes too.
IMPERSONATE = os.environ.get("IMPERSONATE", "chrome")
IMPERSONATE_FALLBACKS = ("safari", "firefox", "edge101")
_FP_LEARNED = set()                 # hosts that challenged plain requests this run
_FP_PROFILE = {}                    # host -> the profile that last got through


def _fingerprinted(url):
    host = urlparse(url).netloc
    return _cffi is not None and (host in _FP_LEARNED or any(
        host == h or host.endswith("." + h) for h in FINGERPRINT_HOSTS))


def _curl_message(e):
    """curl_cffi's 'Failed to perform, curl: (6) Could not resolve host: x. See …'
    as plain words for the email footer."""
    msg = re.sub(r"^Failed to perform,\s*curl:\s*\(\d+\)\s*", "", str(e))
    return re.split(r"\.\s+See |\s+with\s*\)?$", msg)[0].strip() or "connection failed"


def _send(method, url, **kw):
    if not _fingerprinted(url):
        return requests.request(method, url, timeout=REQUEST_TIMEOUT, **kw)
    host = urlparse(url).netloc
    first = _FP_PROFILE.get(host, IMPERSONATE)
    profiles = [first] + [p for p in (IMPERSONATE, *IMPERSONATE_FALLBACKS) if p != first]
    for profile in profiles:
        try:
            r = _cffi.request(method, url, timeout=REQUEST_TIMEOUT, impersonate=profile, **kw)
        except _cffi.exceptions.Timeout as e:       # map onto the requests errors callers catch
            raise requests.Timeout(f"{host} didn't answer within {REQUEST_TIMEOUT} s") from e
        except _cffi.exceptions.RequestException as e:
            raise requests.ConnectionError(f"{host}: {_curl_message(e)}") from e
        if not _cf_challenge(r):
            if profile != first:
                with _HOST_LOCK:
                    _FP_PROFILE[host] = profile
            return r
    return r                                     # challenged under every profile


def _request(method, url, retries=None, **kw):
    """requests + polite retry on 429/503 (and connection errors). Honours
    Retry-After; otherwise backs off exponentially with random jitter, and
    slows every later request to that host for the rest of the run.
    Microsoft rate-limits its career API after a few dozen quick pages."""
    host = _rate_key(url)
    if retries is None:
        retries = WORKDAY_RETRIES if host == WORKDAY_KEY else 5
    for attempt in range(retries):
        _pace(url)
        try:
            r = _send(method, url, **kw)
            if _cf_challenge(r) and _cffi is not None and not _fingerprinted(url):
                with _HOST_LOCK:
                    _FP_LEARNED.add(urlparse(url).netloc)
                r = _send(method, url, **kw)       # once more with a browser fingerprint
        except (requests.ConnectionError, requests.Timeout,
                requests.exceptions.ChunkedEncodingError):
            # Visa/Intel's Workday hosts time out on connect now and then, and
            # Canada Post's career site resets connections mid-response
            if attempt == retries - 1:
                raise
            time.sleep(2 ** (attempt + 1) * random.uniform(0.7, 1.5))
            continue
        if r.status_code not in (429, 503):
            _speed_up(host)
            break
        if _cf_challenge(r):              # still challenged: retrying the same way won't pass
            break
        if attempt == retries - 1:
            break
        _slow_down(host)
        wait = r.headers.get("Retry-After", "")
        if host == WORKDAY_KEY:
            pause = int(wait) if wait.isdigit() else random.uniform(*WORKDAY_PENALTY)
            with _HOST_LOCK:                       # every Workday request waits it out
                _HOST_NEXT[host] = max(_HOST_NEXT.get(host, 0), time.time() + pause)
            continue                               # _pace sleeps until then
        base = int(wait) if wait.isdigit() else 5 * 3 ** attempt      # 5 / 15 / 45 / 135 s
        time.sleep(min(base, 150) * random.uniform(0.8, 1.4))
    if host == WORKDAY_KEY and r.status_code == 200 and _workday_maintenance(r):
        raise WorkdayMaintenance(f"Workday is down for maintenance ({urlparse(url).netloc.split('.')[1]})")
    if not isinstance(r, requests.Response):      # curl_cffi: raise what callers catch
        if r.status_code >= 400:
            raise requests.HTTPError(f"{r.status_code} Error for url: {r.url}", response=r)
        return r
    r.raise_for_status()
    return r


class WorkdayMaintenance(RuntimeError):
    """Workday answers 200 with an HTML "Workday is currently unavailable" page
    for every tenant of a data centre during maintenance (wd1, Saturday
    2027-01-02) — an outage, not a block; catch-up reads the gap later."""


def _workday_maintenance(r):
    ct = (r.headers.get("content-type") or "").lower()
    return "html" in ct and "Workday is currently unavailable" in (r.text or "")[:3000]


def _cf_challenge(resp):
    return resp is not None and resp.headers.get("cf-mitigated", "").lower() == "challenge"


def _get(url, **kw):
    return _request("GET", url, headers=UA, **kw)


def _post(url, payload):
    return _request("POST", url, json=payload,
                    headers={**UA, "Content-Type": "application/json"})


_DETAIL = threading.local()     # per fetch thread: widened window on a first check


def _window():
    """This thread's freshness window in days: None = MAX_AGE_DAYS, a catch-up
    window after an outage, or BACKFILL_DAYS on a company's first check."""
    return getattr(_DETAIL, "max_age", None)


def _backfilling():
    w = _window()
    return w is not None and w >= BACKFILL_DAYS


def _worth_details(title, posted=None):
    """Spend a per-posting detail request only on roles that could reach the
    digest: role-keyword title, not level/function-excluded, and fresh (or of
    unknown age) — "fresh" meaning the backfill window on a company's first
    check. Keeps detail-fetching boards to a handful of calls a run."""
    if not _role_title(title) or _role_excluded(title):
        return False
    return posted is None or is_fresh({"posted": posted}, _window())


def _cutoff():
    """Newest-first boards stop paging once postings are older than this —
    further back while a returning board catches up on its outage."""
    w = _window()
    days = w if w is not None and w < BACKFILL_DAYS else MAX_AGE_DAYS
    return datetime.now(timezone.utc) - timedelta(days=days + 2)


def _older_than_cutoff(posted):
    dt = _parse_date(posted)
    return dt is not None and dt < _cutoff()


def _strip_html(s):
    # Greenhouse and Google double-escape their HTML ("&lt;p&gt;"), so unescape
    # BEFORE stripping or the tag regex never sees a tag; then again for &nbsp;.
    s = re.sub(r"<[^>]+>", " ", html.unescape(s or ""))
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _join_locations(*parts):
    """'; '-join location fragments, dropping blanks and repeats (order kept)."""
    out = []
    for p in parts:
        for x in (p if isinstance(p, (list, tuple)) else [p]):
            x = re.sub(r"\s+", " ", str(x or ""))
            x = re.sub(r"(,\s*)+,", ",", x).strip(" ,;-")    # "Hyderabad, , India"
            if x and x.lower() not in (o.lower() for o in out):
                out.append(x)
    return "; ".join(out)


# Greenhouse hosts boards in two regions and the token doesn't say which. EU
# boards (job-boards.eu.greenhouse.io: Parloa, Fractile) 404 on the US API.
GREENHOUSE_APIS = ("https://boards-api.greenhouse.io", "https://boards-api.eu.greenhouse.io")


def fetch_greenhouse(token):
    for i, base in enumerate(GREENHOUSE_APIS):
        try:
            data = _get(f"{base}/v1/boards/{token}/jobs?content=true").json()
            break
        except requests.HTTPError as e:
            if (e.response is None or e.response.status_code != 404
                    or i == len(GREENHOUSE_APIS) - 1):
                raise
        except requests.ConnectionError:
            # boards-api.eu.greenhouse.io stopped resolving (2026-12): every
            # board missing from the US API then reported a DNS error, which
            # hid the real cause — the board is gone or moved.
            if i == 0:
                raise
            raise RuntimeError(f"Greenhouse board '{token}' not found (404) — "
                               f"moved to another ATS or closed") from None
    return [{
        "id": str(j.get("id")), "title": j.get("title", ""),
        # name can be present-but-null (Built), which crashed matches(); the
        # offices list names cities the free-text location sometimes omits
        "location": _join_locations(
            (j.get("location") or {}).get("name"),
            [o.get("name") for o in j.get("offices") or []]),
        "url": j.get("absolute_url", ""),
        "description": _strip_html(j.get("content", "")),
        "posted": j.get("first_published") or j.get("updated_at"),
    } for j in data.get("jobs", [])]


def _lever_job(j):
    return {
        "id": str(j.get("id")), "title": j.get("text", ""),
        # allLocations: half of Spotify's posts are "London" + "Stockholm" etc.;
        # the primary alone dropped any role whose first city was American
        "location": _join_locations(
            (j.get("categories") or {}).get("location"),
            (j.get("categories") or {}).get("allLocations") or []),
        "url": j.get("hostedUrl", ""),
        "description": _strip_html(j.get("descriptionPlain") or j.get("description", "")),
        "posted": j.get("createdAt"),
    }


def fetch_lever(token):
    return [_lever_job(j) for j in _get(f"https://api.lever.co/v0/postings/{token}?mode=json").json()]


def fetch_lever_grouped(url):
    """Lever postings re-served by a company's own proxy, grouped by department
    (Binance: /bapi/career/jobs-lever/v0/postings/binance?group=department)."""
    return [_lever_job(p) for g in _bget(url).json() for p in g.get("postings") or []]


def fetch_ashby(token):
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true").json()
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        country = lambda a: ((a or {}).get("postalAddress") or {}).get("addressCountry")
        out.append({
            "id": str(j.get("id")), "title": j.get("title", ""),
            # secondaryLocations: "San Francisco" primary + "London" secondary
            # is a London lead; the country catches bare "Remote" primaries
            "location": _join_locations(
                j.get("location") or j.get("locationName"), country(j.get("address")),
                [s.get("location") for s in j.get("secondaryLocations") or []],
                [country(s.get("address")) for s in j.get("secondaryLocations") or []]),
            "url": j.get("jobUrl", "") or j.get("applyUrl", ""),
            "description": _strip_html(j.get("descriptionHtml", "")),
            "posted": j.get("publishedAt") or j.get("updatedAt"),
        })
    return out


def fetch_smartrecruiters(token):
    """Paginated — a single limit=100 call truncated Canva (244) and Wise."""
    out, offset = [], 0
    while offset < SMARTRECRUITERS_MAX_POSTINGS:
        data = _get(f"https://api.smartrecruiters.com/v1/companies/{token}"
                    f"/postings?limit=100&offset={offset}").json()
        page = data.get("content", [])
        for j in page:
            loc = j.get("location", {}) or {}
            out.append({
                "id": str(j.get("id")), "title": j.get("name", ""),
                # fullLocation is "Noida, UP, India"; city+country was "Noida in"
                "location": loc.get("fullLocation")
                            or f"{loc.get('city','')} {loc.get('country','')}".strip(),
                "url": f"https://jobs.smartrecruiters.com/{token}/{j.get('id')}",
                "description": "",
                "posted": j.get("releasedDate"),
            })
        offset += 100
        if len(page) < 100 or offset >= data.get("totalFound", 0):
            break
        time.sleep(0.2)
    # The list has no description, so the smart gate and experience filter
    # never saw SmartRecruiters roles (ServiceNow/Swiggy). One call per candidate.
    for job in out:
        if _worth_details(job["title"], job["posted"]) and _location_may_match(job["location"]):
            try:
                ad = (_get(f"https://api.smartrecruiters.com/v1/companies/{token}"
                           f"/postings/{job['id']}").json().get("jobAd") or {}).get("sections") or {}
                job["description"] = _strip_html(" ".join(
                    (s or {}).get("text", "") for s in ad.values()))
            except Exception:
                pass
    return out


def fetch_workable(token):
    data = _get(f"https://apply.workable.com/api/v1/widget/accounts/{token}?details=true").json()

    def place(x):
        return ", ".join(v for v in (x.get("city"), x.get("region") or x.get("state"),
                                     x.get("country")) if v)
    return [{
        "id": str(j.get("shortcode")), "title": j.get("title", ""),
        # The widget has no location_str. Reading it left every Workable role
        # blank, which the gate treats as unqualified remote: US-only roles got
        # through as "Remote — worldwide" and Dubai ones were filed as remote.
        # City/state/country sit on the job; every site is in `locations`.
        "location": _join_locations([place(x) for x in j.get("locations") or []] or place(j),
                                    "Remote" if j.get("telecommuting") else ""),
        "url": j.get("url", ""),
        "description": _strip_html(j.get("description", "")),
        "posted": j.get("published_on") or j.get("created_at"),
    } for j in data.get("jobs", [])]


def fetch_personio(token):
    # Personio exposes an XML feed at https://{company}.jobs.personio.com/xml
    xml = _get(f"https://{token}.jobs.personio.com/xml").text
    root = ET.fromstring(xml)
    out = []
    for pos in root.iter("position"):
        def g(tag):
            el = pos.find(tag)
            return el.text if el is not None and el.text else ""
        pid = g("id")
        out.append({
            "id": str(pid), "title": g("name"),
            "location": g("office"),
            "url": f"https://{token}.jobs.personio.com/job/{pid}",
            "description": _strip_html(g("jobDescriptions") or g("description")),
            "posted": g("createdAt") or g("occupationCategory"),
        })
    return out


def parse_workday_url(url):
    """Turn a *.myworkdayjobs.com careers URL into (host, site)."""
    try:
        p = urlparse(url)
        if "myworkdayjobs.com" not in p.netloc:
            return None
        parts = [x for x in p.path.split("/") if x]
        # last path segment is usually the site slug (skip a 2-letter lang code)
        site = parts[-1] if parts else ""
        if len(site) == 2 and len(parts) >= 2:  # e.g. /en-US/Site
            site = parts[-1]
        return (p.netloc, site)
    except Exception:
        return None


def _workday_tenant(host):
    """Tenant id for the CXS API path. Tenant ids use underscores, which DNS
    can't carry, so the host spells them as hyphens: osv-rubicon.wd5... is
    tenant osv_rubicon (Magnite), vhr-genband.wd1... is vhr_genband (Ribbon).
    With the hyphen the API answers 422."""
    return host.split(".")[0].replace("-", "_")


def _workday_country_facet(facets):
    """{facetParameter: [ids]} that narrows a Workday board to the target
    regions. A real country facet (NVIDIA's locationHierarchy1) is used when
    3+ values are target countries by name; otherwise a city-level location
    facet ("Pune, India", "Dublin, Ireland" — Mastercard has no country
    facet) contributes every value in a target region. {} if neither.
    (Matching country names alone picked Mastercard's "Singapore" and "Hong
    Kong" cities and cut its 1,142 roles to 29.)"""
    wanted = {c.lower() for c in ELIGIBLE_COUNTRIES}
    city_level = {}

    def walk(fs):
        nonlocal city_level
        for f in fs:
            vals = f.get("values") or []
            if vals and "values" in vals[0]:                 # nested group
                got = walk(vals)
                if got:
                    return got
                continue
            param = f.get("facetParameter") or ""
            exact = [v["id"] for v in vals if (v.get("descriptor") or "").strip().lower() in wanted]
            if len(exact) >= 3:
                return {param: exact}
            if not city_level and re.search(r"location|country", param, re.I):
                ids = [v["id"] for v in vals
                       if eligible_regions(v.get("descriptor") or "") - {"remote"}]
                if ids:
                    city_level = {param: ids}
        return {}

    return walk(facets) or city_level


# Workday's edge now allows roughly one request per 20-30 s per IP (2026-11:
# 68 of 79 boards ended in 429 from GitHub's runners). So the primary source
# is each site's public sitemap - ONE request, the newest ~100 postings, title
# and location in the URL - and a job's description is fetched once and kept
# in WORKDAY_CACHE_PATH (restored between CI runs by actions/cache, not
# committed). Only new candidate jobs cost a detail call. The API listing is
# the fallback (no sitemap) and the first-check backfill when the sitemap is
# truncated; a 429 there falls back to the sitemap's postings.
WORKDAY_CACHE_PATH = HERE / "workday_cache.json"
WORKDAY_CACHE_DAYS = 45
WORKDAY_SITEMAP_CAP = 100            # a sitemap this long is truncated (newest only)
# Description fetches are the slow part (20-30 s each at Workday's limit). A
# first check of 79 boards needed thousands and the 2026-11-27 run hit
# GitHub's 6 h limit with nothing sent. So each run spends a budget: a few per
# board (frontend/full-stack titles first), the rest carried to later runs by
# the cache. Every board is still read every run; only uncached descriptions
# wait. ~90 x 22 s is ~35 min, in the Workday lane beside the other boards.
WORKDAY_DETAIL_BUDGET = 90
WORKDAY_DETAILS_PER_BOARD = 8
WORKDAY_CACHE_SAVE_EVERY = 10
_WD_CACHE, _WD_CACHE_LOCK = None, threading.Lock()
_WD_SPENT = [0]


def _wd_cache():
    global _WD_CACHE
    with _WD_CACHE_LOCK:
        if _WD_CACHE is None:
            try:
                _WD_CACHE = json.loads(WORKDAY_CACHE_PATH.read_text())
            except (OSError, ValueError):
                _WD_CACHE = {}
    return _WD_CACHE


def save_workday_cache():
    """Write the description cache, dropping jobs not seen for a while."""
    if _WD_CACHE is None:
        return
    cutoff = (datetime.now(timezone.utc) - timedelta(days=WORKDAY_CACHE_DAYS)).date().isoformat()
    with _WD_CACHE_LOCK:
        keep = {k: v for k, v in _WD_CACHE.items() if v.get("seen", "") >= cutoff}
    WORKDAY_CACHE_PATH.write_text(json.dumps(keep, separators=(",", ":")))


def _workday_sitemap(host, site):
    """Postings from {host}/{site}/siteMap.xml: /job/<Place>/<Title-Words>_<ReqId>.
    The req id is the same one the API's bulletFields carry, so seen_jobs keys
    stay stable across the two sources."""
    xml = _request("GET", f"https://{host}/{site}/siteMap.xml",
                   headers={**BROWSER_UA, "Accept": "application/xml"}).text
    out = []
    for loc in re.findall(r"<loc>([^<]+)</loc>", xml):
        m = re.search(rf"/{re.escape(site)}(/job/([^/]+)/([^/?#]+))$", html.unescape(loc), re.I)
        if not m:
            continue
        ext, place, slug = m.groups()
        words, _, req = slug.rpartition("_")
        if not words:
            words, req = slug, slug
        many = re.match(r"^(\d+)-Locations?$", place, re.I)
        out.append({
            "id": req, "title": re.sub(r"\s+", " ", words.replace("-", " ")).strip(),
            "location": f"{many.group(1)} Locations" if many else place.replace("-", ", "),
            "url": f"https://{host}/en-US/{site}{ext}", "description": "", "posted": None,
            "_ext": ext,
        })
    return out


def _workday_details(host, site, job, cache, today):
    """Fill a sitemap posting from the cache, or with one detail call when it
    is a candidate the cache hasn't seen. Returns True when it made a call."""
    hit = cache.get(job["url"])
    if hit:
        job.update(title=hit.get("t") or job["title"], location=hit.get("l") or job["location"],
                   description=hit.get("d", ""), posted=hit.get("p"))
        hit["seen"] = today
        return False
    if not (_worth_details(job["title"]) and _location_may_match(job["location"])):
        return False
    # The public job page embeds a schema.org JobPosting (title, datePosted,
    # every location with its country, description) and answers when the cxs
    # API is rate-limiting; the API detail call is only the fallback.
    d = _jsonld_job(f"https://{host}/{site}{job['_ext']}")
    if d.get("description"):
        job["title"] = d.get("title") or job["title"]
        job["location"] = _join_locations(_jsonld_location(d), job["location"])
        job["description"] = _strip_html(d.get("description", ""))
        job["posted"] = d.get("datePosted")
    else:
        tenant = _workday_tenant(host)
        info = _get(f"https://{host}/wday/cxs/{tenant}/{site}{job['_ext']}").json().get("jobPostingInfo") or {}
        job["title"] = info.get("title") or job["title"]
        job["location"] = _join_locations(
            info.get("location"), info.get("additionalLocations") or [],
            (info.get("country") or {}).get("descriptor")) or job["location"]
        job["description"] = _strip_html(info.get("jobDescription", ""))
        job["posted"] = info.get("startDate") or info.get("postedOn")
    with _WD_CACHE_LOCK:
        cache[job["url"]] = {"t": job["title"], "l": job["location"], "d": job["description"][:12000],
                             "p": job["posted"], "seen": today}
    return True


def _workday_candidate(job):
    """Worth a description fetch: a searched title, and a target-region place
    from the URL or a multi-site "N Locations" (the URL only shows one)."""
    if not _worth_details(job["title"]):
        return False
    loc = job["location"]
    return bool(re.match(r"\d+ Locations", loc)) or bool(eligible_regions(loc, job["title"]))


def fetch_workday(host, site):
    """Sitemap first (see WORKDAY_CACHE_PATH); the API listing only when a
    site has no usable sitemap."""
    try:
        jobs = _workday_sitemap(host, site)
    except requests.HTTPError as e:
        if _workday_rate_limited(e) or _workday_challenged(e):
            raise                # retry pass / bot check: don't spend another call here
        jobs = []
    except Exception:
        jobs = []
    if not jobs:
        try:
            return _fetch_workday_listing(host, site)
        except Exception:
            if not jobs:
                raise
            print(f"  {host}: listing failed; using its sitemap's {len(jobs)} newest", flush=True)
    cache, today = _wd_cache(), datetime.now(timezone.utc).date().isoformat()
    # cached ones first (free), then new candidates in priority order:
    # frontend/full-stack titles, then other searched titles
    for job in jobs:
        if job["url"] in cache:
            _workday_details(host, site, job, cache, today)
    new = [j for j in jobs if j["url"] not in cache and _workday_candidate(j)]
    new.sort(key=lambda j: not _has_token(j["title"], FRONTEND_TITLE_TERMS))
    spent = 0
    for job in new:
        if (spent >= WORKDAY_DETAILS_PER_BOARD or _WD_SPENT[0] >= WORKDAY_DETAIL_BUDGET
                or time.time() >= _WD_DEADLINE[0]):
            break
        try:
            if _workday_details(host, site, job, cache, today):
                spent += 1
                _WD_SPENT[0] += 1
                if _WD_SPENT[0] % WORKDAY_CACHE_SAVE_EVERY == 0:
                    save_workday_cache()      # a run cut short keeps its progress
        except requests.HTTPError as e:
            if _workday_rate_limited(e) or _workday_challenged(e):   # stop; keep slug data
                print(f"  {host}: {'bot check' if _workday_challenged(e) else 'rate-limited'} "
                      f"during details; rest wait for the next run", flush=True)
                break
        except Exception:
            pass
    if len(new) > spent:
        print(f"  {host}: {len(new) - spent} new candidate(s) wait for a later run's detail budget", flush=True)
    for job in jobs:
        job.pop("_ext", None)
    return jobs


def _fetch_workday_listing(host, site):
    """Workday's cxs API reports `total` on the FIRST page only.

    Every later page returns total=0, so reading it each time made the loop
    break at offset 40 and silently truncate every Workday board (NVIDIA has
    2,000 postings, we were seeing 40). Capture it once. limit is capped at 20
    by the API — 50 and 100 both 400.
    """
    tenant = _workday_tenant(host)
    api = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    out, offset, total, facets = [], 0, None, {}
    while True:
        data = _post(api, {"limit": 20, "offset": offset,
                           "searchText": "", "appliedFacets": facets}).json()
        posts = data.get("jobPostings", [])
        if total is None:
            total = data.get("total") or 0
            # A board bigger than the cap is read in Workday's own order, so
            # the cap used to cut India/Canada/Germany roles at random —
            # NVIDIA lists 2,000+ and we saw 600, missing most of its 308
            # eligible roles. Its country facet asks for only those.
            found = {} if facets else _workday_country_facet(data.get("facets") or [])
            if total > WORKDAY_MAX_POSTINGS and found:      # once; the cap then holds
                facets, total = found, None
                continue
        for j in posts:
            ext = j.get("externalPath", "")
            out.append({
                "id": str(j.get("bulletFields", [j.get("title")])[0] or ext),
                "title": j.get("title", ""),
                "location": j.get("locationsText", ""),
                "url": f"https://{host}/en-US/{site}{ext}",
                "description": "",
                "posted": j.get("postedOn") or j.get("startDate"),
                "_ext": ext,
            })
        offset += 20
        if not posts or offset >= min(total, WORKDAY_MAX_POSTINGS):
            break
        # Newest first, so once a whole page is past the freshness cutoff the
        # rest is too (skipped on a company's first check, which backfills).
        # Cuts a 2,000-role board from ~30 list calls to ~2 — the volume is
        # what tripped Workday's rate limit.
        if not _backfilling() and all(
                _older_than_cutoff(j.get("postedOn")) for j in posts):
            break
        time.sleep(0.2)
    # The list says "2 Locations" for any multi-site post — no city, no
    # country — so the location gate rejected ~120 matching roles a month
    # (Adobe, NVIDIA, Salesforce, Cisco...). It also has no description, so
    # experience/sponsorship/fit never saw Workday roles. One detail call per
    # candidate fixes both.
    cache, today, spent = _wd_cache(), datetime.now(timezone.utc).date().isoformat(), 0
    for job in out:
        hit = cache.get(job["url"])
        if hit:                                   # same cache as the sitemap path
            job.update(title=hit.get("t") or job["title"], location=hit.get("l") or job["location"],
                       description=hit.get("d", ""), posted=job["posted"] or hit.get("p"))
            hit["seen"] = today
            continue
        if not _worth_details(job["title"], job["posted"]):
            continue
        # same per-run budget as the sitemap path (Nike has no usable sitemap)
        if (spent >= WORKDAY_DETAILS_PER_BOARD or _WD_SPENT[0] >= WORKDAY_DETAIL_BUDGET
                or time.time() >= _WD_DEADLINE[0]):
            continue
        try:
            info = _get(f"https://{host}/wday/cxs/{tenant}/{site}{job['_ext']}"
                        ).json().get("jobPostingInfo") or {}
        except Exception:
            continue
        spent += 1
        _WD_SPENT[0] += 1
        job["location"] = _join_locations(
            info.get("location"), info.get("additionalLocations") or [],
            (info.get("country") or {}).get("descriptor")) or job["location"]
        job["description"] = _strip_html(info.get("jobDescription", ""))
        job["posted"] = job["posted"] or info.get("startDate") or info.get("postedOn")
        with _WD_CACHE_LOCK:
            cache[job["url"]] = {"t": job["title"], "l": job["location"], "d": job["description"][:12000],
                                 "p": job["posted"], "seen": today}
        if _WD_SPENT[0] % WORKDAY_CACHE_SAVE_EVERY == 0:
            save_workday_cache()
    for job in out:
        job.pop("_ext", None)
    return out


# Amazon's ISO-3 country codes for the target regions. One search per country:
# a single global search capped at 400 was ~70% US and cut India off at 5 of
# its 373 software roles.
AMAZON_COUNTRIES = ["IND", "CAN", "DEU", "SWE", "FIN", "GBR", "IRL", "NLD", "FRA", "ESP",
                    "PRT", "ITA", "DNK", "NOR", "BEL", "AUT", "CHE", "LUX", "AUS", "SGP",
                    "HKG", "ARE"]
AMAZON_MAX_PER_COUNTRY = 500


def fetch_amazon(_token=None):
    out, seen_ids = [], set()
    for country in AMAZON_COUNTRIES:
        out += _fetch_amazon_country(country, seen_ids)
    return out


def _fetch_amazon_country(country, seen_ids):
    out, offset = [], 0
    while offset < AMAZON_MAX_PER_COUNTRY:
        params = {"result_limit": 100, "offset": offset, "sort": "recent",
                  "category[]": "software-development", "normalized_country_code[]": country}
        data = _get("https://www.amazon.jobs/en/search.json", params=params).json()
        for j in data.get("jobs", []):
            jid = str(j.get("id_icims") or j.get("id"))
            if jid in seen_ids:
                continue
            seen_ids.add(jid)
            out.append({
                "id": jid,
                "title": j.get("title", ""),
                "location": j.get("normalized_location", "")
                            or j.get("location", ""),
                "url": "https://www.amazon.jobs" + j.get("job_path", ""),
                # the full post, not description_short (~200 chars): the smart
                # gate needs the qualifications to see React/TypeScript.
                # "Preferred qualifications:" stays a heading so it reads as
                # optional, not required.
                "description": _strip_html(" ".join(filter(None, (
                    j.get("description") or j.get("description_short"),
                    "Basic qualifications: " + (j.get("basic_qualifications") or ""),
                    "Preferred qualifications: " + (j.get("preferred_qualifications") or ""))))),
                "posted": j.get("posted_date") or j.get("updated_time"),
            })
        if len(data.get("jobs", [])) < 100:
            break
        offset += 100
        time.sleep(0.3)
    return out


def _atlassian_location(loc):
    # "Bengaluru - India -   Bengaluru,  560071 India" -> "Bengaluru, India"
    return ", ".join(dict.fromkeys(p.strip() for p in loc.split(" - ")[:2] if p.strip()))


def _find_typed(node, type_name):
    """Depth-first search of decoded JSON for {"type": type_name, ...}."""
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, dict):
            if n.get("type") == type_name:
                return n
            stack.extend(n.values())
        elif isinstance(n, list):
            stack.extend(n)
    return None


def fetch_atlassian(_token=None):
    """Atlassian's all-jobs page embeds the full list in
    `window._uniformPreloadedComposition` (a "careersGallery" component).
    Its old JSON endpoint (/endpoint/careers/listings) returns [] since
    2026-12-17, when iCIMS (Atlassian's ATS) went offline — the page kept
    its list. No posted date: a role surfaces once and seen_jobs.json
    dedupes. Descriptions come from the details page, for candidates only."""
    html = _bget("https://www.atlassian.com/company/careers/all-jobs").text
    marker = "window._uniformPreloadedComposition="
    i = html.find(marker)
    if i < 0:
        raise ValueError("Atlassian all-jobs page: job data marker not found (page changed?)")
    comp, _ = json.JSONDecoder().raw_decode(html, i + len(marker))
    gallery = _find_typed(comp, "careersGallery")
    items = (((gallery or {}).get("parameters") or {}).get("data") or {}).get("value") or []
    if not items:
        raise ValueError("Atlassian all-jobs page: careersGallery list empty (page changed?)")
    out = []
    for it in items:
        f = it.get("fields") or {}
        jid = str(f.get("id") or "")
        if not jid:
            continue
        out.append({
            "id": jid,
            "title": f.get("title", ""),
            "location": _join_locations([_atlassian_location(l) for l in f.get("locations") or []]),
            # applyUrl is the iCIMS apply form; the details page shows the posting
            "url": f"https://www.atlassian.com/company/careers/details/{jid}",
            "description": "",
            "posted": None,
        })
    for job in out:
        if _worth_details(job["title"]) and _location_may_match(job["location"]):
            try:
                page = _bget(job["url"]).text
            except Exception:
                continue
            k = page.find("</h1>")
            if k > 0:      # the posting body follows the title; the rest is site chrome
                job["description"] = _strip_html(page[k:k + 40000])[:12000]
    return out


def fetch_jobs_xml(feed_url):
    """Indeed-style <source><job> XML feed — used by Nutanix's careers site.

    Not RSS despite the ?rss=true query param: the root is <source> and each
    posting is a <job>, so ET.iter("item") finds nothing.
    """
    root = ET.fromstring(_get(feed_url).content)
    out = []
    for j in root.findall("job"):
        def g(tag):
            return (j.findtext(tag) or "").strip()
        loc = ", ".join(x for x in (g("city"), g("state"), g("country")) if x)
        out.append({
            "id": g("referencenumber") or g("requisitionid") or g("apijobid"),
            "title": g("title"),
            "location": loc,
            "url": g("url"),
            "description": _strip_html(g("description")),
            "posted": g("date") or g("lastactivitydate"),
        })
    return out


def fetch_eightfold(host, domain, cap=600):
    """Eightfold-hosted boards: /api/apply/v2/jobs?domain=...&start=&num=.

    Only some tenants leave this open — Netflix does; Microsoft, DoorDash and
    Amex all refuse it (HTML / 403 / count=0), so don't assume it generalises.
    """
    # The API silently caps page size at 10 no matter what `num` asks for, so
    # paginate in tens — 496 Netflix roles is ~50 round-trips.
    page = 10
    out, start = [], 0
    while start < cap:
        d = _get(f"https://{host}/api/apply/v2/jobs"
                 f"?domain={domain}&start={start}&num={page}").json()
        pos = d.get("positions") or []
        for j in pos:
            locs = j.get("locations") or []
            loc = ", ".join(locs) if isinstance(locs, list) else str(j.get("location", ""))
            out.append({
                "id": str(j.get("display_job_id") or j.get("id")),
                "title": j.get("name", ""),
                "location": loc or j.get("location", ""),
                "url": j.get("canonicalPositionUrl")
                       or f"https://{host}/careers/job/{j.get('id')}",
                "description": _strip_html(j.get("job_description", "")),
                "posted": j.get("t_update") or j.get("t_create"),
            })
        start += page
        if len(pos) < page or start >= d.get("count", 0):
            break
        time.sleep(0.15)
    return out


def fetch_netflix(_token=None):
    return fetch_eightfold("explore.jobs.netflix.net", "netflix.com")


def fetch_nutanix(_token=None):
    return fetch_jobs_xml("https://careers.nutanix.com/en/jobs/xml/?rss=true")


# --------------------------------------------------------------------------- #
# Self-hosted career sites. Each one replays the public JSON its OWN careers
# page calls — no login, no private data. Verified 2026-10-06; if one breaks,
# open the careers page with devtools > Network and re-read the request.
# --------------------------------------------------------------------------- #

BROWSER_UA = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"),
    "Accept": "application/json", "Accept-Language": "en-US,en;q=0.9",
}
_HTML = {"Accept": "text/html,application/xhtml+xml"}


def _bget(url, headers=None, **kw):
    """GET with a browser UA — several sites 403/406 the bot UA outright."""
    return _request("GET", url, headers={**BROWSER_UA, **(headers or {})}, **kw)


def _bpost(url, payload, headers=None):
    return _request("POST", url, json=payload, headers={
        **BROWSER_UA, "Content-Type": "application/json", **(headers or {})})


def _location_may_match(loc):
    """Cheap pre-check before a detail request: skip only definite misses
    (a US/APAC-only string with no target region in it)."""
    return (not loc or bool(re.match(r"\d+ locations", loc.lower()))
            or _has_token(loc, LOCATION_KEYWORDS)
            or not _has_token(loc, LOCATION_EXCLUDE))


def _jsonld_job(url):
    """schema.org JobPosting from a job page — the SEO block most career sites
    embed for Google Jobs. {} when the page has none."""
    return _jsonld_from_html(_bget(url, headers=_HTML).text)


def _jsonld_from_html(page):
    # careers.generac.com escapes the "+" as &#x2B; in the type attribute
    for block in re.findall(r"<script[^>]*application/ld(?:\+|&#x2B;|&#43;)json[^>]*>(.*?)</script>",
                            page, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        for d in data if isinstance(data, list) else [data]:
            if isinstance(d, dict) and d.get("@type") == "JobPosting":
                return d
    return {}


def _jsonld_location(d):
    places = d.get("jobLocation") or []
    out = []
    for p in places if isinstance(places, list) else [places]:
        addrs = (p or {}).get("address") or {}
        # jobs.gartner.com: "address" is a list of PostalAddress objects
        for a in addrs if isinstance(addrs, list) else [addrs]:
            if isinstance(a, str):
                out.append(a)
                continue
            if not isinstance(a, dict):
                continue
            country = a.get("addressCountry")
            if isinstance(country, dict):
                country = country.get("name")
            parts = []
            for x in (a.get("addressLocality"), a.get("addressRegion"), country):
                if x and x not in parts:        # Gartner repeats "Irving, Texas" in both
                    parts.append(x)
            out.append(", ".join(parts))
    return _join_locations(out)


_GOOGLE_FEED, _GOOGLE_LOCK = {}, threading.Lock()


def _google_feed():
    """Google publishes EVERY open role (~3,200, DeepMind included) as one XML
    feed for job aggregators. ~19 MB; cached so Google and DeepMind share it."""
    with _GOOGLE_LOCK:
        if "jobs" not in _GOOGLE_FEED:
            raw = _bget("https://www.google.com/about/careers/applications/jobs/feed.xml",
                        headers={"Accept": "application/xml"}).content
            jobs = []
            for _, el in ET.iterparse(io.BytesIO(raw)):
                if el.tag != "job":
                    continue
                locs = [", ".join(x for x in (loc.findtext("city"), loc.findtext("state"),
                                              loc.findtext("country")) if x)
                        for loc in el.iter("location")]
                if (el.findtext("isRemote") or "").lower() == "yes":
                    locs.append("Remote")
                jobs.append({
                    "id": el.findtext("jobid") or "",
                    "title": (el.findtext("title") or "").strip(),
                    "location": _join_locations(locs),
                    "url": el.findtext("url") or "",
                    "description": _strip_html(el.findtext("description") or ""),
                    "posted": el.findtext("published"),
                    "employer": el.findtext("employer") or "",
                })
                el.clear()
            _GOOGLE_FEED["jobs"] = jobs
    return _GOOGLE_FEED["jobs"]


def fetch_google(_token=None):
    return [j for j in _google_feed() if "deepmind" not in j["employer"].lower()]


def fetch_deepmind(_token=None):
    # DeepMind's Greenhouse board 404s now; its roles ship in Google's feed
    return [j for j in _google_feed() if "deepmind" in j["employer"].lower()]


def fetch_eightfold_pcsx(token):
    """Eightfold's newer "PCSX" career-site API — Microsoft moved here in 2025
    (the old gcsservices endpoint is dead). token = "host/domain". Fixed 10 per
    page, newest first, so page only until postings leave the fresh window."""
    host, domain = token.split("/", 1)
    out, start = [], 0
    while start < EIGHTFOLD_MAX_POSTINGS:
        try:
            d = _bget(f"https://{host}/api/pcsx/search?domain={domain}&query=&location="
                      f"&start={start}&sort_by=timestamp").json().get("data") or {}
        except requests.HTTPError:
            # Newest first: pages already in hand are the freshest roles, so a
            # rate limit deep in the list shouldn't throw them away.
            if not out:
                raise
            print(f"  {host}: rate-limited at {start}; keeping {len(out)} newest", flush=True)
            break
        pos = d.get("positions") or []
        for p in pos:
            out.append({
                "id": str(p.get("displayJobId") or p.get("id")),
                "title": p.get("name", ""),
                "location": _join_locations(p.get("locations") or []),
                "url": f"https://{host}{p.get('positionUrl') or '/careers/job/%s' % p.get('id')}",
                "description": "",
                "posted": p.get("postedTs") or p.get("creationTs"),
                "_pid": p.get("id"),
            })
        start += len(pos)
        if (not pos or start >= (d.get("count") or 0)
                or _older_than_cutoff(pos[-1].get("postedTs"))):
            break
        time.sleep(0.6)     # 0.15 s tripped Microsoft's 429 within ~20 pages
    for job in out:
        pid = job.pop("_pid", None)
        if pid and _worth_details(job["title"], job["posted"]) \
                and _location_may_match(job["location"]):
            try:
                det = _bget(f"https://{host}/api/pcsx/position_details?position_id={pid}"
                            f"&domain={domain}&hl=en").json().get("data") or {}
                job["description"] = _strip_html(det.get("jobDescription", ""))
            except Exception:
                pass
    return out


def fetch_microsoft(_token=None):
    return fetch_eightfold_pcsx("apply.careers.microsoft.com/microsoft.com")


def fetch_apple(_token=None):
    """jobs.apple.com's own search API. It needs the session cookie + CSRF
    token that its search page hands every visitor — fetched fresh per run.
    Scoped to the Software & Services team; the other ~4,500 roles are retail."""
    s = requests.Session()
    s.headers.update({**BROWSER_UA, "Origin": "https://jobs.apple.com",
                      "Referer": "https://jobs.apple.com/en-us/search"})
    s.get("https://jobs.apple.com/en-us/search", timeout=REQUEST_TIMEOUT)
    tok = s.get("https://jobs.apple.com/api/v1/CSRFToken",
                timeout=REQUEST_TIMEOUT).headers.get("x-apple-csrf-token", "")
    out, page = [], 1
    while page <= APPLE_MAX_PAGES:
        r = s.post("https://jobs.apple.com/api/v1/search", timeout=REQUEST_TIMEOUT,
                   headers={"x-apple-csrf-token": tok}, json={
                       "query": "", "page": page, "locale": "en-us", "sort": "newest",
                       "filters": {"teams": [{"team": "teamsAndSubTeams-SFTWR"}]},
                       "format": {"longDate": "MMMM D, YYYY", "mediumDate": "MMM D, YYYY"}})
        r.raise_for_status()
        res = r.json().get("res") or {}
        items = res.get("searchResults") or []
        for j in items:
            locs = [", ".join(x for x in (loc.get("city"), loc.get("stateProvince"),
                                          loc.get("countryName")) if x) or loc.get("name")
                    for loc in j.get("locations") or []]
            pid = j.get("positionId") or j.get("id")
            out.append({
                "id": str(pid), "title": j.get("postingTitle", ""),
                "location": _join_locations(locs),
                "url": f"https://jobs.apple.com/en-us/details/{pid}/"
                       f"{j.get('transformedPostingTitle', '')}",
                "description": j.get("jobSummary", ""),
                "posted": j.get("postDateInGMT"),
            })
        if (len(items) < 20 or page * 20 >= (res.get("totalRecords") or 0)
                or _older_than_cutoff(items[-1].get("postDateInGMT"))):
            break
        page += 1
        time.sleep(0.2)
    return out


def fetch_oracle_hcm(token):
    """Oracle Recruiting Cloud "CandidateExperience" sites (American Express).
    token = "host/siteNumber" — both are in the careers page's own HTML."""
    host, site = token.split("/", 1)
    base = f"https://{host}/hcmRestApi/resources/latest"
    out, offset = [], 0
    while offset < ORACLE_MAX_POSTINGS:
        d = _bget(f"{base}/recruitingCEJobRequisitions?onlyData=true"
                  f"&expand=requisitionList.secondaryLocations&finder=findReqs;"
                  f"siteNumber={site},limit=25,offset={offset},sortBy=POSTING_DATES_DESC"
                  ).json()
        item = (d.get("items") or [{}])[0]
        reqs = item.get("requisitionList") or []
        for j in reqs:
            out.append({
                "id": str(j.get("Id")), "title": j.get("Title", ""),
                "location": _join_locations(
                    j.get("PrimaryLocation"),
                    [s.get("Name") or s.get("LocationName") for s in j.get("secondaryLocations") or []]),
                "url": f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{j.get('Id')}",
                "description": _strip_html(j.get("ShortDescriptionStr") or ""),
                "posted": j.get("PostedDate"),
            })
        offset += 25
        if (len(reqs) < 25 or offset >= (item.get("TotalJobsCount") or 0)
                or _older_than_cutoff(reqs[-1].get("PostedDate"))):
            break
        time.sleep(0.2)
    for job in out:
        if _worth_details(job["title"], job["posted"]) and _location_may_match(job["location"]):
            try:
                det = (_bget(f'{base}/recruitingCEJobRequisitionDetails?expand=all&onlyData=true'
                             f'&finder=ById;Id="{job["id"]}",siteNumber={site}').json()
                       .get("items") or [{}])[0]
                job["description"] = _strip_html(" ".join(filter(None, (
                    det.get("ExternalDescriptionStr"), det.get("ExternalQualificationsStr"),
                    det.get("ExternalResponsibilitiesStr")))))
            except Exception:
                pass
    return out


def fetch_radancy(host):
    """Radancy / TalentBrew career sites (Intuit, NetApp, Barclays, Palo Alto
    Networks). token = host, or host + language prefix when the site's paths
    carry one ("jobs.paloaltonetworks.com/en"). The search page's own AJAX
    call returns results as an HTML fragment — title, city and link only — so
    the posted date and description come from each job page's JSON-LD, fetched
    just for candidates in a target region."""
    site = f"https://{host}"
    root = f"https://{host.split('/')[0]}"
    out, seen, page, total = [], set(), 1, None
    while page <= 30:
        frag = _bget(
            f"{site}/search-jobs/results?ActiveFacetID=0&CurrentPage={page}"
            "&RecordsPerPage=100&Distance=50&RadiusUnitType=0&Keywords=&Location="
            "&ShowRadius=False&IsPagination=False&CustomFacetName=&FacetTerm=&FacetType=0"
            "&SearchResultsModuleName=Search+Results&SearchFiltersModuleName=Search+Filters"
            "&SortCriteria=0&SortDirection=0&SearchType=5&PostalCode=&fc=&fl=&fcf=&afc=&afl=&afcf=",
            headers={"X-Requested-With": "XMLHttpRequest"}).json().get("results") or ""
        if total is None:
            m = re.search(r'data-total-results="(\d+)"', frag)
            total = int(m.group(1)) if m else 0
        # One tile per job link, up to the next one: Intuit/NetApp/PANW wrap
        # tiles in <li>, Barclays in <div class="list-item">.
        links = list(re.finditer(r'<a[^>]+href="((?:/[a-z]{2}(?:-[a-z]{2})?)?/job/[^"]+)"[^>]*>', frag))
        new = 0
        for k, a in enumerate(links):
            tile = frag[a.start():links[k + 1].start() if k + 1 < len(links) else len(frag)]
            href = a.group(1)
            jid = href.rstrip("/").split("/")[-1]
            if jid in seen:
                continue
            seen.add(jid)
            new += 1
            # Intuit uses <h2>, NetApp <h3>, Barclays <strong> inside the link
            title = (re.search(r"<h[23][^>]*>(.*?)</h[23]>", tile, re.S)
                     or re.search(r"<a[^>]*>(.*?)</a>", tile, re.S))
            loc = re.search(r'class="job-location[^"]*"[^>]*>(.*?)</(?:span|div)>', tile, re.S)
            out.append({
                "id": jid,
                "title": _strip_html(title.group(1)) if title else "",
                "location": _strip_html(loc.group(1)).replace("; ", " | ") if loc else "",
                "url": f"{root}{href}",
                "description": "", "posted": None,
            })
        if new < 100 or page * 100 >= total:
            break
        page += 1
    for job in out:
        if _worth_details(job["title"]) and _location_may_match(job["location"]):
            try:
                d = _jsonld_job(job["url"])
            except Exception:
                continue
            job["posted"] = d.get("datePosted")
            job["description"] = _strip_html(d.get("description", ""))
            job["location"] = _join_locations(job["location"], _jsonld_location(d))
            # The page's "Job ID" is the employer's requisition id (Barclays
            # "JR-0000142026") — the id seen_jobs.json has from the Workday
            # board these rows used, so a moved board doesn't re-alert.
            ident = d.get("identifier")
            if isinstance(ident, dict) and ident.get("value"):
                job["id"] = str(ident["value"])
            time.sleep(0.1)
    return out


def fetch_jibe(token):
    """iCIMS "Jibe" career sites (Docusign, GitHub, Booking, Costco) — /api/jobs
    is what the site renders. token = host[/path-prefix]; job pages live under
    /careers-home/jobs/ unless the prefix says otherwise (Booking: /booking)."""
    host, _, prefix = token.partition("/")
    prefix = prefix or "careers-home"
    out, page = [], 1
    while page <= 20:
        d = _bget(f"https://{host}/api/jobs?page={page}&limit=100"
                  "&sortBy=posted_date&descending=true").json()
        jobs = d.get("jobs") or []
        for w in jobs:
            j = w.get("data") or {}
            out.append({
                "id": str(j.get("req_id") or j.get("slug")),
                "title": j.get("title", ""),
                "location": j.get("full_location") or j.get("location_name") or "",
                "url": f"https://{host}/{prefix}/jobs/{j.get('slug')}",
                "description": _strip_html(" ".join(filter(None, (
                    j.get("description"), j.get("qualifications"), j.get("responsibilities"))))),
                "posted": j.get("posted_date") or j.get("create_date"),
            })
        if len(jobs) < 100 or page * 100 >= (d.get("totalCount") or 0):
            break
        page += 1
    return out


def fetch_kula(page_url):
    """Kula ATS (CleverTap). The careers page embeds a read-only board token in
    its own inline JS; read it fresh each run so a rotation can't break us.
    Kula exposes no posted date — seen_jobs.json dedupes instead."""
    page = _bget(page_url, headers=_HTML).text
    tok = re.search(r"API_TOKEN\s*=\s*['\"]([^'\"]+)", page).group(1)
    out, p = [], 1
    while p <= 10:
        d = _bget(f"https://api.kula.ai/v1/job-boards/job-posts?page={p}&limit=50",
                  headers={"Authorization": f"Bearer {tok}"}).json()
        for j in d.get("data") or []:
            out.append({
                "id": str(j.get("id")), "title": (j.get("title") or j.get("name") or "").strip(),
                "location": _join_locations([o.get("location") or o.get("name")
                                             for o in j.get("offices") or []]),
                "url": j.get("job_board_url", ""), "description": "",
                "posted": j.get("published_at") or j.get("created_at"),
            })
        if p >= ((d.get("meta") or {}).get("total_pages") or 1):
            break
        p += 1
    return out


def fetch_deel(slug):
    """Deel's own ATS — jobs.deel.com/job-boards/<slug> (Klarna hires here).
    The board lists posting URLs as JSON-LD; each posting page has a JobPosting
    block. No titles on the board itself, so every posting costs one request."""
    page = _bget(f"https://jobs.deel.com/job-boards/{slug}", headers=_HTML).text
    urls = list(dict.fromkeys(re.findall(
        r'"url":"(https://jobs\.deel\.com/%s/job-details/[0-9a-f-]+/overview)"'
        % re.escape(slug), page)))[:DEEL_MAX_POSTINGS]

    def one(u):
        try:
            d = _jsonld_job(u)
        except Exception:
            return None
        return d and {
            "id": u.split("/job-details/")[1].split("/")[0],
            "title": d.get("title", ""), "location": _jsonld_location(d), "url": u,
            "description": _strip_html(d.get("description", "")),
            "posted": d.get("datePosted"),
        }

    with ThreadPoolExecutor(4) as ex:
        return [j for j in ex.map(one, urls) if j]


def fetch_gem(token):
    """Gem job boards (PromptQL, ex-Hasura) — Greenhouse-shaped public API."""
    return [{
        "id": str(j.get("id")), "title": j.get("title", ""),
        "location": _join_locations((j.get("location") or {}).get("name"),
                                    [(o.get("location") or {}).get("name")
                                     for o in j.get("offices") or []]),
        "url": j.get("absolute_url", ""),
        "description": j.get("content_plain") or _strip_html(j.get("content", "")),
        "posted": j.get("first_published_at") or j.get("created_at"),
    } for j in _get(f"https://api.gem.com/job_board/v0/{token}/job_posts/").json()]


def fetch_rippling(slug):
    """Rippling's own ATS (ats.rippling.com/<slug>) — Rippling itself and a
    lot of the AI startups. The list has no date; the detail call does."""
    out, page = [], 0
    while page < 40:
        d = _get(f"https://ats.rippling.com/api/v2/board/{slug}/jobs"
                 f"?page={page}&pageSize=50").json()
        for j in d.get("items") or []:
            locs = j.get("locations") or []
            out.append({
                "id": str(j.get("id")), "title": j.get("name", ""),
                "location": _join_locations([loc.get("name") for loc in locs],
                                            [loc.get("country") for loc in locs]),
                "url": j.get("url", ""), "description": "", "posted": None,
            })
        page += 1
        if page >= (d.get("totalPages") or 0):
            break
    for job in out:
        if _worth_details(job["title"]) and _location_may_match(job["location"]):
            try:
                det = _get(f"https://ats.rippling.com/api/v2/board/{slug}/jobs/{job['id']}").json()
            except Exception:
                continue
            desc = det.get("description") or ""
            if isinstance(desc, dict):
                desc = " ".join(str(v) for v in desc.values())
            job["description"] = _strip_html(desc)
            job["posted"] = det.get("createdOn")
            job["location"] = _join_locations(job["location"], det.get("workLocations") or [])
    return out


def _fetch_bytedance_supplier(api, headers, link_base):
    """ByteDance's shared careers API ("supplier" search), behind both
    lifeattiktok.com and jobs.bytedance.com / joinbytedance.com. No posted
    date is exposed, so a role surfaces the first time it's seen and
    seen_jobs.json dedupes after."""
    out, offset = [], 0
    while offset < TIKTOK_MAX_POSTINGS:
        data = _bpost(f"{api}/api/v1/public/supplier/search/job/posts",
                      {"recruitment_id_list": [], "job_category_id_list": [],
                       "subject_id_list": [], "location_code_list": [], "keyword": "",
                       "limit": 200, "offset": offset}, headers=headers).json().get("data") or {}
        posts = data.get("job_post_list") or []
        for j in posts:
            chain, ci = [], j.get("city_info")
            while ci:
                chain.append(ci.get("en_name"))
                ci = ci.get("parent")
            title = j.get("title", "")
            # the list flags interns in recruit_type even when the title doesn't
            if ((j.get("recruit_type") or {}).get("en_name") == "Intern"
                    and "intern" not in title.lower()):
                title += " (Intern)"
            out.append({
                "id": str(j.get("id")), "title": title,
                "location": ", ".join(x for x in chain if x),
                "url": f"{link_base}/{j.get('id')}",
                "description": _strip_html(f"{j.get('description', '')} {j.get('requirement', '')}"),
                "posted": None,
            })
        offset += len(posts)
        if not posts or offset >= (data.get("count") or 0):
            break
        time.sleep(0.2)
    return out


def fetch_tiktok(_token=None):
    """lifeattiktok.com's public search API."""
    return _fetch_bytedance_supplier(
        "https://api.lifeattiktok.com",
        {"website-path": "tiktok", "Origin": "https://lifeattiktok.com",
         "Referer": "https://lifeattiktok.com/"},
        "https://lifeattiktok.com/search")


def fetch_bytedance(_token=None):
    """ByteDance's own roles (joinbytedance.com, e.g. Lark, CapCut, Seed):
    same API as TikTok's on jobs.bytedance.com; it wants website-path "en"
    and the joinbytedance.com referer (anything else is a 400). Roles listed
    on both sites are skipped here — the TikTok row already has them."""
    tiktok_ids = set()
    try:
        tiktok_ids = {j["id"] for j in fetch_tiktok()}
    except Exception:
        pass
    jobs = _fetch_bytedance_supplier(
        "https://jobs.bytedance.com",
        {"website-path": "en", "Referer": "https://joinbytedance.com/", "Accept-Language": "en-US"},
        "https://joinbytedance.com/search")
    return [j for j in jobs if j["id"] not in tiktok_ids]


def fetch_goldman(_token=None):
    """higher.gs.com runs on a public GraphQL gateway; sorted newest first."""
    query = ("query GetRoles($s: RoleSearchQueryInput!) { roleSearch(searchQueryInput: $s) {"
             " totalCount items { roleId jobTitle corporateTitle createdDate descriptionHtml"
             " locations { primary city state country } externalSource { sourceId } } } }")
    out, page = [], 0
    while page < 40:
        d = _bpost("https://api-higher.gs.com/gateway/api/v1/graphql", {
            "query": query, "variables": {"s": {
                "page": {"pageSize": 50, "pageNumber": page},
                "sort": {"sortStrategy": "POSTED_DATE", "sortOrder": "DESC"},
                "filters": [], "experiences": ["PROFESSIONAL"], "searchTerm": ""}}},
            headers={"Origin": "https://higher.gs.com"}).json()["data"]["roleSearch"]
        items = d.get("items") or []
        for j in items:
            title, corp = j.get("jobTitle", ""), j.get("corporateTitle") or ""
            if corp and corp.lower() not in title.lower():
                title = f"{title}, {corp}"     # "Associate" lives here at GS
            sid = (j.get("externalSource") or {}).get("sourceId") or j.get("roleId")
            out.append({
                "id": str(j.get("roleId")), "title": title,
                "location": _join_locations([", ".join(x for x in (
                    loc.get("city"), loc.get("state"), loc.get("country")) if x)
                    for loc in j.get("locations") or []]),
                "url": f"https://higher.gs.com/roles/{sid}",
                "description": _strip_html(j.get("descriptionHtml", "")),
                "posted": j.get("createdDate"),
            })
        page += 1
        if (len(items) < 50 or page * 50 >= (d.get("totalCount") or 0)
                or _older_than_cutoff(items[-1].get("createdDate"))):
            break
    return out


# --- LinkedIn (the company) --------------------------------------------------- #
# LinkedIn posts its own openings only on linkedin.com, so its row reads them
# from the public guest job search filtered to LinkedIn's company id (1337).
# LinkedIn's own row (`ats=linkedin`, token 1337) uses it; since 2026-12-16
# (owner: "search LinkedIn, it has a huge job dataset") the "LinkedIn job
# search" row reads it for every employer too — fetch_linkedin_search below.
LINKEDIN_KEYWORDS = (
    'frontend OR "front end" OR react OR "full stack" OR fullstack OR "ui engineer" '
    'OR "web developer" OR "web engineer" OR javascript OR typescript OR "next.js" '
    'OR "product engineer" OR "software engineer" OR "software developer"')
LINKEDIN_MAX_PAGES = 10     # 10 cards a page
LINKEDIN_DETAIL_CAP = 15    # description fetches per call, generic titles only


def _linkedin_cards(params, retries=None):
    r = _bget("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
              params=params, headers=_HTML, retries=retries)
    # A block is HTTP 999 (requests doesn't treat it as an error) or a bounce to
    # the login wall — both would otherwise read as a quiet "0 postings".
    if r.status_code != 200 or "authwall" in r.url:
        raise RuntimeError(f"LinkedIn refused the request (HTTP {r.status_code})")
    page = r.text
    out = []
    for c in re.findall(r"<li>(.*?)</li>", page, re.S):
        link = re.search(r'href="(https://[a-z.]*linkedin\.com/jobs/view/[^"?]+)', c)
        if not link:
            continue
        grab = lambda pat: html.unescape(m.group(1).strip()) if (m := re.search(pat, c, re.S)) else ""
        jid = re.search(r"(\d{7,})$", link.group(1))
        out.append({
            "id": jid.group(1) if jid else link.group(1),
            "title": grab(r'base-search-card__title[^>]*>\s*(.*?)\s*<'),
            "company": grab(r'base-search-card__subtitle[^>]*>\s*(?:<a[^>]*>)?\s*(.*?)\s*<'),
            "location": grab(r'job-search-card__location[^>]*>\s*(.*?)\s*<'),
            "url": link.group(1), "description": "",
            "posted": grab(r'datetime="([^"]+)"') or None,
        })
    return out


def _linkedin_paged(params):
    out = []
    for page in range(LINKEDIN_MAX_PAGES):
        cards = _linkedin_cards({**params, "start": page * 10})
        out += cards
        if len(cards) < 10:
            break
        time.sleep(1.0)
    return out


def _linkedin_describe(jobs):
    """Description only where the smart gate needs it: generic titles."""
    n = 0
    for job in jobs:
        if n >= LINKEDIN_DETAIL_CAP:
            break
        if (_worth_details(job["title"], job["posted"]) and _location_may_match(job["location"])
                and not _has_token(job["title"], EXPLICIT_TITLE_TERMS)):
            try:
                page = _bget(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job['id']}",
                             headers=_HTML).text
                m = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', page, re.S)
                job["description"] = _strip_html(m.group(1)) if m else ""
            except Exception:
                pass
            n += 1
            time.sleep(0.8)
    return jobs


def fetch_linkedin(company_id):
    jobs = _linkedin_paged({"f_C": company_id, "keywords": LINKEDIN_KEYWORDS,
                            "location": "Worldwide",
                            "f_TPR": f"r{(MAX_AGE_DAYS + 1) * 86400}"})
    for j in jobs:
        j.pop("company", None)          # the CSV row names the company
    return _linkedin_describe(jobs)


def fetch_pinpoint(slug):
    """Pinpoint ATS — {slug}.pinpointhq.com/postings.json."""
    out = []
    for j in _get(f"https://{slug}.pinpointhq.com/postings.json").json().get("data") or []:
        loc = (j.get("job") or {}).get("location") or j.get("location") or {}
        out.append({
            "id": str(j.get("id")), "title": j.get("title", ""),
            "location": _join_locations(loc.get("name"), loc.get("city"), j.get("workplace_type_text")),
            "url": j.get("url", ""),
            "description": _strip_html(" ".join(filter(None, (
                j.get("description"), j.get("key_responsibilities"),
                j.get("skills_knowledge_expertise"))))),
            "posted": j.get("published_at") or j.get("created_at"),
        })
    return out


def fetch_recruitee(slug):
    """Recruitee — {slug}.recruitee.com/api/offers/."""
    return [{
        "id": str(j.get("id")), "title": j.get("title", ""),
        "location": _join_locations(j.get("location"),
                                    [loc.get("name") for loc in j.get("locations") or []],
                                    j.get("country"), "Remote" if j.get("remote") else ""),
        "url": j.get("careers_url", ""),
        "description": _strip_html(f"{j.get('description', '')} {j.get('requirements', '')}"),
        "posted": j.get("published_at") or j.get("created_at"),
    } for j in _get(f"https://{slug}.recruitee.com/api/offers/").json().get("offers") or []]


def fetch_bamboohr(slug):
    """BambooHR careers list — {slug}.bamboohr.com/careers/list. No posted
    date in the list; seen_jobs.json dedupes."""
    out = []
    for j in _get(f"https://{slug}.bamboohr.com/careers/list").json().get("result") or []:
        # atsLocation is often present with every value null; it used to win
        # over the real `location`, so every BambooHR role read as blank =
        # unqualified remote (FISPAN, Showpass, Explorance). Merge both.
        a = {k: v for d in (j.get("location") or {}, j.get("atsLocation") or {})
             for k, v in d.items() if v}
        a.setdefault("state", a.get("province"))
        out.append({
            "id": str(j.get("id")), "title": j.get("jobOpeningName", ""),
            "location": _join_locations(", ".join(x for x in (a.get("city"), a.get("state"),
                                                               a.get("country")) if x),
                                        "Remote" if j.get("isRemote") else ""),
            "url": f"https://{slug}.bamboohr.com/careers/{j.get('id')}",
            "description": "", "posted": None,
        })
    return out


def fetch_teamtailor(slug):
    """Teamtailor career sites publish an RSS feed at /jobs.rss."""
    root = ET.fromstring(_bget(f"https://{slug}.teamtailor.com/jobs.rss",
                               headers={"Accept": "application/rss+xml"}).content)
    out = []
    for it in root.iter("item"):
        locs = [" ".join(filter(None, (el.findtext("{https://teamtailor.com/locations}city"),
                                       el.findtext("{https://teamtailor.com/locations}country"))))
                for el in it.iter("{https://teamtailor.com/locations}location")]
        out.append({
            "id": it.findtext("guid") or it.findtext("link") or "",
            "title": it.findtext("title") or "",
            "location": _join_locations(locs, it.findtext("{https://teamtailor.com/locations}remoteStatus")),
            "url": it.findtext("link") or "",
            "description": _strip_html(it.findtext("description") or ""),
            "posted": it.findtext("pubDate"),
        })
    return out


# --- Big-company career sites found 2026-10-06 by opening each careers page in
# a real browser and reading its network calls. Each replays the page's OWN
# request; a site redesign breaks one quietly, so failures go in the email.

_NAV = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "sec-fetch-mode": "navigate", "sec-fetch-dest": "document",
        "sec-fetch-site": "none", "upgrade-insecure-requests": "1"}


def _json_list_location(raw):
    """TurboHire/Navi send locations as a JSON string: '[{"Address": "..."}]'."""
    try:
        items = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except ValueError:
        return raw or ""
    return _join_locations([(x or {}).get("Address") for x in items if isinstance(x, dict)])


def fetch_meta(_token=None):
    """metacareers.com's own GraphQL call (CareersJobSearchResultsV2DataQuery),
    replayed with the anonymous `lsd` token its job-search page hands out.
    ~1,100 roles in one response; dates come from each candidate's job page.
    The doc_id changes when Meta redeploys — that shows in the email footer."""
    s = requests.Session()
    s.headers.update({"User-Agent": BROWSER_UA["User-Agent"], "Accept-Language": "en-US,en;q=0.9"})
    page = s.get("https://www.metacareers.com/jobsearch/", headers=_NAV, timeout=REQUEST_TIMEOUT).text
    lsd = re.search(r'"LSD",\[\],\{"token":"([^"]+)"', page).group(1)
    name = "CareersJobSearchResultsV2DataQuery"
    variables = {"search_input": {"q": None, "divisions": [], "offices": [], "roles": [],
                                  "leadership_levels": [], "saved_jobs": [], "saved_searches": [],
                                  "sub_teams": [], "teams": [], "is_leadership": False,
                                  "is_remote_only": False, "sort_by_new": True, "results_per_page": None},
                 "viewasUserID": None, "isLoggedIn": False}
    r = s.post("https://www.metacareers.com/graphql", timeout=REQUEST_TIMEOUT * 2, data={
        "av": "0", "__user": "0", "__a": "1", "__comet_req": "31", "lsd": lsd,
        "fb_api_caller_class": "RelayModern", "fb_api_req_friendly_name": name,
        "variables": json.dumps(variables), "server_timestamps": "true",
        "doc_id": "27129360303422352"}, headers={
        "x-fb-lsd": lsd, "x-fb-friendly-name": name, "x-asbd-id": "359341",
        "Origin": "https://www.metacareers.com", "Referer": "https://www.metacareers.com/jobsearch/",
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "*/*",
        "sec-fetch-site": "same-origin", "sec-fetch-mode": "cors", "sec-fetch-dest": "empty"})
    r.raise_for_status()
    rows = json.loads(r.text.split("\n")[0])["data"]["job_search_with_featured_jobs_v2"]["all_jobs"]
    out = [{"id": str(j["id"]), "title": j.get("title", ""),
            "location": _join_locations(j.get("locations") or []),
            "url": f"https://www.metacareers.com/jobs/{j['id']}/",
            "description": "", "posted": None} for j in rows]
    for job in out:
        if _worth_details(job["title"]) and _location_may_match(job["location"]):
            try:
                d = _jsonld_from_html(s.get(job["url"], headers=_NAV, timeout=REQUEST_TIMEOUT).text)
            except Exception:
                continue
            job["posted"] = d.get("datePosted")
            job["description"] = _strip_html(d.get("description", ""))
            time.sleep(0.2)
    return out


def _shopify_role(r):
    href, rid = r.get("href"), r.get("id")
    if not (isinstance(href, str) and href.startswith("/careers/") and rid and r.get("title")):
        return None
    desc = r.get("description")
    locs = r.get("locations") if isinstance(r.get("locations"), list) else []
    return {
        "id": rid, "title": r.get("title") or "",
        "location": _join_locations(r.get("location"), locs),
        "url": "https://www.shopify.com" + href,
        "description": _strip_html(desc) if isinstance(desc, str) else "",
        "posted": None,     # the list carries no posting date
    }


def _walk_json(node):
    """Every dict inside a parsed JSON value, depth first, in document order."""
    stack = [node]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            yield v
            stack.extend(reversed(list(v.values())))
        elif isinstance(v, list):
            stack.extend(reversed(v))


def fetch_shopify(_token=None):
    """shopify.com/careers ships its whole job list inside the page. Since
    Dec 2026 it is plain JSON in <script type="application/json"
    id="rmx-data"> ("roles": [{id, title, href, location(s)...}]); before
    that it was a Remix turbo-stream (kept below as a fallback): one flat
    JSON array where objects point at other entries by index ({"_12": 13} =
    key arr[12], value arr[13]). Roles are found by shape either way."""
    page = _bget("https://www.shopify.com/careers", headers=_HTML).text
    out, seen = [], set()
    for block in re.findall(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for d in _walk_json(data):
            job = _shopify_role(d)
            if job and job["id"] not in seen:
                seen.add(job["id"])
                out.append(job)
    if out:
        return out
    chunks = re.findall(r'streamController\.enqueue\((".*?")\);', page, re.S)
    if not chunks:
        raise RuntimeError("Shopify careers data changed shape (no rmx-data roles, no turbo-stream)")
    arr = json.loads("".join(json.loads(c) for c in chunks).split("\n")[0])

    def resolve(i, depth=0):
        if not isinstance(i, int) or i < 0 or i >= len(arr):
            return None
        v = arr[i]
        if depth > 8:
            return v
        if isinstance(v, dict):
            return {arr[int(k[1:])]: resolve(x, depth + 1) for k, x in v.items()}
        if isinstance(v, list):
            return [resolve(x, depth + 1) for x in v]
        return v

    # Find role objects by shape, not by the wrapper key: the list moved from
    # "jobPostingsWithJobs" to "roles" in Nov 2026 and broke the old lookup.
    # A role is any object with id + title + a /careers/ href.
    keys = {}
    for i, v in enumerate(arr):
        if isinstance(v, str) and v in ("id", "title", "href") and v not in keys:
            keys[v] = f"_{i}"
    if len(keys) < 3:
        raise RuntimeError("Shopify careers data changed shape (no id/title/href keys)")
    for i, v in enumerate(arr):
        if not (isinstance(v, dict) and all(k in v for k in keys.values())):
            continue
        job = _shopify_role(resolve(i) or {})
        if job and job["id"] not in seen:
            seen.add(job["id"])
            out.append(job)
    if not out:
        raise RuntimeError("Shopify careers data changed shape (no roles found)")
    return out


def fetch_sap(_token=None):
    """jobs.sap.com (SmartRecruiters behind a Next.js site) embeds each results
    page's jobs as JSON in the HTML: 12 a page, newest first."""
    out, seen, page, pages = [], set(), 1, 1
    while page <= min(pages, 40):
        h = _bget(f"https://jobs.sap.com/en/jobs/?page={page}", headers=_HTML).text.replace('\\"', '"')
        m = re.search(r'"totalPages":(\d+)', h)
        pages = int(m.group(1)) if m else page
        for jid, body in re.findall(r'\{"id":"(\d{12,})",("title".*?)\}', h):
            if jid in seen:
                continue
            seen.add(jid)
            f = dict(re.findall(r'"(\w+)":"((?:[^"\\]|\\.)*)"', body))
            text = lambda k: json.loads(f'"{f.get(k, "")}"')
            out.append({
                "id": jid, "title": text("title"),
                "location": _join_locations(text("locations"),
                                            "Remote" if f.get("workPattern") == "Remote" else ""),
                "url": "https://jobs.sap.com" + text("url"),
                "description": "", "posted": f.get("displayDate"),
            })
        page += 1
    return out


def fetch_zoho_recruit(source):
    """Zoho Recruit career sites' public Job_Openings JSON. token = a careers
    host (careers.zohocorp.com) or the full URL of a company's proxy of the same
    data (Quadeye: www.quadeye.com/api/zoho-recruit/job-openings)."""
    url = source if source.startswith("http") else (
        f"https://{source}/recruit/v2/public/Job_Openings?pagename=Careers&source=CareerSite"
        "&extra_fields=%5B%22Remote_Job%22%2C%22Job_Description%22%5D")
    out = []
    for j in _bget(url).json().get("data") or []:
        where = ", ".join(x for x in (j.get("City"), j.get("State"),
                                       j.get("Country1") or j.get("Country")) if x)
        out.append({
            "id": str(j.get("id")),
            "title": j.get("Posting_Title") or j.get("Job_Opening_Name") or "",
            "location": _join_locations(where, "Remote" if j.get("Remote_Job") else ""),
            "url": j.get("$url") or url,
            "description": _strip_html(j.get("Job_Description") or ""),
            "posted": j.get("Date_Opened") or j.get("Created_Time"),
        })
    return out


def fetch_turbohire(token):
    """TurboHire career pages (Flipkart): an anonymous token, then the same
    filteredjobs POST the page makes. token = "<sub>.turbohire.co/<orgId>"."""
    host, org = token.split("/", 1)
    origin = {"Origin": f"https://{host}", "Referer": f"https://{host}/"}
    tok = _bget("https://api.turbohire.co/api/token/noauth", headers=origin).json()["access_token"]
    blank = {"Value": None, "FilterType": 0}
    body = {"SortByV2": {"Key": "PostedDate", "Order": 2}, "BunitIds": blank, "Experience": blank,
            "JobTypes": blank, "JobTypeV2": blank, "Locations": blank, "CreatedDate": blank,
            "Compensation": blank, "Skills": blank, "Keyword": "", "ClientIds": blank,
            "Department": "", "CustomFields": {}}
    d = _bpost(f"https://api.turbohire.co/api/careerpagev2/filteredjobs?orgId={org}&pageType=0",
               body, headers={**origin, "Authorization": f"Bearer {tok}"}).json()
    return [{"id": j.get("JobId"), "title": j.get("JobTitle", ""),
             "location": _json_list_location(j.get("Location")),
             "url": f"https://{host}/job/publicjobs/{j.get('JobId')}",
             "description": _strip_html(j.get("JobDescV2") or ""),
             "posted": j.get("PublishedDate") or j.get("UpdatedDate")} for j in d.get("Result") or []]


def fetch_navi(_token=None):
    """navi.com/api/careers/jobs — Navi's own proxy of its TurboHire board."""
    return [{"id": j.get("JobId"), "title": j.get("JobTitle", ""),
             "location": _json_list_location(j.get("Location")),
             "url": j.get("ApplyUrl") or "https://navi.com/careers/jobs",
             "description": _strip_html(j.get("JobDescription") or ""),
             "posted": j.get("PublishedDate") or j.get("CreatedDate")}
            for j in _bget("https://navi.com/api/careers/jobs").json().get("Jobs") or []]


def fetch_avature_rss(base):
    """Avature career sites publish an RSS feed of the newest 20 postings
    (Bloomberg; its main site sits behind a bot wall, the feed doesn't).
    The feed has no location, so candidates' job pages are read for it; until
    then the location is "Location unknown", which the gate rejects."""
    root = ET.fromstring(_bget(f"https://{base}/SearchJobs/feed/",
                               headers={"Accept": "application/rss+xml"}).content)
    out = []
    for it in root.iter("item"):
        link = it.findtext("link") or ""
        out.append({"id": link.rstrip("/").split("/")[-1], "title": (it.findtext("title") or "").strip(),
                    "location": "Location unknown", "url": link, "description": "",
                    "posted": it.findtext("pubDate")})
    for job in out:
        if _worth_details(job["title"], job["posted"]):
            try:
                page = _bget(job["url"], headers=_HTML).text
            except Exception:
                continue
            fields = dict(re.findall(r'field__label">\s*([^<]+?)\s*</div>\s*<div class="[^"]*field__value">'
                                     r'(.*?)</div>', page, re.S))
            job["location"] = _strip_html(fields.get("Location", "")) or job["location"]
            m = re.search(r'"schemaField_3_305":"(.*?)","', page)
            job["description"] = _strip_html(json.loads(f'"{m.group(1)}"')) if m else ""
            time.sleep(0.2)
    return out


def fetch_zalando(_token=None):
    """jobs.zalando.com renders 15 job cards per page server-side."""
    out, seen = [], set()
    for page in range(1, 41):
        h = _bget(f"https://jobs.zalando.com/en/jobs?page={page}", headers=_HTML).text
        cards = re.findall(r'<a href="(/en/jobs/(\d+)-[^"]+)"><article.*?<h2[^>]*>(.*?)</h2>(.*?)</article>',
                           h, re.S)
        fresh = [c for c in cards if c[1] not in seen]
        if not fresh:
            break
        for href, jid, title, rest in fresh:
            seen.add(jid)
            bits = [b for b in (_strip_html(x) for x in re.split(r"<[^>]+>", rest)) if b and b != "View job"]
            out.append({"id": jid, "title": _strip_html(title),
                        "location": bits[1] if len(bits) > 1 else "",
                        "url": f"https://jobs.zalando.com{href}", "description": "", "posted": None})
        time.sleep(0.3)
    # Cards have no description, so generic titles ("Senior Software Engineer –
    # SAP ABAP") would sail through the smart gate; read candidates' pages.
    for job in out:
        if _worth_details(job["title"]) and _location_may_match(job["location"]):
            try:
                page = _bget(job["url"], headers=_HTML).text
            except Exception:
                continue
            job["description"] = _strip_html(" ".join(re.findall(r"<(?:p|li)[^>]*>(.*?)</(?:p|li)>", page, re.S)))
            time.sleep(0.2)
    return out


_DESHAW_CITIES = {"BLR": "Bengaluru, India", "GGM": "Gurugram, India", "HYD": "Hyderabad, India"}


def fetch_deshaw(page_url):
    """D. E. Shaw lists every opening in its careers page HTML — the US site
    (deshaw.com/careers/choose-your-path) and the India one
    (deshawindia.com/careers, locations as BLR / GGM / HYD codes)."""
    url = page_url if page_url.startswith("http") else f"https://{page_url}"
    base = "https://" + urlparse(url).netloc
    h = _bget(url, headers=_NAV).text
    out = []
    for jid, block in re.findall(r'<div class="job" data-job-id="(\d+)">(.*?)</a>', h, re.S):
        href = re.search(r'href="(/careers/[^"]+)"', block)
        name = re.search(r'class="job-display-name">([^<]+)<', block)
        loc = re.search(r'class="location">([^<]*)<', block)
        blurb = re.search(r'job-display-name">[^<]+</span><span>(.*?)</span>', block, re.S)
        if href and name:
            where = _strip_html(loc.group(1)) if loc else ""
            where = _join_locations([_DESHAW_CITIES.get(c, c) for c in where.split("/")])
            out.append({"id": jid, "title": _strip_html(name.group(1)), "location": where,
                        "url": base + href.group(1),
                        "description": _strip_html(blurb.group(1)) if blurb else "", "posted": None})
    return out


def fetch_optiver(_token=None):
    """optiver.com/join-us/jobs publishes its current openings as a schema.org
    ItemList; the city is a path segment of each job URL."""
    h = _bget("https://www.optiver.com/join-us/jobs/", headers=_NAV).text
    out = []
    for name, url in re.findall(r'"@type":"ListItem","name":"([^"]+)","url":"([^"]+)"', h):
        parts = [p for p in url.split("/") if p]
        city = parts[3].replace("-", " ").title() if len(parts) > 4 else ""
        out.append({"id": parts[-1], "title": html.unescape(name).strip(), "location": city,
                    "url": "https://www.optiver.com" + url, "description": "", "posted": None})
    return out


def fetch_citadel(host):
    """Citadel / Citadel Securities careers lists (10 cards a page, server-
    rendered; plain requests get a stub page, full browser headers get it)."""
    out, seen = [], set()
    for page in range(1, 21):
        try:
            h = _bget(f"https://{host}/careers/open-opportunities/"
                      + (f"?page={page}" if page > 1 else ""), headers=_NAV).text
        except requests.HTTPError:
            if page == 1:
                raise
            break       # later pages load over admin-ajax; page 1 = newest 10
        cards = re.findall(r'class="careers-listing-card[^"]*"\s+href="([^"]+)".*?<h2[^>]*>(.*?)</h2>'
                           r'.*?careers-listing-card__location">\s*(.*?)\s*</div>', h, re.S)
        fresh = [c for c in cards if c[0] not in seen]
        if not fresh:
            break
        for url, title, loc in fresh:
            seen.add(url)
            out.append({"id": url.rstrip("/").split("/")[-1], "title": _strip_html(title),
                        "location": _strip_html(loc), "url": url, "description": "", "posted": None})
        time.sleep(0.3)
    return out


def fetch_sea(_token=None):
    """Sea / Shopee careers (ats.workatsea.com): the job list names regions and
    cities by id, so the site's own meta call supplies the names. No dates —
    a role shows the first time it's seen."""
    meta = _bget("https://ats.workatsea.com/ats/api/v1/user/meta/slice/"
                 "?flags=2147851120&from_career=true").json().get("data") or {}
    cities = {loc.get("city_id"): f"{loc.get('city_name')}, {loc.get('region_name')}"
              for loc in meta.get("flat_locations") or []}
    regions = {loc.get("region_id"): loc.get("region_name") for loc in meta.get("flat_locations") or []}
    out, offset = [], 0
    while offset < SEA_MAX_POSTINGS:
        d = _bget(f"https://ats.workatsea.com/ats/api/v1/user/job/list/?limit=50&offset={offset}"
                  ).json().get("data") or {}
        jobs = d.get("job_list") or []
        for j in jobs:
            out.append({
                "id": str(j.get("id")), "title": j.get("job_name", ""),
                "location": cities.get(j.get("city_id")) or regions.get(j.get("region_id")) or "",
                "url": f"https://careers.shopee.sg/job-detail/{j.get('id')}",
                "description": _strip_html(f"{j.get('job_description', '')} {j.get('requirements', '')}"),
                "posted": None,
            })
        offset += len(jobs)
        if not jobs or offset >= (d.get("total_count") or 0):
            break
        time.sleep(0.2)
    return out


def fetch_bending_spoons(_token=None):
    """jobs.bendingspoons.com ships every open role in its Next.js page data."""
    page = _bget("https://jobs.bendingspoons.com/", headers=_HTML).text
    data = json.loads(re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S).group(1))
    out = []
    for j in (data.get("props", {}).get("pageProps", {}).get("list") or []):
        if j.get("status") not in (None, "active") or j.get("isEvent"):
            continue
        offices = [o.get("title") for o in j.get("officeLocations") or []]
        out.append({
            "id": str(j.get("id")), "title": j.get("jobTitle", ""),
            "location": _join_locations(offices, "Remote, Europe" if j.get("availableAsRemoteInDefaultCountries") else ""),
            "url": f"https://jobs.bendingspoons.com/positions/{j.get('id')}",
            "description": _strip_html(" ".join(filter(None, [j.get("highLevelDescription")] + list(j.get("responsibilities") or [])))),
            "posted": None,
        })
    return out


_GERMAN_COUNTRIES = {
    "indien": "India", "deutschland": "Germany", "vereinigtes königreich": "United Kingdom",
    "großbritannien": "United Kingdom", "irland": "Ireland", "spanien": "Spain",
    "frankreich": "France", "italien": "Italy", "polen": "Poland", "rumänien": "Romania",
    "niederlande": "Netherlands", "belgien": "Belgium", "österreich": "Austria",
    "schweiz": "Switzerland", "luxemburg": "Luxembourg", "singapur": "Singapore",
    "vereinigte arabische emirate": "United Arab Emirates", "kanada": "Canada",
    "australien": "Australia", "hongkong": "Hong Kong", "vereinigte staaten": "United States",
    "usa": "United States", "tschechien": "Czech Republic", "philippinen": "Philippines",
    "japan": "Japan", "china": "China", "portugal": "Portugal", "schweden": "Sweden",
}


def fetch_deutschebank(_token=None):
    """Deutsche Bank's careers search API (api-deutschebank.beesite.de), newest
    first. It answers with German country names ("Indien"), mapped here."""
    out, first = [], 1
    while first <= DEUTSCHEBANK_MAX_POSTINGS:
        query = {"LanguageCode": "en", "SearchParameters": {
            "FirstItem": first, "CountItem": 100,
            "Sort": [{"Criterion": "PublicationStartDate", "Direction": "DESC"}],
            "MatchedObjectDescriptor": ["PositionID", "PositionTitle", "PositionLocation.CountryName",
                                        "PositionLocation.CityName", "PublicationStartDate"]},
            "SearchCriteria": []}
        res = _bget("https://api-deutschebank.beesite.de/search/",
                    params={"data": json.dumps(query)}).json().get("SearchResult") or {}
        items = res.get("SearchResultItems") or []
        for it in items:
            m = it.get("MatchedObjectDescriptor") or {}
            locs = [", ".join(x for x in (loc.get("CityName"),
                                          _GERMAN_COUNTRIES.get((loc.get("CountryName") or "").lower(),
                                                                loc.get("CountryName"))) if x)
                    for loc in m.get("PositionLocation") or []]
            out.append({
                "id": str(m.get("PositionID") or it.get("MatchedObjectId")),
                "title": m.get("PositionTitle", ""), "location": _join_locations(locs),
                "url": f"https://careers.db.com/professionals/search-roles/#/professional/job/{m.get('PositionID')}",
                "description": "", "posted": m.get("PublicationStartDate"),
            })
        first += len(items)
        if (not items or first > (res.get("SearchResultCountAll") or 0)
                or _older_than_cutoff(items[-1].get("MatchedObjectDescriptor", {}).get("PublicationStartDate"))):
            break
        time.sleep(0.2)
    return out


def fetch_zerodha(_token=None):
    """careers.zerodha.com/api/jobs — Zerodha's own (rarely non-empty) list."""
    out = []
    for j in _bget("https://careers.zerodha.com/api/jobs").json().get("data") or []:
        title = j.get("title") or j.get("name") or j.get("position") or ""
        out.append({"id": str(j.get("id") or j.get("slug") or title), "title": title,
                    "location": j.get("location") or "Bengaluru, India",
                    "url": "https://careers.zerodha.com/#job-openings",
                    "description": _strip_html(j.get("description") or ""),
                    "posted": j.get("created_at") or j.get("updated_at")})
    return out


def _phenom_location(j):
    """A Phenom job's places. Most sites fill multi_location / cityStateCountry;
    eBay leaves both empty and keeps the place only in
    standardised_multi_location ("Toronto,Ontario,Canada"), which its search
    list doesn't carry, so fetch_phenom also reads it off the job page."""
    std = []
    for x in j.get("standardised_multi_location") or []:
        if isinstance(x, dict):
            q = x.get("standardisedMapQueryLocation") or ", ".join(filter(None, (
                x.get("standardisedCity"), x.get("standardisedState"), x.get("standardisedCountry"))))
            std.append(re.sub(r",\s*", ", ", q or ""))
    def place(x):
        # eBay and Manulife now send multi_location entries as objects
        # ({"cityStateCountry": "Toronto, Ontario, Canada", ...}); printed
        # as-is they put a raw dict in the email's location line
        if isinstance(x, dict):
            return (x.get("cityStateCountry") or x.get("locationName") or ", ".join(
                filter(None, (x.get("city"), x.get("state"), x.get("country"))))) or ""
        return x or ""
    multi = [place(x) for x in j.get("multi_location") or []]
    return _join_locations(multi, place(j.get("cityStateCountry") or j.get("location")), std)


def fetch_phenom(token):
    """Phenom People career sites (G42, TII, Majid Al Futtaim). token =
    "host/country/lang" as in the site's URL (careers.g42.ai/global/en).
    Replays the search page's own /widgets call (ddoKey refineSearch); the
    site id (refNum) is read off the page. It ignores "Most recent", so the
    whole list is paged; descriptions sit in each job page's phApp.ddo JSON."""
    host, country, lang = token.split("/")
    site = f"https://{host}/{country}/{lang}"
    ref = re.search(r'"refNum"\s*:\s*"([^"]+)"',
                    _bget(f"{site}/search-results", headers=_HTML).text).group(1)
    out, start = [], 0
    while start < PHENOM_MAX_POSTINGS:
        d = _bpost(f"https://{host}/widgets", {
            "lang": f"{lang}_{country}", "deviceType": "desktop", "country": country,
            "pageName": "search-results", "ddoKey": "refineSearch", "sortBy": "Most recent",
            "subsearch": "", "from": start, "jobs": True, "counts": False, "all_fields": [],
            "size": 50, "clearAll": False, "jdsource": "facets", "isSliderEnable": False,
            "siteType": "external", "keywords": "", "global": True, "selected_fields": {},
            "locationData": {}, "refNum": ref}).json().get("refineSearch") or {}
        jobs = (d.get("data") or {}).get("jobs") or []
        for j in jobs:
            out.append({
                "id": str(j.get("jobId") or j.get("reqId")), "title": j.get("title", ""),
                "location": _phenom_location(j),
                "url": f"{site}/job/{j.get('jobId')}",
                "description": "", "posted": j.get("postedDate") or j.get("dateCreated"),
            })
        start += len(jobs)
        if not jobs or start >= (d.get("totalHits") or 0):
            break
        time.sleep(0.2)
    for job in out:
        if _worth_details(job["title"], job["posted"]) and _location_may_match(job["location"]):
            try:
                page = _bget(job["url"], headers=_HTML).text
                ddo = json.loads(re.search(r"phApp\.ddo\s*=\s*(\{.*?\});\s*phApp\.", page, re.S).group(1))
                dj = ddo["jobDetail"]["data"]["job"]
                job["description"] = _strip_html(dj.get("description") or "")
                job["location"] = _join_locations(job["location"], _phenom_location(dj))
            except Exception:
                pass
            time.sleep(0.2)
    return out


def fetch_revolut_people(slug):
    """Revolut People career sites (Huspy): revolutpeople.com/{slug}/public/careers.
    The list has no description or date; v2 serves one posting with both."""
    base = f"https://revolutpeople.com/api/{slug}/external"
    out, page = [], 1
    while page <= 20:
        d = _bget(f"{base}/v3/postings?page={page}").json()
        for j in d.get("results") or []:
            locs = j.get("locations") or []
            # the site's own links: title slug (digits split off: "b-2-b") + id
            t = re.sub(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])", "-", j.get("title", ""))
            t = re.sub(r"[\W_]+", "-", t.lower()).strip("-")
            out.append({
                "id": j["id"], "title": j.get("title", ""),
                "location": _join_locations(
                    [", ".join(x for x in (loc.get("name"), (loc.get("country") or {}).get("name")) if x)
                     for loc in locs], "Remote" if any(loc.get("type") == "remote" for loc in locs) else ""),
                "url": f"https://revolutpeople.com/{slug}/public/careers/position/{t}-{j['id']}",
                "description": "", "posted": None,
            })
        if not (d.get("pages") or {}).get("next"):
            break
        page += 1
    for job in out:
        if _worth_details(job["title"]) and _location_may_match(job["location"]):
            try:
                det = _bget(f"{base}/v2/postings/{job['id']}").json()
                job["description"] = _strip_html(det.get("description") or "")
                job["posted"] = det.get("creation_date_time")
            except Exception:
                pass
    return out


def fetch_deriv(_token=None):
    """join.deriv.careers/api/job-openings: every open Deriv role (Dubai,
    Cyberjaya, Malta...) with its description, in one call. No dates."""
    out = []
    for j in _bget("https://join.deriv.careers/api/job-openings").json():
        if (j.get("status") or "open") != "open":
            continue
        out.append({
            "id": str(j["id"]), "title": j.get("title", ""),
            "location": _join_locations([loc.get("location") for loc in j.get("locations") or []],
                                        j.get("location")),
            "url": f"https://join.deriv.careers/jobs/{j['id']}",
            "description": _strip_html(" ".join(filter(None, (j.get("description"), j.get("requirements"))))),
            "posted": j.get("created_at"),
        })
    return out


def fetch_emirates(_token=None):
    """emiratesgroupcareers.com's own job API: every open Emirates Group role
    (Emirates, dnata...) with its description, in one response. Its
    redirectionurl is the apply form, so links go to the Avature job page."""
    data = _bget("https://www.emiratesgroupcareers.com/api/v1/jobs?title=&brand=&category="
                 "&location=&jobcategory=&showAll=false").json().get("data") or []
    out = []
    for j in data:
        city, state = j.get("city"), j.get("state")
        out.append({
            "id": str(j.get("reqid")), "title": (j.get("title") or "").strip(),
            "location": ", ".join(x for x in (city, state if state != city else None, j.get("country")) if x)
                        or j.get("location") or "",
            "url": f"https://external.emiratesgroupcareers.com/careersmarketplace/JobDetail/{j.get('reqid')}",
            "description": _strip_html(j.get("jobdescription") or ""),
            "posted": j.get("postingdate"),
        })
    return out


# --------------------------------------------------------------------------- #
# Official government job portals (owner, 2026-10-24). Search-based, not one
# company's board: the CSV token is the search keyword (several with "|"), each
# job carries its real `employer`, and `via` says why the posting is open to
# someone applying from India. Detail calls only for candidates, as elsewhere.
# --------------------------------------------------------------------------- #

PORTAL_DAYS = 30            # how far back the portal searches look
PORTAL_MAX_PER_QUERY = 200


def _ba_headers():
    return {"X-API-Key": "jobboerse-jobsuche", "User-Agent": UA["User-Agent"],
            "Accept": "application/json"}


def fetch_ba_jobsuche(keyword):
    """Germany: Bundesagentur für Arbeit Jobbörse — the official federal job
    portal, and the data behind "Make it in Germany". Germany has no sponsor
    licence: any employer can hire through an EU Blue Card once the salary
    threshold is met. Temp agencies (zeitarbeit) and private placement agencies
    (pav) are excluded at the source. List: v6 API; description: v4 jobdetails
    (v6 jobdetails and v4 search refuse the public key since 2026)."""
    base = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc"
    out, page = [], 1
    while len(out) < PORTAL_MAX_PER_QUERY:
        d = _request("GET", f"{base}/v6/jobs", headers=_ba_headers(), params={
            "was": keyword, "angebotsart": 1, "zeitarbeit": "false", "pav": "false",
            "veroeffentlichtseit": PORTAL_DAYS, "size": 100, "page": page}).json()
        items = d.get("ergebnisliste") or []
        for j in items:
            locs = [", ".join(x for x in ((l.get("adresse") or {}).get("ort"), "Germany") if x)
                    for l in j.get("stellenlokationen") or []]
            ref = j.get("referenznummer") or ""
            out.append({
                "id": ref, "title": j.get("stellenangebotsTitel", ""),
                "location": _join_locations(locs) or "Germany",
                "url": f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}",
                "description": "", "posted": j.get("datumErsteVeroeffentlichung")
                or (j.get("veroeffentlichungszeitraum") or {}).get("von"),
                "employer": j.get("firma") or "",
                "via": "Germany's federal job portal (Bundesagentur für Arbeit); EU Blue Card route",
            })
        if len(items) < 100 or page * 100 >= (d.get("maxErgebnisse") or 0):
            break
        page += 1
    for job in out:
        if _worth_details(job["title"], job["posted"]):
            try:
                ref = base64.b64encode(job["id"].encode()).decode()
                det = _request("GET", f"{base}/v4/jobdetails/{ref}", headers=_ba_headers()).json()
                job["description"] = _strip_html(det.get("stellenangebotsBeschreibung", ""))
            except Exception:
                pass
    return out


JOBBANK_MAX_PAGES = 20     # 25 a page; the internationally-open pool is ~60
JOBBANK_ANY_MAX_PAGES = 120  # all employers (owner, 2026-11-26): ~3,000 newest


def fetch_jobbank(keyword):
    """Canada: Job Bank (Government of Canada), filtered to postings whose
    employer accepts "other candidates, with or without a valid Canadian work
    permit" (fglo=1) — the employers hiring through an LMIA or an exemption.
    Canada-wide. `keyword` is a search string, or "noc:21231,21232,..." to take
    every posting in those occupations — twice what keyword searches found,
    since Job Bank titles are NOC-style ("developer, software"). Prefix "any:"
    drops the international filter: every employer advertising in Canada
    (owner, 2026-11-26: "all companies that hire in Canada"); the detail page
    still tells which ones accept candidates without a permit. No JSON API:
    the search results and posting pages are server-rendered."""
    out, seen_ids = [], set()
    any_employer = keyword.startswith("any:")
    keyword = keyword[4:] if any_employer else keyword
    query = ({"fn21": keyword[4:].split(",")} if keyword.startswith("noc:")
             else {"searchstring": keyword})
    if not any_employer:
        query["fglo"] = 1
    backfill = _backfilling()
    for page in range(1, (JOBBANK_ANY_MAX_PAGES if any_employer else JOBBANK_MAX_PAGES) + 1):
        page_html = _bget("https://www.jobbank.gc.ca/jobsearch/jobsearch", headers=_HTML, params={
            **query, "sort": "D", "page": page}).text
        blocks = re.findall(r'<article id="article-(\d+)"(.*?)</article>', page_html, re.S)
        for jid, b in blocks:
            if jid in seen_ids:
                continue
            seen_ids.add(jid)
            # <li> fields run to </li>: the location <li> opens with an icon
            # <span>, so stopping at the first </span> lost every city
            g = lambda cls: _strip_html((re.search(rf'<li class="{cls}"[^>]*>(.*?)</li>', b, re.S)
                                         or re.search(rf'class="{cls}"[^>]*>(.*?)</span>', b, re.S)
                                         or [None, ""])[1])
            loc = re.sub(r"^Location\s*", "", g("location"))
            title = re.sub(r"^([\w-]+), (.+)$", r"\2 \1", g("noctitle"))   # "developer, software"
            out.append({
                "id": jid, "title": title,
                "location": _join_locations(loc, "Canada"),
                "url": f"https://www.jobbank.gc.ca/jobsearch/jobposting/{jid}",
                "description": "", "posted": g("date"), "employer": g("business"),
                "via": ("Job Bank (Government of Canada): Canadian employer; it did not say it "
                        "accepts candidates without a work permit, so ask about an LMIA"
                        if any_employer else
                        "Job Bank (Government of Canada): employer accepts candidates without a "
                        "Canadian work permit (LMIA / exemption route)"),
            })
        if not blocks:
            break
        # newest first: past the freshness window there's nothing new to find
        if not backfill and all(_older_than_cutoff(
                _strip_html((re.search(r'class="date"[^>]*>(.*?)</li>', b, re.S) or [None, ""])[1]))
                for _, b in blocks):
            break
        time.sleep(0.5)
    for job in out:
        if _worth_details(job["title"], job["posted"]):
            try:
                p = _bget(job["url"], headers=_HTML).text
                body = p[p.find("job-posting-details"):]
                body = body[:body.find("Who can apply") + 400] if "Who can apply" in body else body[:20000]
                text = _strip_html(body)
                # "Experience: 2 years to less than 3 years" / "7 months to less
                # than 1 year" -> a sentence years_required() can read
                m = re.search(r"Experience:\s*(?:(\d+)\s+years?|\d+\s+months?)", text)
                if m:
                    text += f" Requires {m.group(1) or 1} years of experience."
                job["description"] = text
                if any_employer and "without a valid Canadian work permit" in text:
                    job["_dup"] = True      # the international (fglo=1) row reports it
            except Exception:
                pass
    return [j for j in out if not j.pop("_dup", False)]


def fetch_jobtech(keyword):
    """Sweden: Arbetsförmedlingen's Platsbanken via its official open JobSearch
    API (JobTech). A Swedish work permit needs the job advertised in Sweden and
    the EU for 10 days — Platsbanken ads are, and any employer can then hire."""
    out, offset = [], 0
    since = (datetime.now(timezone.utc) - timedelta(days=PORTAL_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    while offset < PORTAL_MAX_PER_QUERY:
        d = _get("https://jobsearch.api.jobtechdev.se/search", params={
            "q": keyword, "limit": 100, "offset": offset, "published-after": since}).json()
        hits = d.get("hits") or []
        for h in hits:
            addrs = h.get("workplace_addresses") or [h.get("workplace_address") or {}]
            out.append({
                "id": str(h.get("id")), "title": h.get("headline", ""),
                "location": _join_locations([", ".join(x for x in (a.get("municipality") or a.get("city"),
                                                                    "Sweden") if x) for a in addrs]),
                "url": h.get("webpage_url") or f"https://arbetsformedlingen.se/platsbanken/annonser/{h.get('id')}",
                "description": (h.get("description") or {}).get("text") or "",
                "posted": h.get("publication_date"), "employer": (h.get("employer") or {}).get("name") or "",
                "via": "Platsbanken (Arbetsförmedlingen): advertised EU-wide as a Swedish work permit requires",
            })
        offset += 100
        if len(hits) < 100:
            break
    return out


def fetch_tyomarkkinatori(keyword):
    """Finland: Job Market Finland (Työmarkkinatori, the TE services' portal).
    Search POST, then the public posting endpoint for candidates' text."""
    out, page = [], 0
    while len(out) < PORTAL_MAX_PER_QUERY:
        d = _bpost("https://tyomarkkinatori.fi/api/jobpostingfulltext/search/v1/search",
                   {"query": keyword, "paging": {"pageNumber": page, "pageSize": 50}}).json()
        items = d.get("content") or []
        for c in items:
            loc = c.get("location") or {}
            towns = [(m.get("label") or {}).get("en") or (m.get("label") or {}).get("fi")
                     for m in loc.get("municipalities") or []]
            title = c.get("title") or {}
            emp = c.get("employer") or {}
            out.append({
                "id": c.get("id"), "title": title.get("en") or title.get("fi") or title.get("sv") or "",
                "location": _join_locations([f"{t}, Finland" for t in towns if t]) or "Finland",
                "url": f"https://tyomarkkinatori.fi/en/personal-customers/vacancies/{c.get('id')}",
                "description": "", "posted": c.get("publishDate"),
                "employer": emp.get("name") or next(iter((emp.get("ownerName") or {}).values()), "")
                            or emp.get("ownerOfficeName") or "",
                "via": "Job Market Finland (TE services); specialist / EU Blue Card permit route",
            })
        page += 1
        if len(items) < 50 or page >= (d.get("totalPages") or 0):
            break
    for job in out:
        if _worth_details(job["title"], job["posted"]):
            try:
                det = _bget(f"https://tyomarkkinatori.fi/api/jobposting-new/v1/public/jobpostings/{job['id']}").json()
                pos = det.get("position") or {}
                pick = lambda o: (o or {}).get("en") or (o or {}).get("fi") or (o or {}).get("sv") or ""
                job["description"] = _strip_html(" ".join(filter(None, (
                    pick(pos.get("jobDescription")), pick(pos.get("wagePrincipleInfo"))))))
            except Exception:
                pass
    return out


ATTRAX_MAX_PAGES = 30      # 12 tiles a page


def fetch_attrax(host):
    """Attrax career sites (Wise: wise.jobs). The /jobs page is server-rendered,
    12 vacancy tiles per ?page=N; each tile has the id, title, a free-text
    location and the country as a CSS class ("attrax-vacancy-tile--uk").
    Candidates get their job page's schema.org JobPosting for date + text."""
    out, seen_ids = [], set()
    for page in range(1, ATTRAX_MAX_PAGES + 1):
        html_page = _bget(f"https://{host}/jobs", headers=_HTML,
                          params={"page": page}).content.decode("utf-8", "replace")
        tiles = re.findall(r'class="([^"]*attrax-vacancy-tile[^"]*)"\s+data-jobid="(\d+)"(.*?)'
                           r'(?=class="[^"]*attrax-vacancy-tile[^"]*"\s+data-jobid=|$)', html_page, re.S)
        new = 0
        for classes, jid, body in tiles:
            if jid in seen_ids:
                continue
            seen_ids.add(jid); new += 1
            link = re.search(r'href="(/job/[^"]+)"[^>]*>(.*?)</a>', body, re.S)
            loc = re.search(r'location-freetext.*?item-value">(.*?)</p>', body, re.S)
            country = [c.split("--")[1].replace("-", " ") for c in classes.split()
                       if c.startswith("attrax-vacancy-tile--") and c.split("--")[1]
                       not in ("all", "no-author")]
            out.append({
                "id": jid, "title": _strip_html(link.group(2)) if link else "",
                "location": _join_locations(_strip_html(loc.group(1)) if loc else "", country[-1:] if country else []),
                "url": f"https://{host}{link.group(1)}" if link else f"https://{host}/jobs",
                "description": "", "posted": None,
            })
        if not new:
            break
        time.sleep(0.3)
    for job in out:
        if _worth_details(job["title"]) and _location_may_match(job["location"]):
            try:
                d = _jsonld_job(job["url"])
            except Exception:
                continue
            job["posted"] = d.get("datePosted")
            job["description"] = _strip_html(d.get("description", ""))
            job["location"] = _join_locations(job["location"], _jsonld_location(d))
    return out


def fetch_deel_careers(_token=None):
    """Deel's own openings (Deel hosts other companies' boards, not its own):
    deel.com/careers embeds the full list in its Next.js payload — title,
    every location, Ashby publish date and id. Candidates get the job page's
    schema.org JobPosting from jobs.deel.com for the description."""
    page = _bget("https://www.deel.com/careers/", headers=_HTML).text.replace('\\"', '"')
    out, seen_ids = [], set()
    for chunk in page.split('{"id":0,"attributes":{')[1:]:
        jid = re.search(r'"ashby_id":"([0-9a-f-]{36})"', chunk)
        if not jid or jid.group(1) in seen_ids or '"is_listed":false' in chunk[:3000]:
            continue
        seen_ids.add(jid.group(1))
        title = re.search(r'"title":"(.*?)"', chunk)
        locs = re.search(r'"all_locations":\[(.*?)\]', chunk)
        posted = re.search(r'"ashby_published_date":"([^"]*)"', chunk)
        out.append({
            "id": jid.group(1), "title": title.group(1) if title else "",
            "location": _join_locations(re.findall(r'"([^"]+)"', locs.group(1)) if locs else []),
            "url": f"https://jobs.deel.com/deel/job-details/{jid.group(1)}",
            "description": "", "posted": posted.group(1) if posted else None,
        })
    for job in out:
        if _worth_details(job["title"], job["posted"]) and _location_may_match(job["location"]):
            try:
                job["description"] = _strip_html(_jsonld_job(job["url"]).get("description", ""))
            except Exception:
                pass
    return out


SITEMAP_DETAILS_MAX = 150      # job-page calls per sitemap board per run, newest first
_ID_SEGMENT = re.compile(r"^[A-Za-z]{0,4}-?\d{4,}$")     # r21002, R2000719901, 35590


def _sitemap_urls(url, depth=0):
    """(loc, lastmod) pairs from a sitemap, following a sitemap index once
    (careers.loblaw.ca's job sitemap has a hash in its name that changes).
    Asks for XML: jobs.gartner.com answers 406 to the default JSON Accept."""
    xml = _request("GET", url, headers={**UA, "Accept": "application/xml,text/xml;q=0.9,*/*;q=0.8"}).text
    if "<sitemapindex" in xml[:2000] and depth == 0:
        out = []
        for child in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)[:20]:
            out += _sitemap_urls(html.unescape(child), 1)
        return out
    out = []
    for block in re.findall(r"<url>(.*?)</url>", xml, re.S):
        loc = re.search(r"<loc>\s*([^<\s]+)\s*</loc>", block)
        mod = re.search(r"<lastmod>\s*([^<\s]+)\s*</lastmod>", block)
        if loc:
            out.append((html.unescape(loc.group(1)), mod.group(1) if mod else None))
    return out


def _sitemap_id_title(url, prefix):
    """Job id and a title guess from a role URL. Framer: /careers/<slug>;
    Criteo: /en/jobs/r21002/<slug>/; Loblaw: /<slug>/job/R2000719901. An
    id-like segment (letters + 4+ digits) is the requisition id — upper-cased
    to match the ids Workday reported for the same roles."""
    path = urlparse(url).path.strip("/")
    fixed = {x for x in prefix.strip("/").split("/") if x}
    segs = [x for x in path.split("/") if x and x not in fixed]
    ids = [x for x in segs if _ID_SEGMENT.match(x)]
    words = [x for x in segs if not _ID_SEGMENT.match(x)]
    rid = ids[-1].upper() if ids else (segs[-1] if segs else path)
    lead = re.match(r"(\d{4,})-(.+)", segs[-1]) if segs and not ids else None
    if lead:        # jobs.gartner.com: /jobs/job/108775-software-engineer-applied-ai-python
        rid, words = lead.group(1), words[:-1] + [lead.group(2)]
    slug = max(words, key=len) if words else rid
    title = re.sub(r"\s+", " ", slug.replace("-", " ").replace("_", " ")).strip().title()
    return rid, title


def fetch_sitemap_jobs(token):
    """Careers sites that publish one page per role only through their
    sitemap — Framer (framer.com/careers/<slug>), Criteo, Loblaw (sitemap
    index). token = "sitemap_url /path/" (space-separated: "|" already means
    several boards in fetch_for_row). The sitemap's lastmod screens out stale
    roles before any page call (a role is never posted after its lastmod).
    Pages are fetched only for titles worth judging, newest first: the
    schema.org JobPosting (title, places, datePosted, description) when the
    page has one, else <h1> + the "Location <x>" line + page text."""
    sitemap, _, prefix = token.partition(" ")
    prefix = prefix or "/"
    entries = [(u, m) for u, m in _sitemap_urls(sitemap)
               if prefix in urlparse(u).path + "/"
               and not urlparse(u).path.rstrip("/").endswith(prefix.rstrip("/"))]
    out, seen = [], set()
    for url, lastmod in entries:
        rid, title = _sitemap_id_title(url, prefix)
        if rid in seen:
            continue
        seen.add(rid)
        out.append({"id": rid, "title": title, "location": "", "url": url,
                    "description": "", "posted": lastmod})
    todo = [j for j in out if _worth_details(j["title"], j["posted"])]
    todo.sort(key=lambda j: _parse_date(j["posted"]) or datetime.min.replace(tzinfo=timezone.utc),
              reverse=True)
    for job in todo[:SITEMAP_DETAILS_MAX]:
        try:
            page = _bget(job["url"], headers=_HTML).text
        except Exception:
            continue
        d = _jsonld_from_html(page)
        if d.get("title"):
            job["title"] = _strip_html(d["title"])
            job["location"] = _jsonld_location(d) or job["location"]
            job["description"] = _strip_html(d.get("description", ""))[:20000]
            job["posted"] = d.get("datePosted") or job["posted"]
            continue
        h1 = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
        text = _strip_html(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S))
        job["title"] = _strip_html(h1.group(1)) if h1 else job["title"]
        loc = re.search(r"\bLocation\s+([A-Z][\w ,/()-]{1,60}?)\s+(?:Team|Department|Apply|Type)\b", text)
        job["location"] = loc.group(1).strip() if loc else ""
        i = text.find(job["title"], len(text) // 10)
        job["description"] = text[i:i + 12000] if i >= 0 else text[:12000]
    return out


ICIMS_MAX_PAGES = 30          # 50 a page on classic iCIMS boards


def fetch_icims(host):
    """Classic iCIMS boards (careers-<co>.icims.com — Kinaxis). The iframe
    view of /jobs/search is server-rendered: job cards with title, location
    and a /jobs/<id>/<slug>/job link, paged by pr=N ("Page 1 of 2"). Job
    pages embed a schema.org JobPosting (datePosted, description), fetched
    for candidates only."""
    out, seen = [], set()
    for pr in range(ICIMS_MAX_PAGES):
        page = _bget(f"https://{host}/jobs/search", headers=_HTML,
                     params={"ss": 1, "in_iframe": 1, "pr": pr}).text
        cards = re.findall(r'<li class="iCIMS_JobCardItem">(.*?)</li>', page, re.S)
        for card in cards:
            a = re.search(r'href="(https://[^"]+/jobs/(\d+)/[^"]*/job)[^"]*"', card)
            h3 = re.search(r"<h3[^>]*>(.*?)</h3>", card, re.S)
            if not a or not h3 or a.group(2) in seen:
                continue
            seen.add(a.group(2))
            loc = re.search(r'field-label">Location</span>\s*<span[^>]*>(.*?)</span>', card, re.S)
            out.append({"id": a.group(2), "title": _strip_html(h3.group(1)),
                        "location": _strip_html(loc.group(1)) if loc else "",
                        "url": a.group(1), "description": "", "posted": None})
        m = re.search(r"Page (\d+) of (\d+)", page)
        if not cards or not m or int(m.group(1)) >= int(m.group(2)):
            break
    for job in out:
        if not _worth_details(job["title"]):
            continue
        try:
            d = _jsonld_job(job["url"] + "?in_iframe=1")
        except Exception:
            continue
        job["posted"] = d.get("datePosted")
        job["description"] = _strip_html(d.get("description", ""))
        job["location"] = _jsonld_location(d) or job["location"]
    for job in out:
        # some iCIMS skins (MSCI) put no place on the card; a blank location
        # counts as unqualified remote, so say so instead
        job["location"] = job["location"] or "Location unknown"
    return out


ULTIPRO_PAGE = 50
ULTIPRO_MAX_POSTINGS = 1000


def fetch_ultipro(token):
    """UKG Pro (UltiPro) recruiting boards — Co-operators. token =
    "TENANT/board-guid" from recruiting.ultipro.com/TENANT/JobBoard/<guid>.
    The board's own LoadSearchResults POST returns title, posted date,
    locations and a brief description, newest first."""
    tenant, guid = token.split("/")
    base = f"https://recruiting.ultipro.com/{tenant}/JobBoard/{guid}"
    out, skip = [], 0
    while skip < ULTIPRO_MAX_POSTINGS:
        data = _request("POST", f"{base}/JobBoardView/LoadSearchResults", json={
            "opportunitySearch": {
                "Top": ULTIPRO_PAGE, "Skip": skip, "QueryString": "",
                "OrderBy": [{"Value": "postedDateDesc", "PropertyName": "PostedDate",
                             "Ascending": False}],
                "Filters": [{"t": "TermsSearchFilterDto", "fieldName": f, "extra": None,
                             "values": []} for f in (4, 5, 6)]},
            "matchCriteria": {"PreferredJobs": [], "Educations": [],
                              "LicenseAndCertifications": [], "Skills": [],
                              "hasNoLicenses": False, "SkippedSkills": []},
        }, headers={**BROWSER_UA, "Content-Type": "application/json; charset=utf-8"}).json()
        opps = data.get("opportunities") or []
        for o in opps:
            places = []
            for loc in o.get("Locations") or []:
                a = loc.get("Address") or {}
                places.append(", ".join(x for x in (
                    a.get("City"), (a.get("State") or {}).get("Code"),
                    (a.get("Country") or {}).get("Name")) if x))
            out.append({
                "id": o.get("RequisitionNumber") or o.get("Id"), "title": o.get("Title") or "",
                "location": _join_locations(places[0] if places else "", places),
                "url": f"{base}/OpportunityDetail?opportunityId={o.get('Id')}",
                "description": _strip_html(o.get("BriefDescription") or ""),
                "posted": o.get("PostedDate"),
            })
        skip += ULTIPRO_PAGE
        if len(opps) < ULTIPRO_PAGE or skip >= (data.get("totalCount") or 0):
            break
        if not _backfilling() and _older_than_cutoff(opps[-1].get("PostedDate")):
            break
    return out


# --- India product companies whose careers sites read a JSON feed --------- #
# (found 2026-12-16 by logging each site's XHRs in a browser; all public, no
# login, no bot check). Several sit on Darwinbox behind their own proxy.

def _ddmmyyyy(ts):
    """'08-10-2025 16:17:50' -> ISO (MakeMyTrip's Darwinbox timestamps)."""
    m = re.match(r"(\d{2})-(\d{2})-(\d{4})(?:\s+(\d{2}):(\d{2}))?", ts or "")
    if not m:
        return None
    d, mo, y, hh, mm = m.groups()
    return f"{y}-{mo}-{d}T{hh or '00'}:{mm or '00'}:00+05:30"


def _exp_line(lo, hi):
    """'Experience: 4-7 years' for feeds that carry the range as fields, so
    years_required() sees it in the description."""
    if lo in (None, "") and hi in (None, ""):
        return ""
    return f"Experience: {lo}-{hi} years. " if hi not in (None, "") else f"Experience: {lo}+ years. "


def fetch_makemytrip(_token=None):
    """careers.makemytrip.com: /api/jobs lists every role (Darwinbox data);
    /api/jobDetails?jobId= has the description, fetched for candidates."""
    base = "https://careers.makemytrip.com"
    # the site hangs (no answer in 90 s) for the bot's own UA and answers in
    # 3 s for a browser's, like the other sites _bget exists for
    data = _bget(f"{base}/api/jobs").json()
    out = []
    for j in data.get("allJobs") or []:
        if str(j.get("post_on_careers_page", 1)) != "1":
            continue
        title = j.get("job_title") or ""
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
        places = [re.sub(r"\s*\([^)]*\)\s*$", "", x) for x in j.get("location") or []]
        out.append({
            "id": j.get("job_id"), "title": title,
            "location": _join_locations(places[0] if places else j.get("location_country") or "", places),
            "url": f"{base}/opportunity/{j.get('job_id')}/{slug}",
            "description": _exp_line(j.get("experience_from"), j.get("experience_to")),
            "posted": _ddmmyyyy(j.get("job_created_timestamp")),
        })
    for job in out:
        if _worth_details(job["title"], job["posted"]):
            try:
                d = _bget(f"{base}/api/jobDetails", params={"jobId": job["id"]}).json().get("data") or {}
                job["description"] += _strip_html(d.get("job_decription") or d.get("job_description") or "")
            except Exception:
                pass
    return out


def fetch_urbancompany(_token=None):
    """careers.urbancompany.com reads its list from Urban Company's platform
    gateway (POST getAllJobs); descriptions come with the list."""
    data = _request("POST", "https://www.urbanclap.com/api/v2/platform-gateway/getAllJobs",
                    json={}, headers={**BROWSER_UA, "Content-Type": "application/json"}).json()
    return [{
        "id": j.get("job_id"), "title": j.get("job_title") or "",
        "location": _join_locations(j.get("location_city") or "",
                                    [j.get("location")] if isinstance(j.get("location"), str) else
                                    j.get("location") or []),
        "url": f"https://careers.urbancompany.com/jobDetail?id={j.get('job_id')}",
        "description": _strip_html(j.get("job_description") or ""),
        "posted": None,
    } for j in data.get("jobs") or []]


def fetch_sharechat(_token=None):
    """sharechat.com/careers: /api/careersList groups requisitions by team;
    each opens on ShareChat's mynexthire board (base64 page state with the
    requisition id). The list has no description, only the experience range."""
    data = _bget("https://sharechat.com/api/careersList", params={"limit": 500}).json()
    out = []
    for team in ((data.get("data") or {}).get("careersList") or []):
        for j in team.get("data") or []:
            rid = j.get("requisitionId")
            state = json.dumps({"pageType": "jd", "cvSource": "careers", "reqId": rid,
                                "requester": {"id": "", "code": "", "name": ""}, "page": "careers",
                                "bufilter": -1, "customFields": {}}, separators=(",", ":"))
            places = j.get("officeLocationNames") or []
            out.append({
                "id": str(rid), "title": j.get("requisitionTitle") or j.get("designation") or "",
                "location": _join_locations(places[0] if places else "India", places),
                "url": "https://sharechat.mynexthire.com/employer/jobs?src=careers&p="
                       + base64.b64encode(state.encode()).decode(),
                "description": _exp_line(j.get("yrsOfExpMin"), j.get("yrsOfExpMax"))
                               + _strip_html(j.get("jobDescription") or ""),
                "posted": j.get("approvedDate") or j.get("createdDate"),
                "_type": j.get("employmentType"),
            })
    # contract roles are out (ROLE_EXCLUDE "contract"); say so in the title
    for job in out:
        if (job.pop("_type", "") or "").lower() == "contract":
            job["title"] += " (Contract)"
    return out


def fetch_snap(_token=None):
    """careers.snap.com (2027-01-02, off Workday's bot check): /api/jobs is the
    site's own Elasticsearch feed of every external posting with the Workday
    requisition id (R0047179) — same ids, so seen_jobs.json dedupes — but no
    description or date. Candidates get the server-rendered job page
    /job?id=<id>, whose embedded state holds jobDescription and startDate."""
    data = _get("https://careers.snap.com/api/jobs").json()
    out = []
    for hit in data.get("body") or []:
        src = hit.get("_source") or {}
        if str(src.get("External_Posting", "1")) != "1":
            continue
        rid = src.get("id") or hit.get("_id")
        places = [o.get("location") or o.get("name") for o in src.get("offices") or [] if isinstance(o, dict)]
        out.append({"id": str(rid), "title": src.get("title") or "",
                    "location": _join_locations(*(places or [src.get("primary_location") or ""])),
                    "url": f"https://careers.snap.com/job?id={rid}", "description": "", "posted": None})
    for job in out:
        if not (_worth_details(job["title"]) and _location_may_match(job["location"])):
            continue
        try:
            page = _request("GET", job["url"], headers={**UA, **_HTML}).text
        except Exception:
            continue
        m = re.search(r'"jobDescription":"((?:\\.|[^"\\])*)"', page)
        if m:
            try:
                job["description"] = _strip_html(json.loads(f'"{m.group(1)}"'))[:20000]
            except ValueError:
                pass
        d = re.search(r'"startDate":"(\d{4}-\d\d-\d\d)"', page)
        job["posted"] = d.group(1) if d else None
    return out


SPIRE2GROW_MAX = 1000


def fetch_spire2grow(token):
    """Spire2Grow career portals (Myntra: jobs.myntra.com, a Flutter app).
    token = "WORKSPACE-ID portal.host". The portal's own search call:
    GET io.spire2grow.com/ies/v1/p/requisition/_search with a workspaceId
    header, newest first; job pages are https://<host>/jobs/<displayId>."""
    ws, host = token.split()
    out, page = [], 1
    while len(out) < SPIRE2GROW_MAX:
        d = _bget("https://io.spire2grow.com/ies/v1/p/requisition/_search",
                  params={"page": page, "size": 100, "selectedSortOrder": "desc",
                          "selectedSortField": "postedOn"},
                  headers={"workspaceId": ws}).json()
        items = d.get("entities") or []
        for j in items:
            exp = j.get("requiredExperienceInMonths") or {}
            lo, hi = exp.get("from"), exp.get("to")
            places = [x.get("fqLocationName") or x.get("city") or "" for x in j.get("jobLocation") or []]
            out.append({
                "id": j.get("displayId") or j.get("id"), "title": j.get("jobTitle") or "",
                "location": _join_locations(places[0] if places else "", places),
                "url": f"https://{host}/jobs/{j.get('displayId') or j.get('id')}",
                "description": _exp_line(lo // 12 if isinstance(lo, int) else None,
                                         hi // 12 if isinstance(hi, int) else None)
                               + _strip_html(j.get("jobDescription") or ""),
                "posted": (j.get("jobPosting") or {}).get("startDate") or j.get("createdOn"),
            })
        page += 1
        if not items or len(out) >= (d.get("total") or 0):
            break
    return out


def fetch_juspay(_token=None):
    """Juspay's openings: joinus.juspay.in/api/careerJobOpening (the feed
    behind juspay.io/careers). opening_status false = closed; job_type
    "Intern" = internship. No posting date."""
    data = _get("https://joinus.juspay.in/api/careerJobOpening", params={"limit": 1000}).json()
    out = []
    for j in data.get("allJobs") or []:
        if not j.get("opening_status"):
            continue
        title = j.get("job_title") or ""
        if (j.get("job_type") or "").lower() == "intern":
            title += " (Intern)"
        loc = j.get("job_location") or ""
        out.append({
            "id": j.get("job_id"), "title": title,
            "location": loc if j.get("is_global") or "india" in loc.lower() else f"{loc}, India",
            "url": f"https://joinus.juspay.in/?jobId={j.get('job_id')}",
            "description": _exp_line(j.get("experience_year"), None)
                           + _strip_html(j.get("job_description_career") or ""),
            "posted": None,
        })
    return out


SUCCESSFACTORS_MAX_POSTINGS = 1500
CANADA_PROVINCES = {"ON", "QC", "BC", "AB", "MB", "SK", "NS", "NB", "NL", "PE", "YT", "NT", "NU"}


def fetch_successfactors(host):
    """SAP SuccessFactors career sites (Scotiabank, TELUS, Rogers, Canada
    Life...): /search/ is server-rendered, 25 rows a page, newest first with
    sortColumn=referencedate. Rows carry title, link, location, date; the job
    page's <span class="jobdescription"> has the text (fetched for candidates).
    Newer-skin sites ("Showing 1 to 20 of 602 Jobs") use the same /job/ links."""
    out, seen_ids, start = [], set(), 0
    backfill = _backfilling()
    total = None
    while start < SUCCESSFACTORS_MAX_POSTINGS:
        try:
            page = _bget(f"https://{host}/search/", headers=_HTML, params={
                "q": "", "sortColumn": "referencedate", "sortDirection": "desc", "startrow": start}).text
        except requests.RequestException:
            if not out:
                raise
            print(f"  {host}: page at {start} failed; keeping {len(out)} newest", flush=True)
            break
        if total is None:
            m = (re.search(r"Results <b>[^<]*</b>\s*of\s*<b>([\d,]+)</b>", page)
                 or re.search(r"Showing \d+ to \d+ of ([\d,]+)", page))
            total = int(m.group(1).replace(",", "")) if m else 0
        rows = (re.findall(r'<tr class="data-row[^"]*"(.*?)</tr>', page, re.S)
                or re.findall(r'<li[^>]*class="[^"]*job-tile[^"]*"(.*?)</li>', page, re.S))
        new = 0
        for row in rows:
            link = re.search(r'href="(/job/[^"]+?/(\d+)/)"[^>]*>(.*?)</a>', row, re.S)
            if not link or link.group(2) in seen_ids:
                continue
            seen_ids.add(link.group(2)); new += 1
            loc = re.search(r'class="jobLocation"[^>]*>(.*?)</span>', row, re.S)
            date = (re.search(r'class="jobDate"[^>]*>(.*?)</span>', row, re.S)
                    or re.search(r'class="section-field date[^"]*"[^>]*>(.*?)</div>', row, re.S))
            place = _strip_html(loc.group(1)) if loc else ""
            if not place:
                # newer-skin tiles (Canada Post) show no location; the slug ends
                # in the province: /job/Boisbriand-...-Relief-QC/608412917/
                prov = re.search(r"-([A-Z]{2})/\d+/$", link.group(1))
                if prov and prov.group(1) in CANADA_PROVINCES:
                    place = f"{prov.group(1)}, CA"
            out.append({
                "id": link.group(2), "title": _strip_html(link.group(3)),
                "location": place,
                "url": f"https://{host}{html.unescape(link.group(1))}",
                "description": "", "posted": _strip_html(date.group(1)) if date else None,
            })
        start += len(rows) or 25
        if not new or start >= total:
            break
        if not backfill and out and _older_than_cutoff(out[-1]["posted"]):
            break                                   # newest first: the rest is stale
        time.sleep(0.4)
    for job in out:
        if _worth_details(job["title"], job["posted"]) and _location_may_match(job["location"]):
            try:
                p = _bget(job["url"], headers=_HTML).text
                m = re.search(r'<span class="jobdescription">(.*?)</span>\s*</div>', p, re.S)
                job["description"] = _strip_html(m.group(1)) if m else ""
            except Exception:
                pass
    return out


# --- LinkedIn job search (owner, 2026-12-16) -------------------------------- #
# The public, logged-out guest search (the same endpoint LinkedIn's own row
# uses), every employer, newest first, one query per target country. Treated
# like a government portal: `employer` from the card, staffing / IT-services
# firms and companies whose own board we read are dropped (portal_skip).
# India is held to the 50 LPA rule: only employers the CSV rates top/high
# (or "lead" with a Lead/Staff/VP title) — an unknown Indian employer can't
# be checked against it. A refusal (429/999/authwall) stops the search and is
# named in the email; nothing tries to get past it, and nothing logs in.
LINKEDIN_SEARCH_KEYWORDS = 'frontend OR "front end" OR react OR "full stack" OR fullstack OR typescript'
LINKEDIN_SEARCH_LOCATIONS = [
    "India", "Canada", "United Kingdom", "Ireland", "Germany", "Netherlands", "Sweden",
    "Finland", "Denmark", "Norway", "France", "Spain", "Portugal", "Switzerland", "Belgium",
    "Austria", "Luxembourg", "Italy", "Singapore", "Australia", "Hong Kong SAR",
    "United Arab Emirates"]
LINKEDIN_SEARCH_PAGES = 5        # per country, 10 cards a page, newest first
LINKEDIN_SEARCH_DETAILS = 60     # description fetches per run (sponsorship, stack, years)
LINKEDIN_SEARCH_DAYS = 2         # a run every 6 h; catch-up widens it, backfill caps at 14
LINKEDIN_SEARCH_MINUTES = 8      # wall-clock budget; the rest of the run never waits on it
# LinkedIn throttles datacenter IPs at random (2026-12-16 from GitHub's
# runners: the same request 200 one time, 429 the next). A refusal skips that
# country after a short pause; this many refusals end the run's search.
LINKEDIN_SEARCH_MAX_REFUSALS = 6
LINKEDIN_REFUSAL_PAUSE = (15, 30)
RUN_NOTES = []                   # fetchers' own notes for the email footer


def _employer_tiers():
    """Normalised CSV company name -> pay tier, for judging LinkedIn's India
    results by the employer's rating."""
    return {_norm_company(r["company"]): (r.get("pay_tier") or "").strip().lower()
            for r in load_companies() if len(_norm_company(r["company"])) >= 3}


def _employer_tier(emp, tiers):
    e = _norm_company(emp)
    if not e:
        return ""
    if e in tiers:
        return tiers[e]
    for name, tier in tiers.items():          # "Goldman Sachs India" / "Visa Inc."
        if len(name) >= 4 and (e.startswith(name) or name.startswith(e) and len(e) >= 4):
            return tier
    return ""


def _linkedin_keep(job, tiers):
    title = job["title"]
    if not _role_title(title) or _role_excluded(title):
        return False
    if portal_skip(job):
        return False
    regions = eligible_regions(job["location"], title)
    if regions == {"india"}:
        tier = _employer_tier(job["employer"], tiers)
        if tier in INDIA_PAY_TIERS:
            return True
        return tier == "lead" and _has_token(title.lower(), LEAD_LEVEL_TERMS)
    return bool(regions)


def fetch_linkedin_search(_token=None):
    w = _window()
    days = LINKEDIN_SEARCH_DAYS if w is None else min(max(w, LINKEDIN_SEARCH_DAYS), 14)
    tiers = _employer_tiers()
    out, seen, refused, skipped = [], set(), 0, []
    deadline = time.time() + LINKEDIN_SEARCH_MINUTES * 60
    # Companies whose Workday board is blocked get their own search first
    # (referral companies before the rest): the country searches see only the
    # newest 50 cards per country, which a big employer's roles rarely reach.
    for name in _blocked_query_names()[:LINKEDIN_BLOCKED_QUERIES]:
        if time.time() >= deadline or refused >= LINKEDIN_SEARCH_MAX_REFUSALS:
            break
        try:
            cards = _linkedin_cards({"keywords": f'"{name}" ({LINKEDIN_SEARCH_KEYWORDS})',
                                     "f_TPR": f"r{days * 86400}", "f_E": "3,4",
                                     "sortBy": "DD"}, retries=1)
        except Exception as e:
            refused += 1
            print(f"  LinkedIn search: {name} refused ({str(e)[:50]})", flush=True)
            time.sleep(random.uniform(*LINKEDIN_REFUSAL_PAUSE))
            continue
        n0 = len(out)
        for c in cards:
            if c["id"] in seen or not _blocked_employer(c.get("company")):
                continue
            seen.add(c["id"])
            job = {**c, "employer": c.pop("company", ""), "via": LINKEDIN_BLOCKED_VIA}
            if _linkedin_keep(job, tiers):
                out.append(job)
        print(f"  LinkedIn search: {name} (own board unreachable): {len(cards)} cards, "
              f"{len(out) - n0} kept", flush=True)
        time.sleep(random.uniform(2.0, 4.0))
    # Locations in a fresh order each run, so a refusal or the time budget
    # cuts a different country short each time instead of always the last.
    for loc in random.sample(LINKEDIN_SEARCH_LOCATIONS, len(LINKEDIN_SEARCH_LOCATIONS)):
        for page in range(LINKEDIN_SEARCH_PAGES):
            if time.time() >= deadline:
                print(f"  LinkedIn search: {LINKEDIN_SEARCH_MINUTES}-minute budget used, "
                      f"{len(out)} kept", flush=True)
                return _linkedin_search_describe(out, deadline + 120)
            try:
                # one attempt per request — no exponential backoff (5/15/45/135 s
                # waits kept a test run going 25 min); a refusal skips this
                # country after a short pause, and enough of them end the search
                cards = _linkedin_cards({"keywords": LINKEDIN_SEARCH_KEYWORDS, "location": loc,
                                         "f_TPR": f"r{days * 86400}", "f_E": "3,4",
                                         "sortBy": "DD", "start": page * 10}, retries=1)
            except Exception as e:
                refused += 1
                skipped.append(loc)
                print(f"  LinkedIn search: {loc} refused ({str(e)[:50]})", flush=True)
                if refused >= LINKEDIN_SEARCH_MAX_REFUSALS:
                    if not out:      # only a run that got nothing is worth an email note
                        raise RuntimeError(f"LinkedIn refused {refused} searches "
                                           f"(HTTP 429 to GitHub's servers)") from None
                    print(f"  LinkedIn search: {refused} refusals, stopping with {len(out)} kept",
                          flush=True)
                    return _linkedin_search_describe(out, deadline + 120)
                time.sleep(random.uniform(*LINKEDIN_REFUSAL_PAUSE))
                break
            for c in cards:
                if c["id"] in seen:
                    continue
                seen.add(c["id"])
                emp = c.pop("company", "")
                job = {**c, "employer": emp, "via": LINKEDIN_BLOCKED_VIA
                       if _blocked_employer(emp) else "Found on LinkedIn"}
                if _linkedin_keep(job, tiers):
                    out.append(job)
            print(f"  LinkedIn search: {loc} page {page + 1}: {len(cards)} cards, "
                  f"{len(out)} kept so far", flush=True)
            if len(cards) < 10:
                break
            time.sleep(random.uniform(2.0, 4.0))
    if skipped:                 # countries come in a fresh order next run
        print(f"  LinkedIn search: refused for {', '.join(skipped)}", flush=True)
    return _linkedin_search_describe(out, deadline + 120)


def _blocked_query_names():
    """Display names of blocked Workday companies, referral ones first."""
    names = [r["company"] for r in load_companies()
             if (_is_workday(r) or _is_icims(r)) and _norm_company(r["company"]) in WORKDAY_BLOCKED]
    def rank(name):
        k = name.strip().lower()
        return (not (k in STRONG_REFERRALS or k in REFERRAL_GROUP),
                k not in REFERRAL_NETWORK, random.random())
    return sorted(names, key=rank)


def _linkedin_search_describe(jobs, deadline):
    """The card has no description; the smart gate, experience and — outside
    India — the no-sponsorship check need it. Newest candidates first."""
    jobs.sort(key=lambda j: j.get("posted") or "", reverse=True)
    refused = 0
    for job in jobs[:LINKEDIN_SEARCH_DETAILS]:
        if time.time() >= deadline or refused >= 3:
            break
        try:
            page = _bget(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job['id']}",
                         headers=_HTML, retries=1).text
            m = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', page, re.S)
            job["description"] = _strip_html(m.group(1)) if m else ""
        except Exception:
            refused += 1                # keep the card; pause before the next one
            time.sleep(random.uniform(8, 15))
            continue
        time.sleep(random.uniform(1.5, 3.0))
    return jobs


# --- Aggregators (owner brief, 2027-01-01: secondary coverage beyond the
# curated boards). Public, keyless JSON APIs only (Adzuna needs a free key and
# is skipped without one). Rows use tier `9-aggregator`; like the portals, each
# job names its `employer`, and portal_skip() drops companies read directly,
# staffing agencies and IT-services firms.
HIMALAYAS_COUNTRIES = ["IN", "CA", "NL", "DE", "GB", "IE", "AE"]    # P1 first
HIMALAYAS_PAGES = 5            # 20 a page, per country and keyword
AGGREGATOR_DAYS = 30


def fetch_himalayas(keyword):
    """Himalayas' public job search: remote roles whose location restrictions
    include a target country (a remote role open to India residents files
    under India, so it is Priority 1). Full descriptions and, when posted,
    salary in the API."""
    out, cutoff = [], time.time() - AGGREGATOR_DAYS * 86400
    for cc in HIMALAYAS_COUNTRIES:
        for page in range(1, HIMALAYAS_PAGES + 1):
            d = _get("https://himalayas.app/jobs/api/search",
                     params={"q": keyword, "country": cc, "page": page}).json()
            jobs = d.get("jobs") or []
            for j in jobs:
                restr = j.get("locationRestrictions") or []
                eligible = [c for c in restr if c in ELIGIBLE_COUNTRIES]
                if restr and not eligible:
                    continue
                # A list naming 10+ countries is a worldwide remote role with a
                # few exclusions: it's Priority 3 ("Remote (worldwide)"), not a
                # role for that country. Short lists keep their countries.
                if not restr or len(restr) >= 10:
                    where = "worldwide"
                else:
                    where = ", ".join(eligible)
                out.append({
                    "id": j.get("guid") or j.get("applicationLink"), "title": j.get("title", ""),
                    "location": f"Remote ({where})", "url": j.get("guid") or j.get("applicationLink", ""),
                    "description": _strip_html(j.get("description") or j.get("excerpt") or ""),
                    "posted": j.get("pubDate"), "employer": j.get("companyName") or "",
                    "salary": {"min": j.get("minSalary"), "max": j.get("maxSalary"),
                               "currency": j.get("currency"), "period": j.get("salaryPeriod")},
                    "via": f"Himalayas: remote role open to residents of {where}",
                })
            if len(jobs) < 20 or any((_num(j.get("pubDate")) or 0) < cutoff for j in jobs):
                break
    return out


ARBEITNOW_PAGES = 10


def fetch_arbeitnow(_token=None):
    """Arbeitnow's public job-board API: English-friendly tech roles across
    Germany, the Netherlands, the UK and the rest of the EU, with full text
    and visa-sponsorship tags."""
    out, cutoff = [], time.time() - AGGREGATOR_DAYS * 86400
    for page in range(1, ARBEITNOW_PAGES + 1):
        d = _get("https://www.arbeitnow.com/api/job-board-api", params={"page": page}).json()
        rows = d.get("data") or []
        for j in rows:
            tags = " ".join(j.get("tags") or [])
            desc = _strip_html(j.get("description") or "")
            if "visa sponsorship" in tags.lower():
                desc += " Visa sponsorship available."
            out.append({
                "id": j.get("slug"), "title": j.get("title", ""),
                "location": (j.get("location") or "") + (" (Remote)" if j.get("remote") else ""),
                "url": j.get("url", ""), "description": desc, "posted": j.get("created_at"),
                "employer": j.get("company_name") or "",
                "via": "Arbeitnow: English-friendly EU tech job board",
            })
        if not rows or min((_num(j.get("created_at")) or 0) for j in rows) < cutoff:
            break
    return out


ADZUNA_COUNTRIES = ["in", "ca", "nl", "de", "gb"]


def fetch_adzuna(keyword):
    """Adzuna's job search API (free key: ADZUNA_APP_ID / ADZUNA_APP_KEY).
    Without a key it returns nothing and says so once in the run notes.
    Descriptions are ~500-char snippets, so only frontend-family titles can
    pass the stack check (SHORT_DESC)."""
    app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    if not (app_id and app_key):
        note = "Adzuna is off: set ADZUNA_APP_ID and ADZUNA_APP_KEY (free at developer.adzuna.com) to add it."
        if note not in RUN_NOTES:
            RUN_NOTES.append(note)
        return []
    out = []
    for cc in ADZUNA_COUNTRIES:
        for page in (1, 2):
            d = _get(f"https://api.adzuna.com/v1/api/jobs/{cc}/search/{page}", params={
                "app_id": app_id, "app_key": app_key, "what": keyword, "results_per_page": 50,
                "max_days_old": AGGREGATOR_DAYS, "sort_by": "date", "content-type": "application/json"}).json()
            res = d.get("results") or []
            for j in res:
                sal = {"min": j.get("salary_min"), "max": j.get("salary_max"),
                       "currency": {"in": "INR", "ca": "CAD", "gb": "GBP"}.get(cc, "EUR"), "period": "annual"}
                out.append({
                    "id": str(j.get("id")), "title": j.get("title", ""),
                    "location": (j.get("location") or {}).get("display_name", ""),
                    "url": j.get("redirect_url", ""), "description": _strip_html(j.get("description") or ""),
                    "posted": j.get("created"), "employer": (j.get("company") or {}).get("display_name", ""),
                    "salary": sal if j.get("salary_is_predicted") in ("0", 0) else {},
                    "via": "Adzuna job search",
                })
            if len(res) < 50:
                break
    return out


# Greenhouse search (owner, 2027-01-02: "search greenhouse for my countries
# with main keywords"). Greenhouse has no public cross-board search —
# MyGreenhouse's needs a login — so GREENHOUSE_BOARDS_FILE lists every board
# token the Common Crawl index has seen (refresh: --gh-boards). Each board's
# list is read (no descriptions); roles with a searched title in a target
# place, posted within GH_SEARCH_MAX_AGE days, get one detail call —
# frontend titles and newest first, capped at GH_SEARCH_DETAILS_MAX. Boards the CSV
# reads directly are skipped. A portal: `employer` is the board's name.
GREENHOUSE_BOARDS_FILE = Path(__file__).with_name("greenhouse_boards.txt")
GH_SEARCH_WORKERS = 6
GH_SEARCH_DETAILS_MAX = 500
GH_SEARCH_MINUTES = 25
GH_SEARCH_MAX_AGE = 30              # days, even on the row's first check
CC_COLLECTIONS = 3                  # latest Common Crawl crawls to read


def _gh_direct_tokens():
    return {t.strip().lower() for r in load_companies() if r.get("ats") == "greenhouse"
            for t in (r.get("token") or "").split("|") if t.strip()}


def fetch_greenhouse_search(_token=None):
    if not GREENHOUSE_BOARDS_FILE.exists():
        raise RuntimeError("greenhouse_boards.txt missing — run --gh-boards")
    skip = _gh_direct_tokens()
    boards = [b for b in GREENHOUSE_BOARDS_FILE.read_text().split() if b and b.lower() not in skip]
    random.shuffle(boards)
    api, deadline = GREENHOUSE_APIS[0], time.time() + GH_SEARCH_MINUTES * 60
    # _DETAIL is per thread: hand this row's window to the workers, capped
    # so a first check doesn't backfill years of postings across every board
    window = min(_window() or MAX_AGE_DAYS, GH_SEARCH_MAX_AGE)

    def board(tok):
        if time.time() > deadline:
            return []
        try:
            jobs = _request("GET", f"{api}/v1/boards/{tok}/jobs", headers=UA, retries=2).json().get("jobs", [])
        except Exception:
            return []                     # closed / moved boards are normal in a crawl list
        out = []
        for j in jobs:
            title, posted = j.get("title", ""), j.get("first_published") or j.get("updated_at")
            loc = _join_locations((j.get("location") or {}).get("name"),
                                  [o.get("name") for o in j.get("offices") or []])
            if (_role_title(title) and not _role_excluded(title)
                    and is_fresh({"posted": posted}, window) and eligible_regions(loc, title)):
                out.append({"id": f"{tok}:{j.get('id')}", "title": title, "location": loc,
                            "url": j.get("absolute_url", ""), "description": "", "posted": posted,
                            "employer": j.get("company_name") or tok, "_api": f"{api}/v1/boards/{tok}/jobs/{j.get('id')}"})
        return out

    with ThreadPoolExecutor(GH_SEARCH_WORKERS) as ex:
        cands = [c for res in ex.map(board, boards) for c in res]
    # descriptions for the likeliest matches first: frontend titles, then newest
    cands = [c for c in cands if not portal_skip(c)]
    cands.sort(key=lambda c: (not _has_token(c["title"], FRONTEND_TITLE_TERMS),
                              -(_parse_date(c["posted"]) or datetime.min.replace(tzinfo=timezone.utc)).timestamp()))

    def describe(c):
        if time.time() < deadline + 300:
            try:
                c["description"] = _strip_html(_request("GET", c["_api"], headers=UA, retries=2).json().get("content", ""))
            except Exception:
                pass
    with ThreadPoolExecutor(GH_SEARCH_WORKERS) as ex:
        list(ex.map(describe, cands[:GH_SEARCH_DETAILS_MAX]))
    for c in cands:
        c.pop("_api", None)
    print(f"  Greenhouse search: {len(boards)} boards, {len(cands)} candidates, "
          f"{min(len(cands), GH_SEARCH_DETAILS_MAX)} described"
          f"{' (hit the time budget)' if time.time() > deadline else ''}", flush=True)
    return cands


def refresh_greenhouse_boards():
    """Rebuild greenhouse_boards.txt from the Common Crawl URL index (public,
    no key): every job-boards/boards.greenhouse.io token of the latest crawls.
    The index server is slow (~30 s a page) and often busy: 3 pages at a time."""
    cols = requests.get("https://index.commoncrawl.org/collinfo.json", timeout=60).json()
    tok_re = re.compile(r'\{"url": "https?://[^/]+/(?:embed/job_board\?for=)?([A-Za-z0-9_.-]+)')
    jobs = []
    for cid in [c["id"] for c in cols[:CC_COLLECTIONS]]:
        idx = f"https://index.commoncrawl.org/{cid}-index"
        for pat in ("job-boards.greenhouse.io/*", "boards.greenhouse.io/*", "job-boards.eu.greenhouse.io/*"):
            try:
                n = requests.get(idx, params={"url": pat, "output": "json", "showNumPages": "true"},
                                 timeout=120).json()["pages"]
                jobs += [(idx, pat, page) for page in range(n)]
            except Exception as e:
                print(f"{cid} {pat}: {e}", flush=True)

    def page(job):
        idx, pat, n = job
        for attempt in range(4):
            try:
                r = requests.get(idx, params={"url": pat, "output": "json", "fl": "url", "page": n}, timeout=180)
                if r.ok:
                    return set(m.group(1).lower() for m in map(tok_re.match, r.text.splitlines()) if m)
            except requests.RequestException:
                pass
            time.sleep(15 * (attempt + 1))
        print(f"  gave up on {idx.rsplit('/', 1)[-1]} {pat} page {n}", flush=True)
        return set()

    toks, done = set(), 0
    with ThreadPoolExecutor(3) as ex:
        for got in ex.map(page, jobs):
            toks |= got
            done += 1
            if done % 5 == 0 or done == len(jobs):
                print(f"  {done}/{len(jobs)} index pages, {len(toks)} tokens", flush=True)
    toks -= {"embed", "v1", "jobs", "robots.txt", "favicon.ico", "sitemap.xml", "api", "assets", "static"}
    if len(toks) < 500:
        raise RuntimeError(f"only {len(toks)} tokens — index incomplete, file left as is")
    GREENHOUSE_BOARDS_FILE.write_text("\n".join(sorted(toks)) + "\n")
    print(f"wrote {len(toks)} board tokens to {GREENHOUSE_BOARDS_FILE.name}")
    return 0


PORTAL_FETCHERS = {"ba_jobsuche": fetch_ba_jobsuche, "jobbank": fetch_jobbank,
                   "jobtech": fetch_jobtech, "tyomarkkinatori": fetch_tyomarkkinatori,
                   "linkedin_search": fetch_linkedin_search, "himalayas": fetch_himalayas,
                   "arbeitnow": fetch_arbeitnow, "adzuna": fetch_adzuna,
                   "greenhouse_search": fetch_greenhouse_search}


def _norm_company(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _read_directly(r):
    """A row whose own board we actually read. A `broken` row isn't (Walmart,
    Zepto, Clio...), so a portal or LinkedIn posting is the only way to see
    its roles — unless the row says another row covers it (VMware/Broadcom)."""
    if (r.get("ats") or "") in PORTAL_FETCHERS:
        return False
    if (r.get("confidence") or "") == "broken":
        return bool(re.search(r"covered by|folded into|hires through", r.get("notes") or "", re.I))
    return True


@lru_cache(maxsize=1)
def _board_companies():
    """Normalised names of companies whose own board we read."""
    return tuple(n for n in (_norm_company(r["company"]) for r in load_companies()
                             if _read_directly(r)) if len(n) >= 4)


# Portals carry many staffing agencies and IT-services firms, which the owner
# excluded (brief, 2026-10-24): recruiters re-posting a client's role, and
# outsourcing houses (Infosys, TCS, Akkodis...). Matched on the employer name.
PORTAL_EMPLOYER_EXCLUDE = re.compile(
    r"recruit|rekryt|bemanning|staffing|personal(?:service|vermittlung|dienst|beratung)|"
    r"headhunt|talent\s*(?:acquisition|solutions|partners)|consult|\bhr\b|"
    r"infosys|tata consultancy|\btcs\b|wipro|\bhcl|cognizant|accenture|capgemini|\bcapco\b|tech mahindra|"
    r"ltimindtree|mindtree|mphasis|hexaware|ust global|\bnttdata|ntt data|\batos\b|sopra|"
    r"akkodis|ferchau|brunel|hays\b|alten\b|randstad|adecco|manpower|kelly services|"
    r"\btng group\b|academic work|experis|nexer|knowit|tietoevry|\bcgi\b|eviden|reaktor|futurice|"
    # talent marketplaces and IT outsourcers seen on Canada's Job Bank (2026-11-26)
    r"^turing$|infotech|infoteck|\bpvt\b|private limited|nashtech|solutions corporati|it solutions|"
    r"outsourc|staff augment|\bsource code\b|forgeahead|aarorn|caprileo|\bdcs technologies\b|"
    # job aggregators, agencies and consultancies seen in LinkedIn's search (2026-12-16)
    r"jobgether|hiredbuddy|maxwell bond|franklin fitch|\btieto\b|\bpwc\b|deloitte|\bkpmg\b|"
    r"\bey\b|ernst & young|grid dynamics|\bepam\b|globallogic|endava|luxoft|thoughtworks|"
    r"robert half|michael page|page group|hays\b|harnham|harvey nash|lorien|computer futures|"
    r"sthree|real staffing|tenth revolution|jefferson frank|nigel frank|frank recruitment|"
    r"la fosse|oliver bernard|burns sheehan|explore group|morgan mckinley|venturi|searchability|"
    r"client server|\bsalt\b|gattaca|opus recruitment|understanding recruitment|hydrogen group|"
    r"\btalentify\b|crossover|toptal|andela|\bturing\b|braintrust|remotehunter|dice\b|"
    r"jobot|cyber ?coders|apex systems|insight global|teksystems|motion recruitment",
    re.I)


# Workday boards that Workday's Cloudflare bot check refused on the last run
# (source_health.json `workday_blocked`, set in main()). Owner, 2026-12-22:
# while a board is blocked, its roles come from LinkedIn's public search
# instead. Since 2027-01-02 the browser fingerprint (_send) usually passes
# the check, so this only applies to boards still refused despite it.
WORKDAY_BLOCKED = set()            # normalised company names
# Since 2027-01-02 it also holds iCIMS boards that were offline on the last
# run (`icims_down`; iCIMS has been down since 2026-12-17: Booking, AMD,
# GitHub, Docusign…) — a browser fingerprint can't help a site that is down.
LINKEDIN_BLOCKED_VIA = "Found on LinkedIn (its own careers board was unreachable)"
LINKEDIN_BLOCKED_QUERIES = 6       # targeted searches per run, referral companies first


def load_workday_blocked(companies, health):
    """Normalised names of Workday rows whose last read was a bot check."""
    WORKDAY_BLOCKED.clear()
    WORKDAY_BLOCKED.update(
        _norm_company(r["company"]) for r in companies
        if (_is_workday(r) and (health.get(r["company"]) or {}).get("workday_blocked"))
        or (_is_icims(r) and (health.get(r["company"]) or {}).get("icims_down")))
    return WORKDAY_BLOCKED


def _is_icims(row):
    return (row.get("ats") or "").strip().lower() in ICIMS_ATS and row.get("confidence") != "broken"


def mark_workday_blocked(results, health):
    """Record which Workday boards the bot check refused this run. A board the
    lane didn't reach keeps its previous state."""
    for row, _, err in results:
        if _is_icims(row):
            health.setdefault(row["company"], {})["icims_down"] = bool(
                err is not None and _icims_down(row, err))
            continue
        if not _is_workday(row) or isinstance(err, WorkdayDeferred):
            continue
        rec = health.setdefault(row["company"], {})
        rec["workday_blocked"] = bool(err is not None and _workday_challenged(err))


def _blocked_employer(emp):
    e = _norm_company(emp)
    return bool(e) and any(e.startswith(n) for n in WORKDAY_BLOCKED if len(n) >= 4)


def portal_duplicate(job):
    """A portal posting from a company we already read directly (Zalando on
    the BA portal) — its own board has the same role, so skip it here.
    Not while that board is blocked: then the portal is the only way in."""
    emp = _norm_company(job.get("employer"))
    if not emp or _blocked_employer(emp):
        return False
    return any(emp.startswith(n) for n in _board_companies())


def portal_skip(job):
    """Skip a portal posting: no employer named, a company read directly, or
    a staffing / IT-services firm."""
    emp = job.get("employer") or ""
    return not emp.strip() or portal_duplicate(job) or bool(PORTAL_EMPLOYER_EXCLUDE.search(emp))



ATS_FETCHERS = {
    "greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters, "workable": fetch_workable,
    "personio": fetch_personio,
    # self-hosted platforms; the CSV token is the board/host they need
    "gem": fetch_gem, "rippling": fetch_rippling, "jibe": fetch_jibe,
    "radancy": fetch_radancy, "deel": fetch_deel, "oracle": fetch_oracle_hcm,
    "kula": fetch_kula, "eightfold_pcsx": fetch_eightfold_pcsx,
    "pinpoint": fetch_pinpoint, "recruitee": fetch_recruitee,
    "bamboohr": fetch_bamboohr, "teamtailor": fetch_teamtailor,
    "linkedin": fetch_linkedin,
    "lever_grouped": fetch_lever_grouped, "zoho_recruit": fetch_zoho_recruit,
    "turbohire": fetch_turbohire, "avature_rss": fetch_avature_rss,
    "citadel": fetch_citadel, "deshaw": fetch_deshaw,
    "phenom": fetch_phenom, "revolut_people": fetch_revolut_people,
    **PORTAL_FETCHERS, "attrax": fetch_attrax, "sitemap_jobs": fetch_sitemap_jobs,
    "successfactors": fetch_successfactors, "icims": fetch_icims, "ultipro": fetch_ultipro,
    "spire2grow": fetch_spire2grow, "jobs_xml": fetch_jobs_xml,
}
CUSTOM_FETCHERS = {"amazon": fetch_amazon, "atlassian": fetch_atlassian,
                   "nutanix": fetch_nutanix, "netflix": fetch_netflix,
                   "google": fetch_google, "deepmind": fetch_deepmind,
                   "microsoft": fetch_microsoft, "apple": fetch_apple,
                   "tiktok": fetch_tiktok, "goldman": fetch_goldman,
                   "meta": fetch_meta, "shopify": fetch_shopify, "sap": fetch_sap,
                   "navi": fetch_navi, "zalando": fetch_zalando,
                   "optiver": fetch_optiver, "zerodha": fetch_zerodha,
                   "sea": fetch_sea, "bending_spoons": fetch_bending_spoons,
                   "deutschebank": fetch_deutschebank, "deriv": fetch_deriv,
                   "emirates": fetch_emirates, "deel_careers": fetch_deel_careers,
                   "bytedance": fetch_bytedance, "makemytrip": fetch_makemytrip,
                   "urbancompany": fetch_urbancompany, "sharechat": fetch_sharechat,
                   "juspay": fetch_juspay, "snap": fetch_snap}
DETECT_ORDER = ["greenhouse", "lever", "ashby", "smartrecruiters", "workable"]


def detect_and_fetch(company, token):
    for ats in DETECT_ORDER:
        try:
            jobs = ATS_FETCHERS[ats](token)
            if jobs:
                print(f"  detected {company}: {ats} ({len(jobs)} roles)")
                return jobs
        except Exception:
            continue
    print(f"  could not resolve {company} — custom/Workday board (see README)")
    return []


def fetch_for_row(row):
    company = row["company"]
    ats = (row.get("ats") or "detect").strip().lower()
    token = (row.get("token") or "").strip()

    if ats in ATS_FETCHERS:
        # one company, several boards: DoorDash keeps its Canada and India
        # roles on separate Greenhouse boards ("doordashusa|doordashcanada|...")
        jobs = [j for t in token.split("|") for j in ATS_FETCHERS[ats](t.strip())]
        return list({j["id"]: j for j in jobs}.values())       # same post, two keywords
    if ats == "detect":
        return detect_and_fetch(company, token)
    if ats == "workday":
        cfg = WORKDAY_BOARDS.get(company) or parse_workday_url(row.get("careers_url", ""))
        if not cfg:
            print(f"  {company}: add a Workday host/site (WORKDAY_BOARDS) — skipping")
            return []
        return fetch_workday(*cfg)
    if ats == "custom":
        fn = CUSTOM_FETCHERS.get(token)
        if fn:
            return fn(token)
        print(f"  {company}: custom board, no fetcher yet — skipping")
        return []
    # unknown hint (successfactors/eightfold/darwinbox/etc.) — try detection
    return detect_and_fetch(company, token)


# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #

def _has_any(text, needles):
    t = text.lower()
    return any(n.lower() in t for n in needles)


SKILL_PATTERNS = {s: _skill_pattern(s) for s in SKILLS}


def _skill_hits(text):
    t = text.lower()
    return [s for s, pat in SKILL_PATTERNS.items() if pat.search(t)]


def _skill_score(text):
    return len(_skill_hits(text))


_TERM_PATTERNS = {t: _skill_pattern(t) for t in {**CORE_TERMS, **SUPPORTING_TERMS}}


def fit_score(job, pay_tier=None, row=None):
    """The 0-100 match score (score_breakdown's total)."""
    row = dict(row or {}, pay_tier=(row or {}).get("pay_tier", pay_tier or ""))
    return score_breakdown(job, row)["total"]


# A year count only counts as a REQUIREMENT when experience-ish words follow:
# "5+ years of professional software experience", "3-5 years' experience",
# "8+ years in frontend development". The old bare "N year" pattern read
# company history as a demand — Mozilla ("shaped the internet over the last 25
# years") lost an EU role in 8 countries, Sierra lost roles to a founder bio
# ("18 years at Google"), Tower to "a 25+ year track record".
_YEARS_RE = re.compile(
    r"(?<![\d.$])(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*\d{1,2}\s*\+?\s*)?"
    r"(?:or\s+more\s+)?years?['’]?\s+(?:\([^)]{0,30}\)\s*)?"      # "8+ years (post-BS/MS) of..."
    r"(?:(?:of|in)\s+(?:[\w/+#.-]+\s+){0,4}?)?"
    r"(?:experience|exp\b|programming|coding|development|engineering|software"
    r"|industry|frontend|front-end|web)")
# Nobody asks for 16+ years; numbers that big are company age / founder bios.
YEARS_SANE_MAX = 15


def _desc_text(desc):
    """Lower-cased description for term matching. Lower-case "react" is the
    verb ("so companies can react faster" is in every Confluent post); the
    library is written "React" — 1,442 vs 81 in a 46k-posting sweep."""
    return re.sub(r"(?<![A-Za-z0-9])react(?![A-Za-z0-9])", "respond", desc or "").lower()


# "Partner with front-end teams" says who a backend role talks to, not what it does.
_COLLAB_RE = re.compile(
    r"(?:partner|work|collaborat|coordinat|interfac|liais)\w*\s+(?:closely\s+)?with\s+"
    r"(?:our\s+|the\s+|other\s+)?(?:front[\s-]?end|frontend|ui|ux|web|mobile)\s+"
    r"(?:and\s+\w+\s+)?(?:teams?|engineers?|developers?|counterparts?|partners?)")
# ...and so does a list of them: "collaborate cross-functionally with product
# managers, front end, qa and infra engineers" (an OKX trading backend). Only
# the frontend words inside such a list are dropped, never the whole span.
_ITEM = r"[a-z][\w/&+.-]*(?:\s+[a-z][\w/&+.-]*){0,2}"
_COLLAB_LIST_RE = re.compile(
    r"(?:partner|work|collaborat|coordinat|interfac|liais)\w*\s+(?:closely\s+|cross[\s-]functionally\s+)?"
    rf"with\s+(?:our\s+|the\s+|other\s+)?{_ITEM}(?:\s*(?:,|/|&|\band\b)\s*(?:and\s+)?{_ITEM})+"
    r"\s+(?:teams?|engineers?|developers?|counterparts?|partners?|stakeholders?)\b")
_FE_WORD_RE = re.compile(r"front[\s-]?end|frontend|(?<![a-z0-9])(?:ui|ux|web|mobile)(?![a-z0-9])")
# Hardware/compiler "front-ends" are not web frontends: TII's embedded tamper-
# detection firmware role passed on "analog and digital sensor front-ends".
_HW_FRONTEND_RE = re.compile(
    r"(?:sensor|analog|analogue|digital|rf|radio|optical|acquisition|signal|mixed[\s-]signal|receiver"
    r"|transceiver|afe|camera|audio|compiler|llvm)\s+front[\s-]?ends?")


def _evidence_text(desc):
    """_desc_text minus mentions of frontend that aren't the job itself."""
    d = _COLLAB_RE.sub(" ", _desc_text(desc))
    d = _COLLAB_LIST_RE.sub(lambda m: _FE_WORD_RE.sub(" ", m.group(0)), d)
    return _HW_FRONTEND_RE.sub(" ", d)


def boilerplate_terms(jobs, share=0.5, min_jobs=10):
    """CORE_TERMS one company prints in most of its posts are its template,
    not the role: 80% of Google SWE posts say "across the full-stack" and 78%
    "beyond web search", which let every generic Google role pass the smart
    gate. Measured on the company's GENERIC engineering titles only (the posts
    the gate judges), so a frontend company's real stack isn't discounted."""
    descs = [_desc_text(j["description"]) for j in jobs
             if j.get("description") and _role_title(j.get("title"))
             and not _has_token(j.get("title") or "", EXPLICIT_TITLE_TERMS)]
    if len(descs) < min_jobs:
        return frozenset()
    # Only WEAK terms can be template. If a company's every post says React or
    # TypeScript (Lovable, Vercel, Mozilla), that is its stack, not filler.
    return frozenset(term for term, pat in _TERM_PATTERNS.items()
                     if term in CORE_TERMS and term not in STRONG_EVIDENCE_TERMS
                     and sum(1 for d in descs if pat.search(d)) > share * len(descs))


# A role whose description says it is backend work, or is a QA/automation job,
# is out even under a full-stack title (owner, 2026-10-06). Calibrated on the
# 46k sweep: "this is a backend-focused role" (Spotify), "this role is
# backend-leaning" (Thomson Reuters), "full stack engineer with a back-end
# focus" (Adobe), "a strong focus on backend technologies" (Mozilla).
_BACKEND_FOCUS_RE = re.compile(
    r"back[\s-]?end[\s-]?(?:focused|heavy|oriented|leaning|centric|focus)"
    r"|focus(?:ed|ing)? (?:primarily |mainly |mostly )?on (?:the )?back[\s-]?end"
    r"|primarily (?:a )?back[\s-]?end|(?:strong|deep|stronger) back[\s-]?end (?:focus|orientation)")
_QA_FOCUS_RE = re.compile(
    r"test automation (?:framework|engineer|suite)|automation testing|manual testing"
    r"|quality assurance (?:engineer|role|team)|this (?:is a|role is an?) (?:qa|test|quality)")
_JAVA_RE = re.compile(r"(?<![a-z0-9])(java|spring(?: boot)?|hibernate|j2ee|jvm|kotlin|scala"
                      r"|microservices?|kafka|\.net|c#|golang)(?![a-z0-9])")
_FE_RE = re.compile(r"(?<![a-z0-9])(react(?:\.?js)?|typescript|javascript|next\.?js|angular|vue(?:\.js)?"
                    r"|css|html|front[\s-]?end|frontend|redux|tailwind|ui)(?![a-z0-9])")
_BACKEND_WORD_RE = re.compile(r"(?<![a-z0-9])back[\s-]?end(?![a-z0-9])")
# UI work, as opposed to languages a Node backend also uses (TypeScript)
_UI_WORK_RE = re.compile(r"(?<![a-z0-9])(react(?:\.?js)?|next\.?js|angular|vue(?:\.js)?|svelte|remix|css"
                         r"|html|front[\s-]?end|frontend|redux|tailwind|ui|ux|design systems?"
                         r"|web apps?|web applications?|user interfaces?|browsers?|full[\s-]?stack)(?![a-z0-9])")
# Strictly-frontend titles skip the Java-count check: a "Senior Frontend
# Engineer" post that mentions its Java backend is still a frontend job.
FRONTEND_ONLY_TITLE_TERMS = ["frontend", "front end", "front-end", "ui", "ui engineer",
                             "ui developer", "react", "typescript", "javascript", "next.js",
                             "nextjs", "design system", "design systems", "web developer",
                             "web engineer", "react native", "remix", "gatsby", "svelte",
                             "reactjs", "react.js", "micro-frontend", "micro frontend"]
# The React family — what makes an Angular/Vue role acceptable (owner: Angular
# or Vue alone, with no React-equivalent mentioned, is not a match).
_REACT_FAMILY_RE = re.compile(r"(?<![a-z0-9])(react(?:\.?js)?|react native|next\.?js|remix"
                              r"|gatsby|preact)(?![a-z0-9])")
_ANGULAR_VUE_RE = re.compile(r"(?<![a-z0-9])(angular(?:js)?|vue(?:\.?js)?|nuxt(?:\.?js)?)(?![a-z0-9])")
# .NET / C# roles are out whatever else they mention (owner).
DOTNET_TERMS = [".net", "dotnet", "asp.net", "c#", "csharp", "blazor", ".net core"]
_DOTNET_RE = re.compile(r"(?<![a-z0-9])(\.net(?: core)?|asp\.net|dotnet|c#|csharp|blazor)(?![a-z0-9])")


def off_focus(desc, title=""):
    """Backend-, Java- or QA-focused despite a matching title? Java-dominant =
    3+ JVM/backend-stack mentions and at least twice the frontend ones (the 16
    it caught in the sweep: Mastercard Connect API, Snowflake Product Security,
    Barclays' Java full-stack...); Databricks/Google full-stack roles, where
    frontend terms win, stay."""
    d = _desc_text(desc)
    if _BACKEND_FOCUS_RE.search(d) or _QA_FOCUS_RE.search(d):
        return True
    # an Angular / Vue stack with no React-family framework anywhere in the post
    if _ANGULAR_VUE_RE.search(d) and not _REACT_FAMILY_RE.search(d):
        return True
    if _has_token(title, FRONTEND_ONLY_TITLE_TERMS):
        return False
    if len(_DOTNET_RE.findall(d)) >= 2:                  # a .NET / C# full-stack job
        return True
    # backend all through and no UI work at all: Property Finder's "Senior
    # Software Engineer" (TypeScript on Node + Go services) said "backend" 6
    # times; TypeScript alone had let it past the smart gate
    if len(_BACKEND_WORD_RE.findall(d)) >= 3 and not _UI_WORK_RE.search(_evidence_text(desc)):
        return True
    java, fe = len(_JAVA_RE.findall(d)), len(_FE_RE.findall(d))
    return java >= 3 and java >= 2 * max(fe, 1)


def _core_text(d):
    """Description minus its optional blocks: from a "Nice to have:" /
    "Preferred qualifications" heading to the next real section heading (or
    600 chars, when the board flattened the headings away)."""
    while True:
        m = _OPTIONAL_HEAD_RE.search(d)
        if not m:
            return d
        nxt = _SECTION_HEAD_RE.search(d, m.end())
        end = nxt.start() if nxt and nxt.start() - m.end() < 1500 else min(len(d), m.end() + 600)
        d = d[:m.start()] + " . " + d[end:]


def core_stack_hits(desc, lenient=False):
    """Which of React / TypeScript / Next.js / JavaScript / GraphQL the post
    needs as a core skill. A mention doesn't count when it is a nice-to-have
    (its block or its sentence says so), when it's one name in a laundry list
    of 3+ other languages, or when it is a team the role merely works with
    (_evidence_text). `lenient` (frontend-only titles) keeps nice-to-haves."""
    d = _evidence_text(desc)
    if not lenient:
        d = _core_text(d)
    hits = set()
    for m in _CORE_STACK_RE.finditer(d):
        name = CORE_STACK_PRETTY.get(m.group(1), m.group(1))
        if name in hits:
            continue
        win = d[max(0, m.start() - 80):m.end() + 80]
        if (len(set(_OTHER_LANG_RE.findall(win))) >= 3
                and len(set(_CORE_STACK_RE.findall(win))) < 2):
            continue                                  # "Java, C++, Python, JavaScript or Go"
        if not lenient:
            # the sentence around it, bounded so a flattened bullet list
            # doesn't make one 1,000-char "sentence"
            lo = max(d.rfind(".", 0, m.start()), d.rfind(";", 0, m.start()), m.start() - 120)
            hi = min([i for i in (d.find(".", m.end()), d.find(";", m.end())) if i != -1]
                     + [m.end() + 120])
            if _OPTIONAL_CUE_RE.search(d[lo:hi]):
                continue
        hits.add(name)
    return hits


def profile_evidence(desc, ignore=frozenset(), lenient=False):
    """The smart gate: does the post need React, TypeScript, Next.js,
    JavaScript or GraphQL as a REQUIRED skill / core responsibility? AI words
    never count (owner, 2026-10-24). `ignore` is kept for callers that pass
    boilerplate_terms(); the core stack is never company template."""
    return bool(core_stack_hits(desc, lenient))


# Frontend WORK described without naming a framework (owner, 2026-10-24: keep
# Freshworks' "Staff Engineer - Full Stack" — "highly responsive frontend
# applications... browser rendering efficiency... component lifecycles, state
# management"). Only frontend / full-stack titles may pass this way.
_FE_WORK_SIGNAL_RE = re.compile(
    r"(?<![a-z0-9])(front[\s-]?end|frontend|user interfaces?|ui|ux|web applications?|web apps?"
    r"|single[\s-]page|spa|browsers?|components?|state management|css|html|design systems?"
    r"|accessibility|a11y|responsive|rendering|client[\s-]side)(?![a-z0-9])")
_FE_WORK_CANON = {"front end": "frontend", "front-end": "frontend", "user interface": "ui",
                  "user interfaces": "ui", "web application": "web app", "web applications": "web app",
                  "web apps": "web app", "browsers": "browser", "components": "component",
                  "single page": "spa", "single-page": "spa", "a11y": "accessibility",
                  "design systems": "design system", "client side": "client-side"}
FE_WORK_MIN_SIGNALS = 3


def frontend_work_signals(desc):
    """Distinct frontend-work signals in the required / core part of a post."""
    d = _core_text(_evidence_text(desc))
    return {_FE_WORK_CANON.get(m, m) for m in (re.sub(r"\s+", " ", x) for x in _FE_WORK_SIGNAL_RE.findall(d))}


def ai_boost_terms(desc):
    """AI terms in the post (LLM, agents, MCP, RAG, AI SDK...) — ranking only."""
    d = (desc or "").lower()
    return sorted({label for term, label in AI_BOOST_TERMS.items() if _token_re(term).search(d)})


def years_required(text):
    """Every minimum year-count the post states, e.g. {3, 8} for '3-5 or 8+'."""
    mins = set()
    for m in _YEARS_RE.finditer(text.lower()):
        lo = int(m.group(1))
        if 0 < lo <= YEARS_SANE_MAX:
            mins.add(lo)
    return mins


def experience_overlaps(text):
    """True when any stated minimum lands in the ideal EXP_MIN..EXP_MAX band."""
    return any(EXP_MIN_YEARS <= y <= EXP_MAX_YEARS for y in years_required(text))


def experience_out_of_reach(text):
    """Reject when the lowest minimum the post will accept exceeds the band.

    "7+ years" passes, "8+ years" does not. Note years_required() only captures
    numbers adjacent to the word "year", so a split ask like "3-5 or 8+ years"
    yields {8} and is rejected — conservative, which is the safe direction here.
    """
    mins = years_required(text)
    if not mins:
        return False                     # unstated — can't judge, keep it
    return min(mins) > EXP_HARD_MAX


def blocks_sponsorship(text):
    t = re.sub(r"\s+", " ", (text or "").lower())
    # US export-control boilerplate, not a visa stance — every Cloudflare post
    # says "...without sponsorship for an export license".
    t = re.sub(r"sponsorship for an? export licen[cs]e", "", t)
    for p in NO_SPONSORSHIP_RE:
        for m in p.finditer(t):
            # "we sponsor H1B... but can't guarantee sponsorship for every role"
            if "guarantee" not in m.group(0):
                return True
    return False


def _parse_date(value):
    """Best-effort date parsing across the very different ATS formats."""
    if not value:
        return None
    if isinstance(value, (int, float)):
        # lever is epoch MILLIS, eightfold is epoch SECONDS — tell them apart by
        # magnitude rather than trusting the source (1e11 ~= year 5138 in s).
        try:
            secs = value / 1000 if value >= 1e11 else value
            return datetime.fromtimestamp(secs, tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    s = re.sub(r"\s+", " ", str(value)).strip()   # amazon: "August  3, 2026"
    if s.isdigit() and len(s) >= 10:
        return _parse_date(int(s))
    if re.match(r"[A-Z][a-z]{2}, \d", s):          # RSS / RFC 822 (Teamtailor)
        try:
            return parsedate_to_datetime(s)
        except (TypeError, ValueError):
            pass
    s = re.sub(r"\s*UTC$", "+00:00", s)               # Recruitee "... 14:26:26 UTC"
    s = s.replace("Z", "+00:00")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)            # Goldman/Google nanoseconds
    s = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", s)      # Jibe "+0000" (py<3.11)
    for fmt in (None, "%Y-%m-%d %I:%M %p", "%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%d %b %Y"):
        try:
            dt = datetime.fromisoformat(s) if fmt is None else datetime.strptime(s, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    # Workday says things like "Posted 3 Days Ago" / "Posted Yesterday"
    m = re.search(r"(\d+)\+?\s*day", s.lower())
    if m:
        return datetime.now(timezone.utc) - timedelta(days=int(m.group(1)))
    if "today" in s.lower() or "yesterday" in s.lower():
        return datetime.now(timezone.utc) - timedelta(days=1)
    if re.search(r"(\d+)\+?\s*month", s.lower()):
        return datetime.now(timezone.utc) - timedelta(days=90)
    return None


def age_days(job):
    dt = _parse_date(job.get("posted"))
    if dt is None:
        return None
    return (datetime.now(timezone.utc) - dt).days


def is_fresh(job, max_age=None):
    age = age_days(job)
    return True if age is None else age <= (max_age or MAX_AGE_DAYS)


LEVEL_TOKENS = ["senior", "sr", "sr.", "staff", "lead", "ii", "iii", "iv", "2", "3", "4", "5",
                "mts", "smts", "expert", "principal"]


US_STATES = (
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut",
    "delaware", "florida", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas",
    "kentucky", "louisiana", "maine", "maryland", "massachusetts", "michigan", "minnesota",
    "mississippi", "missouri", "montana", "nebraska", "nevada", "new hampshire",
    "new jersey", "new mexico", "new york", "north carolina", "north dakota", "ohio",
    "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina", "south dakota",
    "tennessee", "texas", "utah", "vermont", "virginia", "washington", "west virginia",
    "wisconsin", "wyoming", "district of columbia")
# A US town that shares a name with a target city — Disney's "Bristol, CT,
# USA", "Dublin, OH, USA", "Bristol, Connecticut, United States of America"
# (2026-12-16) — was filed as the UK or Ireland. Drop "<town>, <state>" and
# "<town>, <XX>, USA" before matching. Two-letter codes count only with an
# explicit USA after them: IN, DE and CA are also India, Germany and Canada.
_US_PLACE_RE = re.compile(
    r"[^;,·|/]+,\s*(?:(?:" + "|".join(US_STATES) + r")\b|[a-z]{2}\s*,\s*"
    r"(?:usa|us|u\.s\.a?\.?|united states(?: of america)?)\b)")


def _drop_us_places(loc):
    return _US_PLACE_RE.sub(" usa ", loc)


def eligible_regions(location, title=""):
    """Eligible regions a location string names: any of REGION_KEYWORDS, or
    "remote" for remote / umbrella areas (Europe, EMEA, DACH, Nordics, North
    America) that name no ineligible place. Empty set = not eligible."""
    loc = _drop_us_places((location or "").lower())
    found = {r for r, kws in REGION_KEYWORDS.items() if _has_token(loc, kws)}
    if found:                         # a named eligible place always wins
        return found
    if _has_token(loc, REMOTE_AREA_TERMS):
        rest = loc
        for term in REMOTE_AREA_TERMS:
            rest = _token_re(term).sub(" ", rest)
        return set() if _has_token(rest, LOCATION_EXCLUDE) else {"remote"}
    if _has_token(loc, LOCATION_EXCLUDE):
        return set()
    if ALLOW_REMOTE and ("remote" in loc or not loc or _has_token(loc, REMOTE_ANYWHERE)):
        # Unqualified remote. Some boards leave `location` empty and put the
        # region in the title — "... Xet Storage - US Remote" — so re-check
        # there before accepting, allowed keywords still winning.
        blob = f"{loc} {(title or '').lower()}"
        if _has_token(blob, LOCATION_EXCLUDE) and not _has_token(blob, LOCATION_KEYWORDS):
            return set()
        return {"remote"}
    return set()


def reject_reason(job, boilerplate=frozenset(), max_age=None, pay_tier=None):
    """Why this posting is NOT a match, or None when it is. On a match,
    job["region"] is set to the region it is filed under. `pay_tier` is the
    company's CSV tier; None (tests, ad-hoc calls) skips the India pay filter."""
    job["title"] = title = (job["title"] or "").strip()
    desc = job["description"] or ""
    blob = f"{title} {desc}"
    job["location"] = job["location"] or ""      # one None used to crash the run

    if not _role_title(title):
        return "title is not frontend / full-stack / software engineer"
    if _role_excluded(title):
        return "title excluded (level, function, mobile-only, QA, backend language...)"
    if (_has_any(f" {title} ", SPECIALISATION_EXCLUDE)
            and not _has_token(title, FRONTEND_TITLE_TERMS)):
        return "specialisation title (ML / data / infra / SRE / research...)"
    if needs_other_language(title, desc):
        return "needs a language other than English / Hindi"
    if needs_citizenship_or_clearance(title, desc) or nationals_only(title, desc):
        return "needs a citizenship or security clearance"
    regions = eligible_regions(job["location"], title)
    if not regions:
        return "location outside the target regions (or not open remote)"
    if REQUIRE_SENIORITY and not _has_any(blob, SENIORITY_HINTS):
        return "no seniority signal"
    if not is_fresh(job, max_age):
        return "too old"
    if is_ml_research(title, desc):
        return "ML research / model training / MLOps role"
    # Smart gate: React / TypeScript / Next.js / JavaScript / GraphQL must be a
    # required skill or core responsibility. Frontend-only titles may have it
    # anywhere in the post; full-stack and generic titles need it in the
    # required/core part. A frontend/full-stack title may instead DESCRIBE
    # frontend work (3+ signals) without naming it, and AI product / app-layer
    # work qualifies on its own (owner, 2027-01-01: ai_product_qualifies()).
    if not profile_evidence(desc, boilerplate, lenient=_has_token(title, FRONTEND_ONLY_TITLE_TERMS)):
        if (len(desc) >= SHORT_DESC and _has_token(title, FRONTEND_TITLE_TERMS)
                and len(frontend_work_signals(desc)) >= FE_WORK_MIN_SIGNALS):
            pass                    # frontend work described, framework unnamed
        elif len(desc) >= SHORT_DESC and ai_product_qualifies(title, desc):
            pass                    # AI product / app-layer engineering
        elif len(desc) >= SHORT_DESC:
            return "neither the frontend stack nor AI product work is a required or core skill"
        if not _has_token(title, SHORT_DESC_TITLE_TERMS):
            return "no description to confirm the stack, and the title alone doesn't"
    if desc and off_focus(desc, title):
        return "description is backend-, Java-, .NET- or QA-focused"
    if desc and experience_out_of_reach(desc):
        return f"asks for more than {EXP_HARD_MAX} years"
    if desc and not _has_token(title, LEVEL_TOKENS):
        yrs = years_required(desc)
        if yrs and max(yrs) <= EXP_JUNIOR_MAX:
            return f"junior ask ({max(yrs)} years) under an unlevelled title"
    # A stated "no sponsorship" is out everywhere but India (owner,
    # 2027-01-02): even with a Canadian work permit he won't apply to an
    # employer that isn't sponsor-friendly. India: citizen, so US-template
    # "we do not sponsor visas" boilerplate there is still a lead.
    if desc and blocks_sponsorship(desc):
        regions &= {"india"}
        if not regions:
            return "says no visa sponsorship"
    # India pay (owner, 2027-01-01): a stated salary under 40 LPA is out
    # whatever the company; a stated 40+ passes; with none, the company's
    # pay tier must make 40 LPA+ plausible at this level (india_pay_ok).
    if pay_tier is not None and "india" in regions:
        lakhs = comp_info(job, "india")["lakhs"]
        why = None
        if lakhs and lakhs[1] < INDIA_LPA_FLOOR:
            why = f"India salary stated below ₹{INDIA_LPA_FLOOR} LPA"
        elif not lakhs and not india_pay_ok(pay_tier, title):
            why = (f"India role at a {pay_tier}-pay company below Lead/Staff level (40 LPA unlikely)"
                   if pay_tier in ("mid", "lead") else
                   f"India role at a {pay_tier or 'unrated'}-pay company, no salary stated (40 LPA unlikely)")
        if why:
            regions.discard("india")
            if not regions:
                return why
    best = region_for(job["location"])
    job["region"] = best if best in regions else min(
        regions, key=lambda r: REGION_ORDER.index(r) if r in REGION_ORDER else 99)
    return None


def matches(job, boilerplate=frozenset(), max_age=None, pay_tier=None):
    return reject_reason(job, boilerplate, max_age, pay_tier) is None


def region_for(location):
    # Longest matching place name wins: "London, Ontario" beats "london".
    loc = _drop_us_places((location or "").lower())
    best, best_len = None, 0
    for region, kws in REGION_KEYWORDS.items():
        for kw in kws:
            if len(kw) > best_len and _token_re(kw).search(loc):
                best, best_len = region, len(kw)
    if best:
        return best
    if (not loc or "remote" in loc or _has_token(loc, REMOTE_ANYWHERE)
            or _has_token(loc, REMOTE_AREA_TERMS)):
        return "remote"
    return "default"


# --------------------------------------------------------------------------- #
# Intelligence (owner brief, 2027-01-01): geo tiers, AI-product fit, pay,
# sponsorship/relocation flags and the 0-100 composite match score.
# --------------------------------------------------------------------------- #
# Priority 1 India + Canada (bulk of the budget), 2 EU / UK / UAE (Netherlands
# and Germany first), 3 APAC and worldwide remote (fallback: only shown with
# an exceptional score). A remote role open to India or Canada residents files
# under that country, so it is Priority 1.
GEO_TIER = {"india": 1, "canada": 1, "germany": 2, "sweden": 2, "finland": 2, "europe": 2,
            "uae": 2, "apac": 3, "remote": 3, "default": 3}
GEO_FAVOURED_RE = re.compile(r"netherlands|nederland|amsterdam|rotterdam|utrecht|eindhoven|the hague"
                             r"|germany|deutschland|berlin|munich|münchen|hamburg|frankfurt", re.I)
MATCH_MIN = 50       # hard cutoff: nothing below is alerted, queued or tailored
P3_MIN = 75          # Priority 3 only when exceptional
INDIA_LPA_FLOOR = 40     # the owner already earns 40 LPA+ (Noida)
# Rough INR per unit, January 2027 — puts a stated salary in any currency
# on one scale for the India floor and the pay targets below.
INR_PER = {"INR": 1, "USD": 85, "EUR": 92, "GBP": 108, "CAD": 61, "AED": 23, "SGD": 64, "AUD": 56,
           "CHF": 97, "SEK": 8, "NOK": 8, "DKK": 12}
# Owner's pay targets (2027-01-02), yearly base: India 60 LPA, Canada CAD
# 150k, Europe EUR 120k, UAE "similar" (EUR 120k ~ AED 480k). UK, APAC and
# remote use the EUR figure. A stated top of range at/above target earns full
# pay points; clearly under it (<85%) is flagged "Below target pay". Only the
# India 40 LPA floor rejects.
PAY_TARGETS = {"india": ("INR", 60e5), "canada": ("CAD", 150_000), "uae": ("AED", 480_000),
               "default": ("EUR", 120_000)}
INDIA_LPA_BOOST = 60     # = the India target, in lakhs
# Where the owner can already work: India (citizen), Canada (work permit,
# 2027-01-02). Only feasibility uses it — a Canada post saying "no
# sponsorship" is still rejected (reject_reason), by the owner's choice.
WORK_AUTH_REGIONS = {"india", "canada"}


def pay_target_lakhs(region):
    cur, amt = PAY_TARGETS.get(region) or PAY_TARGETS["default"]
    return amt * INR_PER[cur] / 1e5


def geo_tier(region):
    return GEO_TIER.get(region or "default", 3)


def row_geo_priority(row):
    """Ingestion priority from the CSV `region` column: boards hiring in India
    or Canada first, then EU / UK / UAE, then the rest (APAC, US, global)."""
    r = (row.get("region") or "").lower()
    if "india" in r or "canada" in r:
        return 1
    if re.search(r"\beu\b|europe|germany|netherlands|uae|\buk\b|ireland|sweden|finland|france"
                 r"|spain|czech|estonia|all target", r):
        return 2
    return 3


# --- AI product / app-layer fit ---------------------------------------------- #
AI_TITLE_TERMS = ["ai engineer", "applied ai", "ai software engineer", "ai developer", "llm engineer",
                  "genai engineer", "gen ai engineer", "generative ai", "ai product", "agent engineer",
                  "agents engineer", "ai full stack", "ai full-stack", "ai fullstack", "ai application",
                  "ai-native", "ai native", "ai applications"]
FOUNDING_TITLE_TERMS = ["founding engineer", "founding software engineer", "founding full stack",
                        "founding full-stack", "founding frontend", "founding product engineer"]
_AI_APP_SIGNAL_RE = re.compile(
    r"(?<![a-z0-9])(llms?|large language models?|genai|gen ai|generative ai|ai agents?|agentic"
    r"|multi[\s-]agent|agent (?:framework|workflows?|orchestration|platform)s?|rag|retrieval[\s-]augmented"
    r"|embeddings?|vector (?:dbs?|databases?|search|stores?)|mcp|model context protocol|prompt engineering"
    r"|evals|evaluation (?:frameworks?|pipelines?|harness)|openai|anthropic|gpt-?[345o]?|langchain|langgraph"
    r"|llamaindex|ai sdk|copilots?|chat (?:interfaces?|experiences?|ux)|conversational (?:ai|ui|interfaces?)"
    r"|streaming (?:ui|ux|responses?|tokens?)|token streaming|multimodal|fine[\s-]tun\w+|tool (?:use|calling)"
    r"|function calling|ai[\s-]powered|ai[\s-]native|ai features?|ai products?|ai experiences?|foundation models?)"
    r"(?![a-z0-9])")
_AI_APP_CANON = [("LLM", r"llm|language model|gpt|foundation model"), ("GenAI", r"gen ?ai|generative"),
                 ("Agents", r"agent"), ("RAG", r"rag|retrieval|embedding|vector"),
                 ("MCP", r"mcp|model context"), ("Evals", r"eval"),
                 ("Model APIs", r"openai|anthropic"), ("LLM frameworks", r"langchain|langgraph|llamaindex|ai sdk"),
                 ("Copilot / chat UX", r"copilot|chat|conversational"), ("Streaming UX", r"stream"),
                 ("Multimodal", r"multimodal"), ("Fine-tuning", r"fine"), ("Tool calling", r"tool|function"),
                 ("Prompt engineering", r"prompt"), ("AI product", r"ai")]
# Research / model-training / low-level MLOps work a frontend-first engineer
# won't pass screening for (owner, 2027-01-01).
_ML_RESEARCH_RE = re.compile(
    r"(?<![a-z0-9])(pytorch|tensorflow|jax|cuda|triton|cudnn|nccl|model training|train(?:ing)? (?:large )?models"
    r"|pre[\s-]?training|distributed training|training (?:runs|infrastructure|pipelines?|clusters?)"
    r"|inference (?:optimi[sz]ation|engines?|kernels?|servers?)|gpu kernels?|quantization|ph\.?\s?d"
    r"|publications?|neurips|icml|iclr|cvpr|mlops|kubeflow|feature stores?|model serving"
    r"|reinforcement learning|rlhf|computer vision|speech recognition|recommender systems?"
    r"|statistical modell?ing|deep learning|neural networks?|transformer architectures?)(?![a-z0-9])")
ML_RESEARCH_MIN = 3
_PRODUCT_SIGNAL_RE = re.compile(
    r"(?<![a-z0-9])(user[\s-]facing|end[\s-]to[\s-]end|full[\s-]?stack|customers?|product (?:engineering|teams?|features?)"
    r"|ship(?:ping)? (?:features|products?)|web app\w*|front[\s-]?end|frontend|ui|ux|typescript|javascript"
    r"|react|next\.?js|node(?:\.js)?|apis?|prototyp\w+)(?![a-z0-9])")
# Generic low-complexity CRUD / agency / brochure frontend (penalised)
_CRUD_AGENCY_RE = re.compile(
    r"(?<![a-z0-9])(wordpress|shopify themes?|landing pages?|brochure|jquery|bootstrap|websites? for (?:our )?clients"
    r"|digital agency|web agency|creative agency|email templates?|html/css|psd to html|figma to html"
    r"|cms (?:websites?|pages?)|elementor|webflow sites?)(?![a-z0-9])")


def ai_app_signals(desc):
    """Distinct AI product / app-layer signals in the required / core text."""
    d = _core_text(_desc_text(desc))
    out = []
    for m in {re.sub(r"\s+", " ", x) for x in _AI_APP_SIGNAL_RE.findall(d)}:
        label = next((lab for lab, pat in _AI_APP_CANON if re.search(pat, m)), "AI product")
        if label not in out:
            out.append(label)
    return sorted(out)


def ml_research_signals(desc):
    d = _core_text(_desc_text(desc))
    return sorted({re.sub(r"\s+", " ", x) for x in _ML_RESEARCH_RE.findall(d)})


def is_ml_research(title, desc):
    """Research / training / MLOps heavy — out unless the title is plainly frontend."""
    if _has_token(title, FRONTEND_ONLY_TITLE_TERMS) or not desc:
        return False
    return len(ml_research_signals(desc)) >= ML_RESEARCH_MIN


def ai_product_qualifies(title, desc):
    """The AI-product path through the smart gate (owner, 2027-01-01 — reverses
    the 2026-10-24 "AI words never qualify" rule for product/app-layer work).
    AI / founding / product titles need 2+ distinct AI app-layer signals and
    some product or UI work; a generic "Senior Software Engineer" needs 3+ AI
    signals AND UI evidence — Copilot-usage / prompt / SQL roles stay out."""
    sig = ai_app_signals(desc)
    if len(sig) < 2 or is_ml_research(title, desc):
        return False
    t = title.lower()
    ui = bool(core_stack_hits(desc, lenient=True)) or len(frontend_work_signals(desc)) >= 2
    if _has_token(t, AI_TITLE_TERMS + FOUNDING_TITLE_TERMS) or "product engineer" in t:
        return ui or bool(_PRODUCT_SIGNAL_RE.search(_core_text(_desc_text(desc))))
    if _has_token(t, EXPLICIT_TITLE_TERMS):
        return True
    return ui and len(sig) >= 3


# --- Compensation ---------------------------------------------------------- #
_INR = r"(?:₹|inr|rs\.?|rupees)"
_LAKH_UNIT = r"(?:lpa|lakhs?|lacs?|l\.?p\.?a\.?|l)(?![a-z])"
_LPA_RANGE_RE = re.compile(rf"{_INR}?\s*(\d{{1,3}}(?:\.\d+)?)\s*(?:{_LAKH_UNIT})?\s*(?:-|–|to)\s*{_INR}?\s*"
                           rf"(\d{{1,3}}(?:\.\d+)?)\s*{_LAKH_UNIT}", re.I)
_LPA_ONE_RE = re.compile(rf"{_INR}?\s*(\d{{1,3}}(?:\.\d+)?)\s*\+?\s*(?:lpa|lakhs?|lacs?)(?![a-z])", re.I)
_CRORE_RE = re.compile(rf"{_INR}?\s*(\d(?:\.\d+)?)\s*(?:cr|crores?)(?![a-z])", re.I)
_INR_ABS_RE = re.compile(rf"{_INR}\s*([\d,]{{6,}})(?:\s*(?:-|–|to)\s*{_INR}?\s*([\d,]{{6,}}))?", re.I)
_PAY_NOISE_RE = re.compile(r"insurance|cover(?:age)?|medical|bonus|relocation|stipend|reimburs|allowance|"
                           r"learning|wellness|funding|raised|revenue|valuation|users|customers|turnover|"
                           r"loan|per (?:month|mo)\b|monthly", re.I)
_FX_RANGE_RE = re.compile(
    r"(?<![a-z])(ca\$|c\$|cad|us\$|usd|\$|€|eur|£|gbp|aed|sgd|s\$|a\$|aud|chf)\s?(\d[\d,.]*)\s?(k)?\s*"
    r"(?:-|–|to)\s*(?:ca\$|c\$|cad|us\$|usd|\$|€|eur|£|gbp|aed|sgd|s\$|a\$|aud|chf)?\s?(\d[\d,.]*)\s?(k)?"
    r"(?:\s*(cad|usd|eur|gbp|aed|sgd|aud|chf))?", re.I)
_FX_CODE = {"ca$": "CAD", "c$": "CAD", "cad": "CAD", "us$": "USD", "usd": "USD", "$": "USD", "€": "EUR",
            "eur": "EUR", "£": "GBP", "gbp": "GBP", "aed": "AED", "sgd": "SGD", "s$": "SGD", "a$": "AUD",
            "aud": "AUD", "chf": "CHF"}


def _num(s):
    try:
        return float(str(s).replace(",", ""))
    except ValueError:
        return None


def india_pay_lakhs(text):
    """(low, high) annual pay in lakhs when an India post states it, else None:
    "₹45-60 LPA", "40 to 55 lakhs", "INR 50,00,000 - 70,00,000", "1.2 Cr".
    A figure next to insurance / bonus / relocation / funding words is not pay."""
    t = re.sub(r"\s+", " ", text or "")
    found = []
    for rx, kind in ((_LPA_RANGE_RE, "range"), (_CRORE_RE, "cr"), (_INR_ABS_RE, "abs"), (_LPA_ONE_RE, "one")):
        for m in rx.finditer(t):
            ctx = t[max(0, m.start() - 60):m.end() + 40]
            if _PAY_NOISE_RE.search(ctx):
                continue
            if kind == "range":
                lo, hi = _num(m.group(1)), _num(m.group(2))
            elif kind == "cr":
                lo = hi = _num(m.group(1)) * 100
            elif kind == "abs":
                lo = _num(m.group(1)) / 1e5
                hi = _num(m.group(2)) / 1e5 if m.group(2) else lo
            else:
                lo = hi = _num(m.group(1))
            if lo is None or hi is None or not (3 <= lo <= 500 and 3 <= hi <= 500) or lo > hi:
                continue
            found.append((lo, hi))
        if found:
            break                                      # the most specific form wins
    if not found:
        return None
    return min(f[0] for f in found), max(f[1] for f in found)


def comp_info(job, region):
    """Pay as the post states it, in a display line plus India lakhs when known.
    status: listed | unlisted. India posts without a figure are tagged
    "Comp Unlisted – Verify" (owner: infer from company tier, don't discard)."""
    desc = job.get("description") or ""
    sal = job.get("salary") or {}
    lakhs, text = None, ""
    if sal.get("max") or sal.get("min"):
        cur = (sal.get("currency") or "USD").upper()
        lo, hi = sal.get("min") or sal.get("max"), sal.get("max") or sal.get("min")
        mult = 12 if str(sal.get("period") or "").lower().startswith("month") else 1
        text = f"{cur} {lo:,.0f}–{hi:,.0f}" + (" /month" if mult == 12 else "")
        if cur in INR_PER:
            lakhs = (lo * mult * INR_PER[cur] / 1e5, hi * mult * INR_PER[cur] / 1e5)
    if region == "india" and lakhs is None:
        lakhs = india_pay_lakhs(desc)
        if lakhs:
            text = f"₹{lakhs[0]:g}–{lakhs[1]:g} LPA" if lakhs[0] != lakhs[1] else f"₹{lakhs[0]:g} LPA"
    if not text:
        m = _FX_RANGE_RE.search(desc)
        if m and (_num(m.group(2)) or 0) >= 20:
            cur = _FX_CODE.get((m.group(6) or m.group(1)).lower(), "USD")
            # "CAD $196,800 - $270,600": the code sits just before the symbol
            before = re.search(r"(cad|usd|eur|gbp|aed|sgd|aud|chf)\W{0,3}$", desc[max(0, m.start() - 8):m.start()], re.I)
            if before and m.group(1) == "$":
                cur = before.group(1).upper()
            k = lambda v, kk: (_num(v) or 0) * (1000 if kk else 1)
            lo, hi = k(m.group(2), m.group(3)), k(m.group(4), m.group(5) or m.group(3))
            if 20_000 <= lo <= hi <= 2_000_000:
                text = f"{cur} {lo:,.0f}–{hi:,.0f}"
                if cur in INR_PER:
                    lakhs = (lo * INR_PER[cur] / 1e5, hi * INR_PER[cur] / 1e5)
    if text:
        return {"status": "listed", "text": text, "lakhs": lakhs}
    return {"status": "unlisted", "lakhs": None,
            "text": "Comp Unlisted – Verify" if region == "india" else "Comp unlisted"}


def india_pay_ok(pay_tier, title):
    """With no stated salary, does the company's tier make 40 LPA+ plausible
    for this level? top/high: any level in band; mid and lead: from Lead /
    Staff / Founding up; low (bank GCCs, IT services) and unrated: no."""
    t = (title or "").lower()
    if pay_tier in INDIA_PAY_TIERS:
        return True
    if pay_tier in ("mid", "lead"):
        return _has_token(t, LEAD_LEVEL_TERMS + FOUNDING_TITLE_TERMS)
    return False


# --- Sponsorship / relocation / remote ------------------------------------ #
_SPONSOR_YES_RE = re.compile(
    r"visa sponsorship (?:is )?(?:available|provided|offered|supported|possible)|we (?:can |will |do )?sponsor"
    r"|(?:offer|provide|include)s?(?:ing)? (?:full |complete )?(?:visa )?sponsorship"
    r"|sponsorship (?:is )?(?:available|provided|offered)|(?:visa|work permit|immigration) (?:support|assistance)"
    r"|support (?:you )?(?:with|through) (?:the )?(?:visa|work permit|immigration)|blue card|relocation and visa"
    r"|lmia|global talent stream|skilled worker visa|highly skilled migrant|kennismigrant|30% ruling"
    r"|golden visa", re.I)
_RELOC_RE = re.compile(
    r"relocation (?:support|assistance|package|bonus|budget|allowance|is provided|available|help|costs?)"
    r"|(?:help|support|assist) (?:you )?(?:with )?(?:your )?relocat\w+|relocate you|relocation to", re.I)
_REMOTE_DESC_RE = re.compile(r"fully remote|remote[\s-]first|100% remote|work from anywhere|remote role", re.I)


def job_flags(job, region):
    desc = job.get("description") or ""
    loc = (job.get("location") or "").lower()
    flags = []
    if region != "india" and _SPONSOR_YES_RE.search(desc) and not blocks_sponsorship(desc):
        flags.append("Visa sponsorship")
    if _RELOC_RE.search(desc):
        flags.append("Relocation")
    if "remote" in loc or _REMOTE_DESC_RE.search(desc) or region == "remote":
        flags.append("Remote")
    if region != "india" and blocks_sponsorship(desc):
        flags.append("No sponsorship")
    comp = comp_info(job, region)
    if comp["lakhs"] and comp["lakhs"][1] < 0.85 * pay_target_lakhs(region):
        flags.append("Below target pay")
    return flags


# --- Composite score ------------------------------------------------------- #
STRETCH_YEARS = 7      # minimum ask at/above this is a reach (EXP_HARD_MAX still rejects 9+)
STACK_POINTS = {"React": 6, "TypeScript": 5, "Next.js": 4, "JavaScript": 2, "GraphQL": 2}


def score_breakdown(job, row=None, region=None):
    """0-100 match score with its parts (owner brief, 2027-01-01):
    role fit (AI + frontend-first) 40, seniority 15, pay / upside 15,
    geo tier 15, company quality 10, remote / relocation feasibility 5,
    minus a CRUD / agency penalty. MATCH_MIN (50) is the hard cutoff."""
    row = row or {}
    title = job["title"]
    t = title.lower()
    desc = job.get("description") or ""
    region = region or job.get("region") or region_for(job.get("location"))
    pay = (row.get("pay_tier") or "").strip().lower()
    tier = (row.get("tier") or "").strip().lower()
    key = (row.get("company") or "").strip().lower()

    # role fit 0-40
    if _has_token(t, AI_TITLE_TERMS):
        fam = 16
    elif _has_token(t, FRONTEND_ONLY_TITLE_TERMS):
        fam = 15
    elif _has_token(t, ["full stack", "fullstack", "full-stack"]):
        fam = 14
    elif _has_token(t, FOUNDING_TITLE_TERMS) or "product engineer" in t:
        fam = 13
    elif _has_token(t, EXPLICIT_TITLE_TERMS):
        fam = 11
    else:
        fam = 6
    stack = core_stack_hits(desc, lenient=True) if desc else {
        CORE_STACK_PRETTY[m] for m in _CORE_STACK_RE.findall(t) if m in CORE_STACK_PRETTY}
    stack_pts = min(14, sum(STACK_POINTS.get(s, 0) for s in stack))
    if not stack and desc and len(frontend_work_signals(desc)) >= FE_WORK_MIN_SIGNALS:
        stack_pts = 6
    ai = ai_app_signals(desc) if desc else []
    if not stack and desc and ai_product_qualifies(title, desc):
        stack_pts = max(stack_pts, 6)      # AI product work stands in for a named framework
    ai_pts = min(10, 3 * len(ai))
    d = _desc_text(desc)
    supporting = {s for s in {**CORE_TERMS, **SUPPORTING_TERMS} if s in SKILLS and _TERM_PATTERNS[s].search(d)}
    role = min(40, fam + stack_pts + ai_pts + min(4, len(supporting)))

    # seniority 0-15
    if _has_token(t, ["staff", "lead", "tech lead", "senior staff"]):
        sen = 15
    elif _has_token(t, FOUNDING_TITLE_TERMS):
        sen = 13
    elif _has_token(t, ["senior", "sr", "sr.", "iii", "3", "sde iii", "sde-iii", "iv", "4", "5"]):
        sen = 13
    elif _has_token(t, ["ii", "2", "mts"]):
        sen = 9
    elif desc and experience_overlaps(desc):
        sen = 10
    elif pay in ("top", "high") or tier in ("6-ai-startup", "7-premium", "0-quant"):
        sen = 5          # strong companies that don't level titles (most AI startups)
    else:
        sen = 3          # unlevelled, no years stated, unknown employer: usually junior/mid

    # pay / upside 0-15
    comp = comp_info(job, region)
    pay_pts = {"top": 13, "high": 10, "mid": 5, "low": 1, "": 2}.get(pay, 2)
    if pay == "lead":
        pay_pts = 8 if _has_token(t, LEAD_LEVEL_TERMS) else 4
    if tier in ("0-quant", "6-ai-startup", "7-premium"):
        pay_pts += 2
    if comp["lakhs"]:
        hi, target = comp["lakhs"][1], pay_target_lakhs(region)
        if hi >= target:
            pay_pts = 15
        elif hi >= 0.85 * target:
            pay_pts = max(pay_pts, 10)
        else:
            pay_pts = min(pay_pts, 4)     # stated, and well under the owner's target
    pay_pts = min(15, pay_pts)

    # geo tier 0-15
    g = geo_tier(region)
    geo = {1: 15, 2: 10, 3: 4}[g]
    if g == 2 and GEO_FAVOURED_RE.search(job.get("location") or ""):
        geo = 12

    # company quality 0-10
    if key in STRONG_REFERRALS or key in REFERRAL_GROUP:
        company = 10
    elif key in REFERRAL_NETWORK:
        company = 8
    elif tier in ("7-premium", "0-quant"):
        company = 8
    else:
        company = {"top": 7, "high": 5, "mid": 3, "lead": 3, "low": 1}.get(pay, 1)
        if tier == "6-ai-startup":
            company = max(company, 6)

    # remote / relocation feasibility 0-5
    flags = job_flags(job, region)
    if region in WORK_AUTH_REGIONS or "Visa sponsorship" in flags or "Relocation" in flags:
        feas = 5
    elif "Remote" in flags:
        feas = 4
    else:
        feas = 2 if g < 3 else 1

    penalty = 0
    if len(set(_CRUD_AGENCY_RE.findall(d))) >= 2 and not ai:
        penalty = 10
    yrs = years_required(desc) if desc else set()
    if yrs and min(yrs) >= STRETCH_YEARS:
        penalty += 5      # a stretch: the owner has ~5.5 years (Aug 2021 on)
    parts = {"role_fit": role, "seniority": sen, "pay_upside": pay_pts, "geo": geo,
             "company": company, "feasibility": feas, "penalty": -penalty}
    return {"total": max(0, min(100, sum(parts.values()))), "parts": parts, "geo_tier": g,
            "ai": ai, "stack": sorted(stack), "comp": comp, "flags": flags}


def below_cutoff(score):
    """Hard cutoff: under MATCH_MIN, or Priority 3 under P3_MIN."""
    return score["total"] < MATCH_MIN or (score["geo_tier"] == 3 and score["total"] < P3_MIN)


CITY_ALIASES = {"bangalore": "bengaluru", "gurgaon": "gurugram", "bombay": "mumbai", "madras": "chennai",
                "new delhi": "delhi", "münchen": "munich", "muenchen": "munich", "köln": "cologne"}


def job_fingerprint(company, title, location):
    """Cross-source identity: the same role reposted under a new id, or on a
    portal and the company board, is one job."""
    norm = lambda s, n: re.sub(r"[^a-z0-9]", "", (s or "").lower())[:n]
    loc = re.split(r"[;|]", location or "")[0].lower()
    for alias, city in CITY_ALIASES.items():
        loc = re.sub(rf"\b{alias}\b", city, loc)
    return f"fp:{norm(company, 24)}:{norm(title, 80)}:{norm(loc, 24)}"


def canonical_url(url):
    """URL without query string, fragment, trailing slash or case in the host."""
    u = (url or "").strip()
    if not u:
        return ""
    u = re.sub(r"[?#].*$", "", u).rstrip("/")
    m = re.match(r"(https?://)([^/]+)(.*)", u, re.I)
    return f"url:{m.group(2).lower()}{m.group(3)}" if m else f"url:{u}"


# --------------------------------------------------------------------------- #
# State + email
# --------------------------------------------------------------------------- #

def load_seen():
    return set(json.loads(SEEN_PATH.read_text())) if SEEN_PATH.exists() else set()


def save_seen(seen):
    SEEN_PATH.write_text(json.dumps(sorted(seen)))


def load_health():
    try:
        return json.loads(HEALTH_PATH.read_text())
    except (OSError, ValueError):
        return {}


def check_health(results, health, today=None):
    """Update per-source counts; return email notes for silent failures: a
    source that used to list HEALTH_MIN_POSTINGS+ and now lists 0 (for up to
    HEALTH_ALERT_DAYS), a big board that collapses, or one whose postings all
    lack a location. Errors are reported separately, so they don't touch the
    record."""
    today = today or datetime.now(timezone.utc).date().isoformat()
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    zeros, drops, blank, stuck = [], [], [], []
    for row, jobs, err in results:
        if err:
            # Observability fields for a failing source (owner, 2027-01-01);
            # count/ok_at stay as they were, so the Workday lane still puts the
            # longest-unread board first. A board the lane never reached isn't a failure.
            if isinstance(err, WorkdayDeferred):
                continue
            rec = health.setdefault(row["company"], {})
            blocked = _workday_challenged(err) or _other_challenged(err) or _icims_down(row, err)
            rec.update(last_run=stamp, status="blocked" if blocked else "error",
                       error=str(err)[:200], http_error_count=rec.get("http_error_count", 0) + 1)
            continue
        name, n = row["company"], len(jobs)
        if (row.get("confidence") or "").strip().lower() == "broken":
            continue        # audited as having no source (reason in notes): 0 is expected
        # Every Workable role came back with no location for months (the
        # parser read a field the API doesn't send) and passed as "remote".
        # Sitemap boards (Criteo, Loblaw) have no location in the list by design:
        # it comes from each job page, read only for candidates.
        sitemap = (row.get("ats") or "").strip().lower() == "sitemap_jobs"
        if (n >= HEALTH_MIN_POSTINGS and not sitemap
                and not any((j.get("location") or "").strip() for j in jobs)):
            blank.append(f"{name} ({n})")
        rec = health.get(name) or {}
        last_good, since = rec.get("nonzero", 0), rec.get("zero_since")
        if n == 0 and last_good >= HEALTH_MIN_POSTINGS:
            since = since or today
            age = (datetime.fromisoformat(today) - datetime.fromisoformat(since)).days
            if age <= HEALTH_ALERT_DAYS:
                zeros.append(f"{name} (had {last_good} on {rec.get('nonzero_at', '?')})")
        elif n:
            since = None
            prev = rec.get("count", 0)
            # Workday reads only fresh pages now (fetch_workday), so its count
            # follows recent postings, not board size: a drop there means nothing.
            # Same for the Greenhouse search: it returns candidates in its
            # freshness window (30 days on its first check, 3 after).
            if (prev >= 20 and n < prev * HEALTH_DROP_RATIO and not _is_workday(row)
                    and row.get("ats") != "greenhouse_search"):
                drops.append(f"{name} {prev}→{n}")
        zero_runs = rec.get("consecutive_zero_runs", 0) + 1 if n == 0 else 0
        if zero_runs == 3 and last_good and last_good < HEALTH_MIN_POSTINGS:
            stuck.append(f"{name} (had {last_good})")   # small boards the zero alert skips
        keep = {k: v for k, v in rec.items() if k in ("workday_blocked",)}
        health[name] = {**keep, "count": n, "nonzero": n or last_good, "ok_at": today,
                        "nonzero_at": today if n else rec.get("nonzero_at"), "zero_since": since,
                        "last_run": stamp, "status": "ok" if n else "zero", "jobs_fetched": n,
                        "http_error_count": 0, "consecutive_zero_runs": zero_runs}
    notes = []
    if zeros:
        notes.append("Returned 0 postings but listed some before — possibly broken: " + "; ".join(zeros) + ".")
    if drops:
        notes.append("Sharp drop in postings: " + "; ".join(drops) + ".")
    if stuck:
        notes.append("Zero postings for 3 runs in a row: " + "; ".join(stuck) + ".")
    if blank:
        notes.append("Postings came back with no location (all treated as remote) — parser may be broken: "
                     + "; ".join(blank) + ".")
    return notes


def save_health(health):
    HEALTH_PATH.write_text(json.dumps(health, indent=1, sort_keys=True))


PRETTY_SKILLS = {
    "react": "React", "reactjs": "React", "typescript": "TypeScript",
    "javascript": "JavaScript", "next.js": "Next.js", "nextjs": "Next.js",
    "node": "Node.js", "node.js": "Node.js", "graphql": "GraphQL", "css": "CSS",
    "html": "HTML", "ssr": "SSR", "a11y": "Accessibility", "accessibility": "Accessibility",
    "seo": "SEO", "i18n": "i18n", "redux": "Redux", "tailwind": "Tailwind", "vite": "Vite",
    "apollo": "Apollo", "apollo federation": "Apollo Federation", "jest": "Jest",
    "core web vitals": "Core Web Vitals", "design system": "Design systems",
    "web performance": "Web performance", "tanstack": "TanStack", "react query": "React Query",
}
CORE_STACK_ORDER = ["React", "TypeScript", "Next.js", "JavaScript", "GraphQL"]


def explain_match(job):
    """Why you're seeing this: the core stack the post needs, the other
    resume skills it names, AI boost terms, experience ask and level."""
    title = job["title"]
    desc = job.get("description") or ""
    stack = core_stack_hits(desc, lenient=True) if desc else set()
    if not stack:                       # short description: the title says it
        stack = {CORE_STACK_PRETTY[m] for m in _CORE_STACK_RE.findall(title.lower())
                 if m in CORE_STACK_PRETTY}
    core = [s for s in CORE_STACK_ORDER if s in stack]
    if not core and desc and len(frontend_work_signals(desc)) >= FE_WORK_MIN_SIGNALS:
        core = ["Frontend work (framework not named)"]
    d = _desc_text(desc)
    extra = [PRETTY_SKILLS[t] for t in PRETTY_SKILLS
             if t in SKILLS and PRETTY_SKILLS[t] not in CORE_STACK_ORDER and _token_re(t).search(d)]
    years = years_required(desc)
    in_band = sorted(y for y in years if EXP_MIN_YEARS <= y <= EXP_MAX_YEARS)
    t = title.lower()
    level = ("Staff" if _has_token(t, ["staff"]) else
             "Lead" if _has_token(t, ["lead"]) else
             "Senior" if _has_token(t, ["senior", "sr", "sr.", "iii", "3"]) else
             "Mid" if _has_token(t, ["ii", "2", "mts"]) else "")
    return {"skills": core + list(dict.fromkeys(extra))[:4], "core": core,
            "ai": ai_boost_terms(desc),
            "years": (in_band or sorted(years) or [None])[0],
            "years_ok": bool(years) and experience_overlaps(desc),
            "level": level}


# One line on why a role beats the current one (Senior SWE, current employer):
# pay band from the CSV tier, then what the role itself adds.
STEP_UP_BY_TIER = {
    "9-gov-portal": "Official government job portal",
    "9-aggregator": "Found via a job aggregator",
    "0-quant": "Top trading firm: pay well above product-company bands",
    "6-ai-startup": "Well-funded AI company: AI-native product work plus equity",
}
STEP_UP_BY_PAY = {
    "top": "Top-of-market pay band and a stronger engineering brand",
    "high": "Pays above typical Noida senior bands at a strong product company",
    "lead": "Pays 50 LPA+ at Lead/Staff/VP level",
    "mid": "Established product company",
    "low": "Large employer",
}


def step_up_reason(tier, pay_tier, title, region, why):
    base = STEP_UP_BY_TIER.get(tier) or STEP_UP_BY_PAY.get(pay_tier) or "Product company"
    if tier == "7-premium" and pay_tier in ("top", "high"):
        base = "Premium brand with top-of-market pay"
    extras = []
    if why.get("level") == "Staff":
        extras.append("Staff title, a level above Senior")
    if region in ("canada", "germany", "sweden", "finland", "europe", "apac", "uae"):
        extras.append(f"move to {REGION_LABELS[region]}")
    elif region == "remote":
        extras.append("remote")
    if why.get("ai"):
        extras.append("uses your AI-agent / MCP work")
    return base + ("; " + ", ".join(extras) if extras else "")


def _short_locations(locs, limit=3):
    flat = []
    for loc in locs:
        for part in str(loc).split(";"):
            part = re.sub(r"\s+", " ", part).strip(" ,")
            if part and part.lower() not in (f.lower() for f in flat):
                flat.append(part)
    # "India" adds nothing next to "Bangalore, India"
    flat = [f for f in flat if not any(f != o and f.lower() in o.lower() for o in flat)]
    shown = " · ".join(flat[:limit])
    return shown + (f" +{len(flat) - limit} more" if len(flat) > limit else "")


def _group_matches(new_matches):
    """One entry per (company, title, region): Mozilla posts the same role in
    eight countries and Microsoft posts identical "Software Engineer II" reqs —
    show each once, with every location and the freshest age."""
    groups = {}
    for m in new_matches:
        key = (m["company"].lower(), re.sub(r"\W+", " ", m["title"].lower()).strip(), m["region"])
        g = groups.get(key)
        if g is None:
            groups[key] = {**m, "locations": [m["location"]], "count": 1}
            continue
        g["locations"].append(m["location"])
        g["count"] += 1
        g["fit"] = max(g["fit"], m["fit"])
        if m["age"] is not None and (g["age"] is None or m["age"] < g["age"]):
            g["age"], g["url"] = m["age"], m["url"]
    return list(groups.values())


def _age_label(age):
    return "new" if age is None else "today" if age <= 0 else "1 day ago" if age == 1 else f"{age} days ago"


def ranked_matches(new_matches):
    """Geo tier (P1 India/Canada, P2 EU/UK/UAE, P3 rest), then REFERRAL, then
    match score, then freshest (owner, 2027-01-01; referrals-first was the
    2026-10-24 order and still leads within a tier)."""
    return sorted(_group_matches(new_matches),
                  key=lambda x: (x.get("geo_tier", 3), not x.get("referral"), -x["fit"],
                                 x["age"] if x["age"] is not None else 99))


def _region_counts(items):
    c = collections.Counter(m["region"] for m in items)
    order = lambda r: REGION_ORDER.index(r) if r in REGION_ORDER else len(REGION_ORDER)
    return " · ".join(f"{REGION_LABELS.get(r, r)} {n}" for r, n in sorted(c.items(), key=lambda kv: order(kv[0])))


STAR = "⭐"


def _tag(m):
    """A star for a referral company or one in the referral network (owner,
    2026-12-16: an emoji to catch the eye instead of the words)."""
    return STAR if m.get("referral") or m.get("network") else ""


def render_text(items):
    total = len(items)
    lines = [f"{total} new role{'s' if total != 1 else ''} — {_region_counts(items)}",
             f"Resume: {Path(RESUME_FILE).name} · {STAR} referral / network · sorted P1 India/Canada → P2 EU/UK/UAE → P3, then referral, match %, freshness · only ≥{MATCH_MIN}% matches", ""]
    # owner, 2026-12-16: no "AI boost" or "Step up" lines — score, skills, link
    for n, m in enumerate(items, 1):
        tag = f"{_tag(m)} " if _tag(m) else ""
        lines.append(f"{n}. {tag}{m['company']} — {m['title']}")
        lines.append(f"   {_meta_line(m)}")
        if m["why"]["skills"]:
            lines.append(f"   Core skills: {', '.join(m['why']['skills'])}")
        lines.append(f"   {m['url']}")
        lines.append("")
    return "\n".join(lines)


EMAIL_MAX_BYTES = 90_000       # Gmail clips bodies over ~102 KB — overflow goes
                               # to the attached full digest instead


def _meta_line(m):
    """'Bengaluru, India · score 82/100 · today · Senior · 5+ yrs (in range)'"""
    why = m["why"]
    bits = [f"P{m.get('geo_tier', 3)}", _short_locations(m["locations"], 2), f"match {m['fit']}%",
            (m.get("comp") or {}).get("text", ""), _age_label(m["age"])] + list(m.get("flags") or [])
    if why["level"]:
        bits.append(why["level"])
    if why["years"] is not None:
        bits.append(f"{why['years']}+ yrs" + (" (in range)" if why["years_ok"] else ""))
    if m.get("count", 1) > 1:
        bits.append(f"{m['count']} postings")
    return " · ".join(b for b in bits if b)


def render_html(items, boards, max_bytes=None, notes=()):
    """Plain HTML — headings, a numbered list, links; no CSS or colours, so it
    reads the same in every mail client. Returns (html, n_left_out); past
    max_bytes the rest is left to the attached full digest (Gmail clips ~102 KB)."""
    esc = html.escape
    total = len(items)
    parts = [f"<html><body><h2>{total} new role{'s' if total != 1 else ''}</h2>"
             f"<p>{esc(_region_counts(items))}<br>{datetime.now().strftime('%A %d %b, %H:%M')}"
             f" · {STAR} referral / network · sorted P1 India/Canada → P2 EU/UK/UAE → P3, then referral,"
             f" match %, freshness · only ≥{MATCH_MIN}% matches · resume: "
             f"{esc(Path(RESUME_FILE).name)}</p><ol>"]
    size, left_out = len(parts[0]), 0
    for i, m in enumerate(items):
        tag = f"{_tag(m)} " if _tag(m) else ""
        skills = (f"<br>Core skills: {esc(', '.join(m['why']['skills']))}" if m["why"]["skills"] else "")
        item = (f'<li>{tag}<a href="{esc(m["url"], quote=True)}"><b>{esc(m["title"])}</b></a> — '
                f'{esc(m["company"])}<br>{esc(_meta_line(m))}{skills}<br><br></li>')
        if max_bytes and size + len(item) > max_bytes:
            left_out = total - i
            break
        parts.append(item)
        size += len(item)
    parts.append("</ol>")
    foot = [f"Checked {boards} career boards. Links open the job description, not the apply form."]
    if left_out:
        foot.append(f"{left_out} more roles are in the attached full digest.")
    foot += [esc(n) for n in notes]
    parts.append("<hr><p>" + "<br>".join(foot) + "</p></body></html>")
    return "".join(parts), left_out


def send_email(new_matches, boards=0, notes=()):
    if not new_matches:
        print("No new matches — no email sent.")
        return

    items = ranked_matches(new_matches)
    total = len(items)
    body = render_text(items) + "".join(f"\nNote: {n}" for n in notes)
    page, left_out = render_html(items, boards, max_bytes=EMAIL_MAX_BYTES, notes=notes)
    full_page, _ = render_html(items, boards, notes=notes)

    if not (SMTP_USER and SMTP_PASS):
        print("SMTP not configured — digest below:\n")
        print(body)
        (HERE / "digest_preview.html").write_text(page, encoding="utf-8")
        (HERE / "digest_full_preview.html").write_text(full_page, encoding="utf-8")
        print(f"HTML preview: {HERE / 'digest_preview.html'} ({len(page) // 1024} KB, "
              f"{left_out} roles only in the full digest)")
        return

    starred = sum(1 for m in items if _tag(m))
    msg = EmailMessage()
    msg["Subject"] = (f"[Job alerts] {total} new role{'s' if total != 1 else ''}"
                      + (f" — {STAR} {starred}" if starred else "")
                      + f" — {_region_counts(items)}")
    msg["From"], msg["To"] = SMTP_USER, EMAIL_TO
    msg.set_content(body)
    msg.add_alternative(page, subtype="html")
    if left_out:
        # attachments don't count toward Gmail's clipping limit
        msg.add_attachment(full_page.encode("utf-8"), maintype="text", subtype="html",
                           filename=f"job-digest-{datetime.now():%Y-%m-%d}.html")
    p = HERE / RESUME_FILE
    if p.exists():
        msg.add_attachment(p.read_bytes(), maintype="application", subtype="pdf", filename=p.name)

    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT,
                          context=ssl.create_default_context()) as s:
        s.login(SMTP_USER, SMTP_PASS)
        s.send_message(msg)
    print(f"Emailed {total} match(es) to {EMAIL_TO}.")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def _fetch_row(row, first_check=False, catchup=None):
    t0 = time.time()
    _DETAIL.max_age = BACKFILL_DAYS if first_check else catchup
    try:
        jobs = fetch_for_row(row)
    except Exception as e:
        print(f"  ✗ {row['company']}: {e}", flush=True)
        return row, [], e
    finally:
        _DETAIL.max_age = None
    print(f"  ✓ {row['company']}: {len(jobs)} postings ({time.time() - t0:.0f}s)", flush=True)
    time.sleep(random.uniform(*BOARD_PAUSE))     # per worker, between boards
    return row, jobs, None


def _is_workday(row):
    return (row.get("ats") or "").strip().lower() == "workday"


def _workday_rate_limited(err):
    resp = getattr(err, "response", None)
    return (resp is not None and resp.status_code == 429 and not _cf_challenge(resp)
            and urlparse(resp.url or "").netloc.endswith("." + WORKDAY_KEY))


def _workday_challenged(err):
    resp = getattr(err, "response", None)
    return _cf_challenge(resp) and urlparse(resp.url or "").netloc.endswith("." + WORKDAY_KEY)


def _other_challenged(err):
    """A Cloudflare challenge from anything but Workday (Rippling since 2026-12)."""
    resp = getattr(err, "response", None)
    return _cf_challenge(resp) and not _workday_challenged(err)


ICIMS_ATS = {"jibe", "icims"}


def _icims_down(row, err):
    """iCIMS (Jibe career sites and classic *.icims.com boards) went offline on
    2026-12-17 after a security incident: hosts stopped resolving or timed out,
    and Jibe sites (Docusign) fell back to a plain HTML page."""
    if (row.get("ats") or "").strip().lower() not in ICIMS_ATS:
        return False
    return isinstance(err, (requests.ConnectionError, requests.Timeout, ValueError))


class WorkdayDeferred(Exception):
    """A Workday board the lane didn't reach before WORKDAY_LANE_MINUTES."""


def _workday_priority(items, health):
    """Referral boards first, then geo priority (P1 India/Canada first), then
    least recently fetched (never = first)."""
    def key(item):
        name = item[1]["company"]
        k = name.strip().lower()
        referral = k in STRONG_REFERRALS or k in REFERRAL_GROUP
        return (not referral, row_geo_priority(item[1]), (health.get(name) or {}).get("ok_at", ""),
                random.random())
    return sorted(items, key=key)


def _sleep_until(seconds, deadline):
    time.sleep(max(0.0, min(seconds, deadline - time.time())))


def _workday_lane(items, known, results, deadline, catchup=None):
    """Workday boards one at a time until the deadline; rate-limited ones get
    a second try after a cooldown if time is left."""
    def run(batch):
        streak = 0
        for i, r in batch:
            if time.time() >= deadline:
                results[i] = (r, [], WorkdayDeferred("Workday time budget used; next run"))
                continue
            results[i] = _fetch_row(r, r["company"] not in known,
                                    catchup=(catchup or {}).get(r["company"]))
            limited = results[i][2] is not None and _workday_rate_limited(results[i][2])
            streak = streak + 1 if limited else 0
            if streak >= WORKDAY_BREAKER:
                wait = random.uniform(*WORKDAY_BREAK)
                print(f"Workday refused {streak} boards in a row; pausing {wait:.0f}s", flush=True)
                _sleep_until(wait, deadline)
                streak = 0
    run(items)
    # Workday's bot check comes and goes per tenant (Visa refused, then fine
    # ten minutes later), so refused boards are simply asked again — same
    # client, one request each — up to WORKDAY_RETRY_ROUNDS times.
    for _ in range(WORKDAY_RETRY_ROUNDS):
        retry = [(i, r) for i, r in items if results[i][2] is not None
                 and (_workday_rate_limited(results[i][2]) or _workday_challenged(results[i][2]))]
        if not retry or time.time() >= deadline:
            break
        wait = random.uniform(*WORKDAY_COOLDOWN)
        print(f"Workday refused {len(retry)} board(s); asking again after {wait:.0f}s", flush=True)
        _sleep_until(wait, deadline)
        run(random.sample(retry, len(retry)))


def catchup_windows(companies, known, health, today=None):
    """Boards coming back from an outage (blocked, erroring, or silently
    returning 0): judge them over every day since their last good read, not
    just MAX_AGE_DAYS, so nothing posted while they were down is lost. Only
    known boards — a first check already backfills everything. Days since
    the last good read + 1 (ok_at has no time of day), at most
    CATCHUP_MAX_DAYS; boards read within MAX_AGE_DAYS get no entry."""
    today = datetime.fromisoformat(today) if today else datetime.now(timezone.utc)
    out = {}
    for row in companies:
        name = row["company"]
        rec = health.get(name) or {}
        # a parser that silently returns 0 still "succeeds": count from the
        # last day it actually listed something
        last = rec.get("nonzero_at") if rec.get("zero_since") else rec.get("ok_at")
        if name not in known or not last:
            continue
        gap = (today.date() - datetime.fromisoformat(last).date()).days + 1
        if gap > MAX_AGE_DAYS:
            out[name] = min(gap, CATCHUP_MAX_DAYS)
    return out


def catchup_note(results, catchup):
    """Name the boards that came back this run and how far back they were read."""
    # a board that still lists 0 hasn't come back: it's in the "returned 0"
    # note instead (Atlassian/GitHub were in both on 2026-12-21). Workday is
    # the exception: it reads only fresh pages, so 0 can be a good read.
    back = [f"{row['company']} ({catchup[row['company']]} days)" for row, jobs, err in results
            if not err and (jobs or _is_workday(row)) and row["company"] in catchup]
    if not back:
        return []
    return [f"Back after an outage, so every role posted while it was down was checked "
            f"({len(back)}): {', '.join(back)}."]


def fetch_all(companies, known, health=None, catchup=None):
    """Fetch every board. Boards go out in a fresh random order each run with
    random pauses (owner rule, 2026-11-26: every board runs every run). The
    one exception is forced by Workday's per-IP limit: Workday boards run one
    at a time in their own lane alongside the FETCH_WORKERS pool, for at most
    WORKDAY_LANE_MINUTES, least recently fetched first, so the digest always
    goes out and every Workday board is reached over a few runs. Results come
    back in CSV order."""
    health = load_health() if health is None else health
    deadline = time.time() + WORKDAY_LANE_MINUTES * 60
    _WD_DEADLINE[0] = deadline
    # P1 (India/Canada) boards start first, then P2, then the rest; random
    # within a tier (owner, 2027-01-01: bulk of the freshness budget to P1).
    order = sorted(random.sample(range(len(companies)), len(companies)),
                   key=lambda i: row_geo_priority(companies[i]))
    results = [None] * len(companies)
    workday = _workday_priority([(i, companies[i]) for i in order if _is_workday(companies[i])],
                                health)
    with ThreadPoolExecutor(FETCH_WORKERS) as pool, ThreadPoolExecutor(1) as wd_lane:
        lane = wd_lane.submit(_workday_lane, workday, known, results, deadline, catchup)
        futures = {i: pool.submit(_fetch_row, companies[i], companies[i]["company"] not in known,
                                  catchup=(catchup or {}).get(companies[i]["company"]))
                   for i in order if not _is_workday(companies[i])}
        for i, f in futures.items():
            results[i] = f.result()
        lane.result()
    _WD_DEADLINE[0] = float("inf")
    return results


def _days_down(name, health, today=None):
    """' (blocked 9 days)' when a board's last good read is older than
    MAX_AGE_DAYS, so a chronic block stands out from a one-run blip."""
    last = ((health or {}).get(name) or {}).get("ok_at")
    if not last:
        return " (never read yet)" if health is not None else ""
    today = datetime.fromisoformat(today).date() if today else datetime.now(timezone.utc).date()
    gap = (today - datetime.fromisoformat(last).date()).days
    return f" (blocked {gap} days)" if gap > MAX_AGE_DAYS else ""


def error_notes(results, health=None):
    """Email notes for boards that errored. Workday 429s collapse into one
    line: 36 "Couldn't check" lines for a single cause buried the digest.
    With `health`, chronically blocked boards show how long they've been
    down; their missed roles are caught up once they answer."""
    grouped = lambda row, err: (_workday_rate_limited(err) or _workday_challenged(err)
                                or isinstance(err, (WorkdayDeferred, WorkdayMaintenance))
                                or _other_challenged(err) or _icims_down(row, err))
    notes = [f"Couldn't check {row['company']} this run ({str(err)[:80]})."
             for row, _, err in results if err and not grouped(row, err)]
    down = [row["company"] for row, _, err in results if isinstance(err, WorkdayMaintenance)]
    if down:
        notes.append(f"Workday was down for maintenance (its \"currently unavailable\" page), so "
                     f"these wait for the next run and catch-up reads what they posted "
                     f"meanwhile ({len(down)}): {', '.join(down)}.")
    icims = [row["company"] + _days_down(row["company"], health)
             for row, _, err in results if err and _icims_down(row, err)]
    if icims:
        notes.append(f"iCIMS-hosted boards didn't answer — iCIMS took its systems offline on "
                     f"2026-12-17 after a security incident (GitHub's careers page says so); "
                     f"they're caught up automatically when it's back ({len(icims)}): "
                     f"{', '.join(icims)}.")
    cf = [row["company"] + _days_down(row["company"], health)
          for row, _, err in results if err and _other_challenged(err)]
    if cf:
        notes.append(f"A Cloudflare bot check refused these (not Workday; e.g. Rippling's job "
                     f"boards since 2026-12) — refused even with every browser fingerprint; caught "
                     f"up once they answer ({len(cf)}): {', '.join(cf)}.")
    checked = [row["company"] + _days_down(row["company"], health)
               for row, _, err in results if err and _workday_challenged(err)]
    if checked:
        notes.append(f"Workday's Cloudflare bot check refused these even with a browser fingerprint "
                     f"— not a rate limit; every role they posted meanwhile is read "
                     f"once they answer again ({len(checked)}): {', '.join(checked)}.")
    later = [row["company"] for row, _, err in results if isinstance(err, WorkdayDeferred)]
    if later:
        notes.append(f"Workday boards not reached this run — they go first next run "
                     f"({len(later)}): {', '.join(later)}.")
    limited = [row["company"] for row, _, err in results if err and _workday_rate_limited(err)]
    if limited:
        notes.append(f"Workday rate-limited these even after a retry ({len(limited)}): "
                     f"{', '.join(limited)}.")
    return notes


def load_companies():
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _match_record(row, j):
    """The digest entry for a matching posting (j["region"] set by matches())."""
    company = row["company"]
    key = company.strip().lower()
    via = REFERRAL_GROUP.get(key)
    referral = key in STRONG_REFERRALS or via is not None
    network = key in REFERRAL_NETWORK
    pay = (row.get("pay_tier") or "").strip().lower()
    why = explain_match(j)
    step_up = step_up_reason(row.get("tier", ""), pay, j["title"], j["region"], why)
    if j.get("via"):                     # government portal: say why it's open to you
        step_up = j["via"] + step_up[step_up.find(";"):] if ";" in step_up else j["via"]
    score = score_breakdown(j, row, j["region"])
    return {
        "company": j.get("employer") or company, "title": j["title"],
        "location": j["location"], "url": j["url"], "region": j["region"],
        "fit": score["total"], "score": score, "geo_tier": score["geo_tier"],
        "comp": score["comp"], "flags": score["flags"],
        "age": age_days(j), "posted": str(j.get("posted") or ""), "referral": referral,
        "referral_via": via, "network": network, "why": why, "step_up": step_up,
        "source": company, "tier": row.get("tier", ""), "pay_tier": pay, "job_id": str(j.get("id")),
        "description": j.get("description") or "",
    }


EXPORT_PATH = HERE / "matches_export.json"      # gitignored; CI uploads it as an artifact


def export_record(m):
    """A queue entry for apply_kit.py: everything needed to triage, tailor and
    apply without re-fetching (full JD text included)."""
    uid = hashlib.sha1(f"{m['source']}:{m['job_id']}".encode()).hexdigest()[:12]
    keep = ("company", "title", "location", "url", "region", "geo_tier", "fit", "comp", "flags",
            "age", "posted", "referral", "network", "source", "tier", "pay_tier", "job_id", "description",
            "locations", "count")
    return {"uid": uid, **{k: m.get(k) for k in keep}, "parts": m["score"]["parts"],
            "ai": m["score"]["ai"], "stack": m["score"]["stack"], "skills": m["why"]["skills"],
            "level": m["why"]["level"], "years": m["why"]["years"],
            "found_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def write_export(items, stats=None, path=None, below=None):
    """`below`: roles that passed every rule but scored under the cutoff —
    kept in the artifact so they can be looked at, never emailed or marked seen."""
    path = Path(path or EXPORT_PATH)
    below = sorted(below or [], key=lambda m: -m["fit"])
    path.write_text(json.dumps({"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "funnel": dict(stats or {}), "min_match": MATCH_MIN,
                                "jobs": [export_record(m) for m in items],
                                "below_cutoff": [export_record(m) for m in below]},
                               indent=1, ensure_ascii=False),
                    encoding="utf-8")
    print(f"Wrote {len(items)} matches to {path.name}" + (f" (+{len(below)} below the cutoff)." if below else "."))


def main():
    companies = load_companies()
    seen = load_seen()
    new_matches, below = [], []

    # Boards are independent hosts, so fetch them concurrently — sequential
    # took ~10 min once the self-hosted boards (Microsoft pages 10 at a time)
    # joined. Results are still processed in CSV order. A company is "known"
    # once it has been checked under the current CHECKED_MARK; bumping the mark
    # re-backfills every board once (done when the matching rules changed).
    known = {k.rsplit(":", 1)[0] for k in seen if k.endswith(":" + CHECKED_MARK)}
    known -= {c for c in RECHECK if f"{c}:{RECHECK_MARK}" not in seen}
    health = load_health()
    load_workday_blocked(companies, health)
    # read before check_health() moves ok_at to today
    catchup = catchup_windows(companies, known, health)
    results = fetch_all(companies, known, health, catchup)
    # A source that errors is named in the email, so a broken fetcher is
    # noticed instead of silently shrinking the digest.
    notes = error_notes(results, health)
    notes += check_health(results, health)
    mark_workday_blocked(results, health)
    notes += catchup_note(results, catchup)
    notes += RUN_NOTES
    for n in notes:
        print(f"NOTE: {n}", flush=True)

    stats = collections.Counter()
    stats.update(ingested=sum(len(jobs) for _, jobs, _ in results))
    stats.update(matched=0, below_cutoff=0, duplicates=0)
    for row, jobs, err in results:
        boilerplate = boilerplate_terms(jobs)
        window = catchup.get(row["company"]) if row["company"] in known else BACKFILL_DAYS
        pay = (row.get("pay_tier") or "").strip().lower()
        if not err:
            seen.add(f"{row['company']}:{CHECKED_MARK}")
            if row["company"] in RECHECK:
                seen.add(f"{row['company']}:{RECHECK_MARK}")
        for j in jobs:
            if "via" in j and portal_skip(j):
                continue
            if not matches(j, boilerplate, window, pay):
                continue
            key = f"{row['company']}:{j['id']}"
            if key in seen:
                continue
            seen.add(key)
            # A role alerted from LinkedIn while its Workday board was blocked
            # comes back through that board's catch-up: alert it once.
            tkey = _title_key(j.get("employer") or row["company"], j["title"])
            if j.get("via") == LINKEDIN_BLOCKED_VIA:
                seen.add(tkey)
            elif _is_workday(row) and tkey in seen:
                continue
            rec = _match_record(row, j)
            stats["matched"] += 1
            if below_cutoff(rec["score"]):
                stats["below_cutoff"] += 1
                seen.discard(key)        # re-judged next run: a rule change may lift it
                below.append(rec)        # in the artifact only, to see what just missed
                continue
            # Cross-source dedup (owner, 2027-01-01): the same role reposted
            # under a new id, or listed on a portal and the company's board.
            fp = job_fingerprint(rec["company"], rec["title"], rec["location"])
            curl = canonical_url(rec["url"])
            if fp in seen or (curl and curl in seen):
                stats["duplicates"] += 1
                continue
            seen.update(k for k in (fp, curl) if k)
            new_matches.append(rec)

    stats["alerted"] = len(new_matches)
    print("FUNNEL: " + " → ".join(f"{k} {v}" for k, v in stats.items()), flush=True)
    write_export(_group_matches(new_matches), stats, below=below)
    send_email(new_matches, boards=len(companies), notes=notes)
    save_seen(seen)
    save_health(health)
    save_workday_cache()
    print(f"\nDone. {len(new_matches)} new, {len(seen)} tracked total.")


def _title_key(company, title):
    return f"title:{_norm_company(company)[:12]}:{_norm_company(title)}"


def dry_run(cache=None, samples=10):
    """Everything main() does except state: no seen_jobs / source_health
    writes, no email. Judges every open posting (as on a first check, so
    seen_jobs is ignored), prints the ranked digest, a count of rejection
    reasons and sample rejections. `cache` saves the fetched postings to a
    JSON file — or reuses it — so a rule change can be diffed without
    re-fetching 500 boards."""
    companies = load_companies()
    load_workday_blocked(companies, load_health())   # read only
    saved = {}
    if cache and Path(cache).exists():
        saved = {c: (jobs, err) for c, jobs, err in json.loads(Path(cache).read_text())}
        print(f"Loaded {sum(len(j) for j, _ in saved.values())} postings from {cache}.")
    todo = [r for r in companies if r["company"] not in saved]      # rows added since
    save = lambda: cache and Path(cache).write_text(
        json.dumps([(c, j, e) for c, (j, e) in saved.items()]))
    with ThreadPoolExecutor(FETCH_WORKERS) as pool:
        for n, (row, jobs, err) in enumerate(pool.map(lambda r: _fetch_row(r, True), todo), 1):
            saved[row["company"]] = (jobs, str(err) if err else None)
            if n % 50 == 0:
                save()                      # a crash late in a sweep keeps what it has
    if todo and save():
        print(f"Saved postings to {cache}.")
    results = [(r, *saved[r["company"]]) for r in companies]
    found, rejected = [], []
    for row, jobs, err in results:
        boilerplate = boilerplate_terms(jobs)
        pay = (row.get("pay_tier") or "").strip().lower()
        for j in jobs:
            j = dict(j)
            if "via" in j and portal_skip(j):
                continue
            why = reject_reason(j, boilerplate, BACKFILL_DAYS, pay)
            if why is None:
                rec = _match_record(row, j)
                if below_cutoff(rec["score"]):
                    why = (f"Priority 3 below {P3_MIN}% match" if rec["score"]["geo_tier"] == 3
                           and rec["fit"] >= MATCH_MIN else f"match score below {MATCH_MIN}%")
                else:
                    found.append(rec)
            if why is not None:
                rejected.append((row["company"], j, why))
    # cross-source dedup, as main() does against seen_jobs
    fps, deduped = set(), []
    for m in sorted(found, key=lambda m: -m["fit"]):
        k = {job_fingerprint(m["company"], m["title"], m["location"]), canonical_url(m["url"])} - {""}
        if not (k & fps):
            deduped.append(m)
        fps |= k
    ingested = sum(len(j) for _, j, _ in results)
    funnel = {"ingested": ingested, "matched_rules": len(found) + sum(
        1 for *_, w in rejected if "match" in w and ("below" in w)),
        "below_cutoff": sum(1 for *_, w in rejected if "below" in w and "match" in w),
        "india_below_40lpa": sum(1 for *_, w in rejected if "below ₹" in w),
        "duplicates": len(found) - len(deduped), "shortlisted": len(deduped)}
    found = deduped
    items = ranked_matches(found)
    print("FUNNEL: " + " → ".join(f"{k} {v}" for k, v in funnel.items()))
    write_export(_group_matches(found), funnel)
    print(render_text(items[:samples * 3]))
    save_workday_cache()
    page, _ = render_html(items, len(companies))
    (HERE / "digest_preview.html").write_text(page, encoding="utf-8")
    titled = [r for r in rejected if _role_title(r[1]["title"])]
    print(f"\n{len(items)} matches (from {len(found)} postings) across "
          f"{len({m['company'] for m in items})} companies; {len(rejected)} postings rejected, "
          f"{len(titled)} of them with a searched title. Reasons for those:")
    for why, n in collections.Counter(w for _, _, w in titled).most_common():
        print(f"  {n:6d}  {why}")
    errors = [(r["company"], e) for r, _, e in results if e]
    if errors:
        print(f"\n{len(errors)} sources errored: " + "; ".join(f"{c} ({e[:60]})" for c, e in errors))
    return items, rejected


if __name__ == "__main__":
    if "--dump-skills" in sys.argv:
        sys.exit(dump_skills())
    if "--gh-boards" in sys.argv:
        sys.exit(refresh_greenhouse_boards())
    arg = lambda flag: sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else None
    if "--dry-run" in sys.argv:
        dry_run(arg("--cache"), int(arg("--samples") or 10))
        sys.exit(0)
    sys.exit(main())
