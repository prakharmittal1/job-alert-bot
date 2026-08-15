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

import csv
import json
import os
import re
import smtplib
import ssl
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlparse

import requests

HERE = Path(__file__).parent

# --------------------------------------------------------------------------- #
# CONFIG
# --------------------------------------------------------------------------- #

CSV_PATH = HERE / "career-pages.csv"
SEEN_PATH = HERE / "seen_jobs.json"

# Point this at your actual resume (.pdf, .txt, or .md). Skills are extracted
# from it automatically, so matching stays in sync when you update the resume.
RESUME_FOR_SKILLS = HERE / "resumes" / "prakhar_india.pdf"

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
]
ROLE_EXCLUDE = [
    "intern", "manager", "director", "recruiter",
    # principal/distinguished sit above the 3-7 year band you're targeting
    "principal", "distinguished", "fellow", "head of", "vp ", "architect",
    # explicitly unwanted: staff is above the band, backend/associate off-profile.
    # NOTE: "staff" also removes "staff software engineer" from ROLE_KEYWORDS'
    # reach, and drops "Member of Technical Staff" (Perplexity/OpenAI phrasing).
    "staff", "backend", "back end", "back-end", "associate",
    "sales", "marketing", "support", "qa ", "sdet", "data entry",
    "android", "ios engineer", "embedded",
    # below your level (5+ yrs) — keeps new-grad/entry pipelines out of the digest
    "new grad", "new graduate", "university grad", "campus", "apprentice",
    "trainee", "junior", "entry level", "entry-level", "graduate program",
    "data annotation",
]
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
]}
SUPPORTING_TERMS = {    # true but not differentiating — mild credit only
    "apollo": 2, "node": 2, "node.js": 2, "jest": 1,
    "storybook": 1, "playwright": 1, "cypress": 1, "vite": 1, "webpack": 1,
    "i18n": 1, "seo": 1, "mcp": 2, "rag": 1, "llm": 1, "agentic": 1,
}
TITLE_WEIGHT = 3        # a term in the title counts far more than in the body
# NOTE: fit_score no longer gates anything — a ROLE_KEYWORDS title always wins
# through. It exists purely to ORDER the digest, best match first. If volume
# ever gets uncomfortable, reinstating a floor here is the cleanest lever.

# Specialisations you would not realistically win — these outrank a generic
# "Software Engineer" title match, so they are rejected outright.
SPECIALISATION_EXCLUDE = [
    "machine learning", " ml ", "ml engineer", "deep learning", "nlp",
    "data engineer", "data scientist", "data platform", "analytics engineer",
    "security engineer", "security software", "cryptograph", "malware",
    "infrastructure", "site reliability", " sre", "devops", "platform engineer",
    "network", "kernel", "compiler", "database", "distributed systems",
    "storage", "gpu", "hpc", "hardware", "firmware", "robotics",
    "blockchain", "solidity", "protocol engineer", "quantitative",
    "systems engineer", "cloud engineer", "observability engineer",
]

# --- Freshness ------------------------------------------------------------- #
# Only alert on recently-posted roles; anything older has usually moved on.
# Every ATS here exposes a real posted date (verified 100% coverage), so this is
# reliable. Set to 3 so each run only surfaces genuinely brand-new postings —
# note this is much narrower than the 6h schedule needs, so most runs send
# nothing. Raise to 7/14/45 if the digest feels too quiet.
MAX_AGE_DAYS = 3

# --- Experience band ------------------------------------------------------- #
# 3-7 years is the *ideal* overlap, not a hard requirement: a role that overlaps
# earns EXP_BONUS toward its fit score and ranks higher, but one that doesn't is
# still shown. Only a clearly out-of-reach ask (EXP_HARD_MAX+) is rejected, and
# roles that state no range at all are always kept.
EXP_MIN_YEARS = 3
EXP_MAX_YEARS = 7
EXP_BONUS = 6           # same as one core term — a real signal, not decisive
# Anything asking for MORE than EXP_MAX_YEARS is rejected outright: an "8+ years"
# post is a no. Roles stating no range at all are still kept.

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

LOCATION_KEYWORDS = [
    "india", "delhi", "noida", "gurgaon", "gurugram", "bengaluru", "bangalore",
    "hyderabad", "mumbai", "pune", "netherlands", "amsterdam", "canada",
    "toronto", "waterloo", "ottawa", "vancouver", "montreal", "germany",
    "berlin", "munich", "ireland", "dublin", "sweden", "stockholm", "france",
    "paris", "united kingdom", "london",
    # Canadian provinces — boards often write "CA Remote Ontario"
    "ontario", "british columbia", "quebec", "alberta", "nova scotia",
    # rest of the EU/EEA + the umbrella term boards use for it
    "emea", "europe", "poland", "spain", "portugal", "estonia", "italy",
    "denmark", "copenhagen", "norway", "oslo", "finland", "helsinki",
    "belgium", "brussels", "austria", "vienna", "switzerland", "zurich",
    "czech", "prague", "romania", "bucharest", "lisbon", "madrid",
    "barcelona", "warsaw", "milan", "hamburg", "manchester", "edinburgh",
]
ALLOW_REMOTE = True

# Not authorised to work in the US, so a role tied to any of these is dead on
# arrival even when it says "Remote" — "Remote - USA" is still US-only.
# (Singapore/Dubai dropped from LOCATION_KEYWORDS for the same targeting reason;
# re-add them there if you ever want APAC/Middle East back.)
LOCATION_EXCLUDE = [
    "united states", "usa", "u.s.", "us-remote", "remote-us", "remote - us",
    "remote, us", "us remote", "america", "americas", "latam", "brazil",
    "mexico", "argentina", "colombia", "chile", "japan", "australia",
    "new zealand", "china", "korea", "philippines", "vietnam", "indonesia",
    "israel", "singapore", "dubai", "uae", "hong kong", "apac",
    # US states/cities that show up as bare location strings
    "california", "new york", "washington", "texas", "massachusetts",
    "illinois", "colorado", "georgia", "arizona", "oregon", "seattle",
    "san francisco", "sunnyvale", "mountain view", "palo alto", "austin",
    "chicago", "boston", "atlanta", "denver", "los angeles", "san jose",
    "bay area", "nyc", "remote us",
]

# Base skills (used if no resume file is found). The resume extends this set.
BASE_SKILLS = [
    "react", "next.js", "nextjs", "typescript", "javascript", "node",
    "graphql", "apollo", "frontend", "design system", "java", "docker",
    "kubernetes", "llm", "ai", "rag",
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
    "langchain", "vector", "embeddings", "openai", "anthropic", "mcp",
    "context engineering", "model routing", "prompt",
    # from the resume: languages/data, AI-eng, and web-platform terms
    "sql", "django", "pgvector", "sqlalchemy",
    "agentic", "rag pipeline", "llm application", "prompt engineering",
    "model context protocol", "ollama", "gemini",
    "core web vitals", "lcp", "inp", "seo", "i18n", "internationalization",
    "web vitals", "code splitting", "server components", "react testing library",
    "github actions", "splunk", "grafana", "observability",
    "graphql federation", "apollo client", "node.js",
]))

# Digest section order — India first, then Canada, then EU, rest last.
REGION_ORDER = ["india", "canada", "eu", "default"]

# Companies where you have a referral network. Matched against the CSV `company`
# column (case-insensitive), scored with REFERRAL_BONUS so they float to the top
# of their region section and are flagged with a star in the digest.
PRIORITY_COMPANIES = {
    "google", "workday", "apple", "microsoft", "broadcom",
    "nvidia", "uber", "nutanix", "coinbase",
}
REFERRAL_BONUS = 20     # decisive for ordering without hiding better-fit roles

RESUME_BY_REGION = {
    "india":   "resumes/prakhar_india.pdf",
    "canada":  "resumes/prakhar_us.pdf",
    "eu":      "resumes/prakhar_us.pdf",
    "default": "resumes/prakhar_us.pdf",
}

SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
EMAIL_TO  = os.getenv("EMAIL_TO", SMTP_USER)

REQUEST_TIMEOUT = 25
POLITE_DELAY = 0.4

# Paging caps. Workday is limited to 20 rows/request by the API, so a 2,000-role
# board like NVIDIA costs 100 round-trips — bound it. Boards return newest first,
# and MAX_AGE_DAYS is 3, so the tail is stale anyway.
WORKDAY_MAX_POSTINGS = 600
SMARTRECRUITERS_MAX_POSTINGS = 600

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

def _get(url, **kw):
    r = requests.get(url, headers=UA, timeout=REQUEST_TIMEOUT, **kw)
    r.raise_for_status()
    return r


def _post(url, payload):
    r = requests.post(url, headers={**UA, "Content-Type": "application/json"},
                      json=payload, timeout=REQUEST_TIMEOUT)
    r.raise_for_status()
    return r


def _strip_html(s):
    return re.sub(r"<[^>]+>", " ", s or "").replace("&amp;", "&").strip()


def fetch_greenhouse(token):
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true").json()
    return [{
        "id": str(j.get("id")), "title": j.get("title", ""),
        "location": (j.get("location") or {}).get("name", ""),
        "url": j.get("absolute_url", ""),
        "description": _strip_html(j.get("content", "")),
        "posted": j.get("first_published") or j.get("updated_at"),
    } for j in data.get("jobs", [])]


def fetch_lever(token):
    data = _get(f"https://api.lever.co/v0/postings/{token}?mode=json").json()
    return [{
        "id": str(j.get("id")), "title": j.get("text", ""),
        "location": (j.get("categories") or {}).get("location", ""),
        "url": j.get("hostedUrl", ""),
        "description": _strip_html(j.get("descriptionPlain") or j.get("description", "")),
        "posted": j.get("createdAt"),
    } for j in data]


def fetch_ashby(token):
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true").json()
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        out.append({
            "id": str(j.get("id")), "title": j.get("title", ""),
            "location": j.get("location", "") or j.get("locationName", ""),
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
                "location": f"{loc.get('city','')} {loc.get('country','')}".strip(),
                "url": f"https://jobs.smartrecruiters.com/{token}/{j.get('id')}",
                "description": "",
                "posted": j.get("releasedDate"),
            })
        offset += 100
        if len(page) < 100 or offset >= data.get("totalFound", 0):
            break
        time.sleep(0.2)
    return out


def fetch_workable(token):
    data = _get(f"https://apply.workable.com/api/v1/widget/accounts/{token}?details=true").json()
    return [{
        "id": str(j.get("shortcode")), "title": j.get("title", ""),
        "location": (j.get("location") or {}).get("location_str", ""),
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


def fetch_workday(host, site):
    """Workday's cxs API reports `total` on the FIRST page only.

    Every later page returns total=0, so reading it each time made the loop
    break at offset 40 and silently truncate every Workday board (NVIDIA has
    2,000 postings, we were seeing 40). Capture it once. limit is capped at 20
    by the API — 50 and 100 both 400.
    """
    tenant = host.split(".")[0]
    api = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    out, offset, total = [], 0, None
    while True:
        data = _post(api, {"limit": 20, "offset": offset,
                           "searchText": "", "appliedFacets": {}}).json()
        posts = data.get("jobPostings", [])
        if total is None:
            total = data.get("total") or 0
        for j in posts:
            ext = j.get("externalPath", "")
            out.append({
                "id": str(j.get("bulletFields", [j.get("title")])[0] or ext),
                "title": j.get("title", ""),
                "location": j.get("locationsText", ""),
                "url": f"https://{host}/en-US/{site}{ext}",
                "description": "",
                "posted": j.get("postedOn") or j.get("startDate"),
            })
        offset += 20
        if not posts or offset >= min(total, WORKDAY_MAX_POSTINGS):
            break
        time.sleep(0.2)
    return out


def fetch_amazon(_token=None):
    out, offset = [], 0
    while offset < 400:  # cap
        params = {"result_limit": 100, "offset": offset, "sort": "recent",
                  "category[]": "software-development"}
        data = _get("https://www.amazon.jobs/en/search.json", params=params).json()
        for j in data.get("jobs", []):
            out.append({
                "id": str(j.get("id_icims") or j.get("id")),
                "title": j.get("title", ""),
                "location": j.get("normalized_location", "")
                            or j.get("location", ""),
                "url": "https://www.amazon.jobs" + j.get("job_path", ""),
                "description": _strip_html(j.get("description_short", "")),
                "posted": j.get("posted_date") or j.get("updated_time"),
            })
        if len(data.get("jobs", [])) < 100:
            break
        offset += 100
        time.sleep(0.3)
    return out


def fetch_atlassian(_token=None):
    # Atlassian fronts its iCIMS board with a public JSON listing endpoint.
    data = _get("https://www.atlassian.com/endpoint/careers/listings").json()
    out = []
    for j in data:
        portal = j.get("portalJobPost") or {}
        desc = " ".join(filter(None, (j.get("overview"), j.get("responsibilities"),
                                      j.get("qualifications"))))
        out.append({
            "id": str(j.get("id") or portal.get("id")),
            "title": j.get("title", ""),
            "location": ", ".join(j.get("locations") or []),
            "url": j.get("applyUrl") or portal.get("portalUrl", ""),
            "description": _strip_html(desc),
            "posted": portal.get("updatedDate"),
        })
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


ATS_FETCHERS = {
    "greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters, "workable": fetch_workable,
    "personio": fetch_personio,
}
CUSTOM_FETCHERS = {"amazon": fetch_amazon, "atlassian": fetch_atlassian,
                   "nutanix": fetch_nutanix, "netflix": fetch_netflix}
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
        return ATS_FETCHERS[ats](token)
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


def fit_score(job):
    """How much does this role look like Prakhar's profile? Higher is better.

    Title hits count TITLE_WEIGHT times a body hit, so "Senior Frontend Engineer"
    beats a backend role that merely name-drops React in a tech-stack list.
    """
    title = job["title"].lower()
    desc = (job["description"] or "").lower()
    score = 0
    for term, weight in {**CORE_TERMS, **SUPPORTING_TERMS}.items():
        pat = _TERM_PATTERNS[term]
        if pat.search(title):
            score += weight * TITLE_WEIGHT
        elif pat.search(desc):
            score += weight
    # Resume-skill overlap is mild ranking credit; it stopped being a gate when
    # a role-keyword title became decisive.
    score += _skill_score(f"{title} {desc}")
    if desc and experience_overlaps(desc):
        score += EXP_BONUS
    return score


def years_required(text):
    """Every minimum year-count the post states, e.g. {3, 8} for '3-5 or 8+'."""
    mins = set()
    for m in re.finditer(
            r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(\d{1,2})?\s*\+?\s*"
            r"(?:or\s+more\s+)?year", text.lower()):
        lo = int(m.group(1))
        if 0 < lo <= 25:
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
    return min(mins) > EXP_MAX_YEARS


def blocks_sponsorship(text):
    t = re.sub(r"\s+", " ", (text or "").lower())
    return any(p.search(t) for p in NO_SPONSORSHIP_RE)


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
    s = s.replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d %I:%M %p", "%Y-%m-%d", "%B %d, %Y", "%d %b %Y"):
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


def is_fresh(job):
    age = age_days(job)
    return True if age is None else age <= MAX_AGE_DAYS


def matches(job):
    title, desc = job["title"], job["description"]
    blob = f"{title} {desc}"
    loc = job["location"].lower()

    if not _has_any(title, ROLE_KEYWORDS):
        return False
    if _has_any(title, ROLE_EXCLUDE):
        return False
    if _has_any(f" {title} ", SPECIALISATION_EXCLUDE):
        return False
    if REQUIRE_SENIORITY and not _has_any(blob, SENIORITY_HINTS):
        return False
    if not is_fresh(job):
        return False
    if desc and experience_out_of_reach(desc):
        return False
    if desc and blocks_sponsorship(desc):
        return False

    # A named target location always wins — "Remote - USA or Canada" is a real
    # Canada lead, so an allowed keyword beats the US exclusion on the same string.
    if _has_any(loc, LOCATION_KEYWORDS):
        pass
    elif _has_any(loc, LOCATION_EXCLUDE):
        return False
    elif ALLOW_REMOTE and ("remote" in loc or job["location"] == ""):
        # Unqualified remote. Some boards (Hugging Face) leave `location` empty
        # and put the region in the title — "... Xet Storage - US Remote" — so
        # re-check there before accepting, allowed keywords still winning.
        loc_blob = f"{loc} {title.lower()}"
        if (_has_any(loc_blob, LOCATION_EXCLUDE)
                and not _has_any(loc_blob, LOCATION_KEYWORDS)):
            return False
    else:
        return False

    # A role-keyword title is decisive — nothing below this point rejects.
    # fit_score() only decides ORDER in the digest from here on.
    return True


def region_for(location):
    loc = location.lower()
    if _has_any(loc, ["india", "delhi", "noida", "gurgaon", "gurugram",
                      "bengaluru", "bangalore", "hyderabad", "mumbai", "pune"]):
        return "india"
    if _has_any(loc, ["canada", "toronto", "waterloo", "ottawa", "vancouver",
                      "montreal", "ontario", "british columbia", "quebec",
                      "alberta", "nova scotia"]):
        return "canada"
    if _has_any(loc, ["netherlands", "amsterdam", "germany", "berlin", "munich",
                      "ireland", "dublin", "sweden", "stockholm", "france",
                      "paris", "united kingdom", "london", "emea", "europe",
                      "poland", "warsaw", "spain", "madrid", "barcelona",
                      "portugal", "lisbon", "estonia", "italy", "milan",
                      "denmark", "copenhagen", "norway", "oslo", "finland",
                      "helsinki", "belgium", "brussels", "austria", "vienna",
                      "switzerland", "zurich", "czech", "prague", "romania",
                      "bucharest", "hamburg", "manchester", "edinburgh"]):
        return "eu"
    return "default"


# --------------------------------------------------------------------------- #
# State + email
# --------------------------------------------------------------------------- #

def load_seen():
    return set(json.loads(SEEN_PATH.read_text())) if SEEN_PATH.exists() else set()


def save_seen(seen):
    SEEN_PATH.write_text(json.dumps(sorted(seen)))


def send_email(new_matches):
    if not new_matches:
        print("No new matches — no email sent.")
        return

    by_region = {}
    for m in new_matches:
        by_region.setdefault(m["region"], []).append(m)

    lines = [f"{len(new_matches)} new matching role(s):\n"]

    def _rank(item):
        region = item[0]
        return (REGION_ORDER.index(region) if region in REGION_ORDER
                else len(REGION_ORDER), region)

    for region, items in sorted(by_region.items(), key=_rank):
        # Name the resume even when we can't attach it — CI has no resumes/ dir.
        rel = RESUME_BY_REGION.get(region, RESUME_BY_REGION["default"])
        lines.append(f"=== {region.upper()} ({len(items)}) — use {Path(rel).name} ===")
        # Best profile fit first, so the top of each section is worth your time.
        for m in sorted(items, key=lambda x: -x["fit"]):
            age = "new" if m["age"] is None else f"{m['age']}d ago"
            star = " ★ REFERRAL" if m.get("referral") else ""
            lines.append(f"- [fit {m['fit']}]{star} {m['company']}: {m['title']}")
            lines.append(f"  {m['location']} · {age}")
            lines.append(f"  {m['url']}")
        lines.append("")
    body = "\n".join(lines)

    if not (SMTP_USER and SMTP_PASS):
        print("SMTP not configured — digest below:\n")
        print(body)
        return

    msg = EmailMessage()
    msg["Subject"] = f"[Job alerts] {len(new_matches)} new match(es)"
    msg["From"], msg["To"] = SMTP_USER, EMAIL_TO
    msg.set_content(body)

    for region in {m["region"] for m in new_matches}:
        rel = RESUME_BY_REGION.get(region, RESUME_BY_REGION["default"])
        p = HERE / rel
        if p.exists():
            msg.add_attachment(p.read_bytes(), maintype="application",
                               subtype="pdf", filename=p.name)

    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT,
                          context=ssl.create_default_context()) as s:
        s.login(SMTP_USER, SMTP_PASS)
        s.send_message(msg)
    print(f"Emailed {len(new_matches)} match(es) to {EMAIL_TO}.")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main():
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        companies = list(csv.DictReader(f))

    seen = load_seen()
    new_matches = []

    for row in companies:
        company = row["company"]
        print(f"Checking {company} [{row.get('ats')}:{row.get('token')}] ...")
        try:
            jobs = fetch_for_row(row)
        except Exception as e:
            print(f"  error: {e}")
            jobs = []

        for j in jobs:
            if not matches(j):
                continue
            key = f"{company}:{j['id']}"
            if key in seen:
                continue
            seen.add(key)
            referral = company.strip().lower() in PRIORITY_COMPANIES
            new_matches.append({
                "company": company, "title": j["title"],
                "location": j["location"], "url": j["url"],
                "region": region_for(j["location"]),
                "fit": fit_score(j) + (REFERRAL_BONUS if referral else 0),
                "age": age_days(j), "referral": referral,
            })
        time.sleep(POLITE_DELAY)

    send_email(new_matches)
    save_seen(seen)
    print(f"\nDone. {len(new_matches)} new, {len(seen)} tracked total.")


if __name__ == "__main__":
    if "--dump-skills" in sys.argv:
        sys.exit(dump_skills())
    sys.exit(main())
