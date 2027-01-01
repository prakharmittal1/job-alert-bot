#!/usr/bin/env python3
"""Apply kit: the local review queue, application packets, tailored-resume
rendering and lifecycle tracker for the job bot's >=50% matches.

Human in the loop: nothing here submits an application or contacts anyone.
Tailored wording is written by Claude Code on request (`/tailor <uid>`); this
tool prepares the inputs (JD analysis + ranked real evidence) and renders and
checks the output. Everything it writes is personal and gitignored
(outputs/, profile/, tracker.json).

  python apply_kit.py sync [--ci 4] [--file matches_export.json]
  python apply_kit.py queue [--all] [--status Applied] [--limit 40]
  python apply_kit.py show <uid>
  python apply_kit.py packet <uid>          # folder + jd.md + brief.md + packet.md
  python apply_kit.py render <uid|dir>      # resume.md -> resume.html + resume.pdf, ATS check
  python apply_kit.py status <uid> <New|Shortlisted|Applied|Interviewing|Rejected|Archived> [--note ".."] [--force]
  python apply_kit.py dashboard             # outputs/dashboard.html
"""
import argparse
import contextlib
import html
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).parent
TRACKER = HERE / "tracker.json"
OUT = HERE / "outputs"
PROFILE = HERE / "profile"
EVIDENCE = PROFILE / "evidence.json"
STATUSES = ["New", "Shortlisted", "Applied", "Interviewing", "Rejected", "Archived"]
ACTIVE = {"Applied", "Interviewing"}
CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    import job_alert_bot as bot       # quiet: it prints its skill load, pypdf warns


# --------------------------------------------------------------------------- #
# Tracker
# --------------------------------------------------------------------------- #

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_tracker():
    try:
        return json.loads(TRACKER.read_text())
    except (OSError, ValueError):
        return {}


def save_tracker(t):
    TRACKER.write_text(json.dumps(t, indent=1, ensure_ascii=False))


def find(t, key):
    hits = [u for u in t if u.startswith(key)]
    if len(hits) != 1:
        sys.exit(f"{'No' if not hits else 'Ambiguous'} job for '{key}'" + (f": {hits[:5]}" if hits else ""))
    return t[hits[0]]


def fingerprint(j):
    return bot.job_fingerprint(j["company"], j["title"], j["location"])


def _age(j):
    """Days since posted, recomputed so the queue's freshness isn't frozen at sync."""
    dt = bot._parse_date(j.get("posted"))
    if dt is None:
        return j.get("age")
    return max(0, (datetime.now(timezone.utc) - dt).days)


def sort_key(j):
    """Geo tier -> match % -> freshness (owner brief, 2027-01-01)."""
    a = _age(j)
    return (j.get("geo_tier", 3), -j.get("fit", 0), a if a is not None else 999)


def merge(t, jobs, origin):
    added = dup = updated = 0
    applied_fp = {fingerprint(x): u for u, x in t.items() if x.get("status") in ACTIVE}
    role_key = lambda x: (re.sub(r"\W+", "", x["company"].lower()), re.sub(r"\W+", "", x["title"].lower()),
                          x.get("region"))
    by_role = {role_key(x): u for u, x in t.items()}
    for j in jobs:
        if j.get("fit", 0) < bot.MATCH_MIN:
            continue
        # the same role grouped across cities may come back under another id
        uid = j["uid"] = by_role.get(role_key(j), j["uid"])
        if uid in t:
            keep = {k: t[uid][k] for k in ("status", "history", "packet_dir", "notes") if k in t[uid]}
            t[uid] = {**t[uid], **j, **keep}
            updated += 1
            continue
        rec = {**j, "status": "New", "history": [{"status": "New", "at": now(), "note": f"from {origin}"}]}
        other = applied_fp.get(fingerprint(j))
        if other:
            rec["status"] = "Archived"
            rec["history"].append({"status": "Archived", "at": now(), "note": f"same role as {other} (already applied)"})
            dup += 1
        t[uid] = rec
        added += 1
    return added, updated, dup


def cmd_sync(a):
    t = load_tracker()
    files = [Path(f) for f in a.file] if a.file else []
    tmp = None
    if a.ci:
        tmp = Path(tempfile.mkdtemp(prefix="matches-"))
        runs = json.loads(subprocess.run(
            ["gh", "run", "list", "-w", "job-alerts", "-L", str(a.ci), "--json", "databaseId,conclusion"],
            check=True, capture_output=True, text=True, cwd=HERE).stdout)
        for r in runs:
            rid = r["databaseId"]
            d = tmp / str(rid)
            p = subprocess.run(["gh", "run", "download", str(rid), "-n", f"matches-{rid}", "-D", str(d)],
                               capture_output=True, text=True, cwd=HERE)
            if p.returncode == 0 and (d / "matches_export.json").exists():
                files.append(d / "matches_export.json")
            else:
                print(f"  run {rid}: no matches artifact ({(p.stderr or '').strip()[:80]})")
    if not files and bot.EXPORT_PATH.exists():
        files = [bot.EXPORT_PATH]
    if not files:
        sys.exit("Nothing to sync: run the bot (or --dry-run) first, or pass --ci N.")
    for f in files:
        data = json.loads(f.read_text())
        added, updated, dup = merge(t, data.get("jobs", []), f"{f.name} ({data.get('generated', '?')})")
        print(f"{f}: +{added} new, {updated} refreshed, {dup} archived as already-applied duplicates. "
              f"Funnel: {data.get('funnel')}")
    save_tracker(t)
    print(f"Tracker: {len(t)} jobs — " + ", ".join(
        f"{s} {sum(1 for j in t.values() if j['status'] == s)}" for s in STATUSES))


def _row(j, n=None):
    age = _age(j)
    flags = "/".join(f[:5] for f in j.get("flags") or [])
    return (f"{'' if n is None else f'{n:>3}. '}{j['uid'][:8]}  P{j.get('geo_tier', 3)}  {j.get('fit', 0):>3}%  "
            f"{(j.get('comp') or {}).get('text', '')[:22]:<22}  {('?' if age is None else f'{age}d'):>4}  "
            f"{j['status'][:11]:<11}  {j['company'][:22]:<22}  {j['title'][:52]:<52}  "
            f"{bot._short_locations([j['location']], 1)[:28]}  {flags}")


def cmd_queue(a):
    t = load_tracker()
    want = set(a.status) if a.status else (set(STATUSES) if a.all else {"New", "Shortlisted"})
    jobs = sorted((j for j in t.values() if j["status"] in want), key=sort_key)
    print(f"{len(jobs)} jobs ({', '.join(sorted(want))}) — Geo tier → match % → freshness\n")
    for n, j in enumerate(jobs[:a.limit], 1):
        print(_row(j, n))
    if len(jobs) > a.limit:
        print(f"... {len(jobs) - a.limit} more (--limit)")


def cmd_show(a):
    j = find(load_tracker(), a.uid)
    print(f"{j['company']} — {j['title']}\n{j['location']}  ·  {j['url']}")
    print(f"P{j.get('geo_tier')} · match {j['fit']}% · {(j.get('comp') or {}).get('text')} · "
          f"posted {_age(j)}d ago · {', '.join(j.get('flags') or []) or 'no flags'} · status {j['status']}")
    print("Score parts: " + ", ".join(f"{k} {v}" for k, v in (j.get("parts") or {}).items()))
    print(f"Stack: {', '.join(j.get('stack') or []) or '-'} · AI: {', '.join(j.get('ai') or []) or '-'}")
    if j.get("packet_dir"):
        print(f"Packet: {j['packet_dir']}")
    for h in j.get("history", []):
        print(f"  {h['at']}  {h['status']}  {h.get('note', '')}")


def cmd_status(a):
    t = load_tracker()
    j = find(t, a.uid)
    status = next((s for s in STATUSES if s.lower() == a.status.lower()), None)
    if not status:
        sys.exit(f"Status must be one of {STATUSES}")
    if status == "Applied" and not a.force:
        fp = fingerprint(j)
        norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
        for u, x in t.items():
            if u != j["uid"] and x["status"] in ACTIVE and (
                    fingerprint(x) == fp or (norm(x["company"]) == norm(j["company"])
                                             and norm(x["title"]) == norm(j["title"]))):
                sys.exit(f"Blocked: already {x['status']} to the same role ({u[:8]} {x['company']} — "
                         f"{x['title']}, {x['location']}). Use --force if it is genuinely a different req.")
    j["status"] = status
    j.setdefault("history", []).append({"status": status, "at": now(), "note": a.note or ""})
    save_tracker(t)
    print(f"{j['uid'][:8]} {j['company']} — {j['title']}: {status}")


# --------------------------------------------------------------------------- #
# JD analysis + packet
# --------------------------------------------------------------------------- #

DOMAIN_VOCAB = ["payments", "fintech", "e-commerce", "ecommerce", "marketplace", "commerce", "checkout",
                "subscriptions", "growth", "experimentation", "a/b test", "personalization", "search",
                "recommendations", "developer tools", "developer experience", "devtools", "observability",
                "analytics", "dashboards", "data visualization", "design system", "accessibility",
                "internationalization", "i18n", "performance", "web vitals", "seo", "security", "identity",
                "authentication", "auth", "b2b", "saas", "enterprise", "consumer", "healthcare", "edtech",
                "travel", "logistics", "crypto", "trading", "real-time", "collaboration", "editor", "canvas",
                "video", "maps", "ads", "notifications", "chat", "voice", "agents", "copilot", "evals",
                "streaming", "llm", "rag", "multimodal", "platform", "micro-frontends", "monorepo", "graphql"]
ARCHETYPES = [
    ("AI Product / Applied AI", lambda t, ai, st: bot._has_token(t, bot.AI_TITLE_TERMS) or len(ai) >= 3),
    ("AI Full-Stack / Founding", lambda t, ai, st: bot._has_token(t, bot.FOUNDING_TITLE_TERMS)
     or (bot._has_token(t, ["full stack", "fullstack", "full-stack", "product engineer"]) and ai)),
    ("Senior / Staff Frontend", lambda t, ai, st: bot._has_token(t, bot.FRONTEND_ONLY_TITLE_TERMS)),
    ("Full-stack product", lambda t, ai, st: True),
]


def _slug(s, n=40):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:n].strip("-")


def load_evidence():
    if not EVIDENCE.exists():
        sys.exit(f"{EVIDENCE} missing — it is the master profile's evidence bank (see profile/master_profile_v2.md).")
    return json.loads(EVIDENCE.read_text())


def analyse(j, ev):
    """What the JD requires, what the profile can honestly show for it, and the
    real bullets ranked for this role."""
    desc = j.get("description") or ""
    d = bot._desc_text(desc)
    core = bot._core_text(bot._evidence_text(desc))
    required = sorted(bot.core_stack_hits(desc))
    anywhere = sorted(bot.core_stack_hits(desc, lenient=True))
    ai = bot.ai_app_signals(desc)
    vocab = {s for s in bot.SKILL_VOCAB if len(s) > 2}
    jd_skills = sorted(s for s in vocab if bot._token_re(s).search(d))
    # the profile is the resume skills plus everything in the master profile
    profile_text = json.dumps(ev).lower() + " " + (
        (PROFILE / "master_profile_v2.md").read_text(encoding="utf-8").lower()
        if (PROFILE / "master_profile_v2.md").exists() else "")
    in_profile = lambda s: s in bot.SKILLS or bot._token_re(s).search(profile_text) is not None
    have = sorted(s for s in jd_skills if in_profile(s))
    gap = sorted(s for s in jd_skills if not in_profile(s))
    domains = sorted({x for x in DOMAIN_VOCAB if bot._token_re(x).search(d)})
    years = sorted(bot.years_required(desc))
    t = j["title"].lower()
    archetype = next(name for name, test in ARCHETYPES if test(t, ai, anywhere))
    wanted = set(have) | set(domains) | {a.lower() for a in ai} | {s.lower() for s in anywhere}
    if ai:
        wanted |= {"ai", "llm", "agents"}

    def score(tags):
        return sum(2 if tag in wanted or bot._token_re(tag).search(d) else 0 for tag in tags)

    bullets = sorted(ev["bullets"], key=lambda b: -score(b["tags"]))
    ranked = [(b["id"], score(b["tags"]), b["text"]) for b in bullets]
    projects = [(p["id"], score(p["tags"]), p["name"]) for p in ev["projects"]]
    return {"required": required, "anywhere": anywhere, "ai": ai, "have": have, "gap": gap,
            "domains": domains, "years": years, "archetype": archetype, "ranked": ranked,
            "projects": projects, "core_excerpt": core[:1500]}


def packet_dir(j):
    if j.get("packet_dir") and (HERE / j["packet_dir"]).exists():
        return HERE / j["packet_dir"]
    date = datetime.now().strftime("%Y-%m-%d")
    return OUT / "resumes" / f"{_slug(j['company'], 30)}_{_slug(j['title'], 50)}_{date}"


def header(j):
    age = _age(j)
    return (f"**{j['company']} — {j['title']}**  \n"
            f"Apply / JD: {j['url']}  \n"
            f"Geo tier: P{j.get('geo_tier')} ({bot.REGION_LABELS.get(j.get('region'), j.get('region'))}) · "
            f"Match: {j['fit']}% · Comp: {(j.get('comp') or {}).get('text')} · "
            f"Posted: {'unknown' if age is None else f'{age} days ago'} · "
            f"Flags: {', '.join(j.get('flags') or []) or 'none stated'}  \n"
            f"Location: {j['location']}")


ASIA_REGIONS = {"india", "apac"}


def contact_for(j, ev):
    """Owner 2027-01-02: India/Asia roles use the Noida block, all others the
    non-Asia one (profile/evidence.json `contacts`)."""
    c = ev.get("contacts") or {}
    return c.get("asia" if j.get("region") in ASIA_REGIONS else "other") or {"resume_line": ev.get("contact", "")}


def logistics_for(j, ev):
    lg, r = ev.get("logistics") or {}, j.get("region") or "default"
    pick = lambda d: (d or {}).get(r) or (d or {}).get("default") or "fill in"
    return {"comp": pick(lg.get("comp_target")), "auth": pick(lg.get("work_auth")),
            "notice": lg.get("notice") or "fill in", "citizenship": lg.get("citizenship", "")}


def cmd_packet(a):
    t = load_tracker()
    j = find(t, a.uid)
    ev = load_evidence()
    an = analyse(j, ev)
    d = packet_dir(j)
    d.mkdir(parents=True, exist_ok=True)
    (d / "jd.md").write_text(f"# {j['company']} — {j['title']}\n\n{header(j)}\n\n---\n\n{j.get('description') or ''}\n",
                             encoding="utf-8")
    parts = ", ".join(f"{k} {v}" for k, v in (j.get("parts") or {}).items())
    brief = [f"# Tailoring brief — {j['company']} — {j['title']}", "", header(j), "",
             f"**Score parts:** {parts}", f"**Archetype:** {an['archetype']} (see master_profile_v2.md §4)", "",
             "## What the JD requires", f"- Required frontend stack: {', '.join(an['required']) or '—'}",
             f"- Stack anywhere in the post: {', '.join(an['anywhere']) or '—'}",
             f"- AI product signals: {', '.join(an['ai']) or '—'}",
             f"- Years asked: {', '.join(map(str, an['years'])) or 'not stated'}",
             f"- Domain terms: {', '.join(an['domains']) or '—'}", "",
             "## Profile match", f"- In JD and in profile (use these words): {', '.join(an['have']) or '—'}",
             f"- In JD, NOT in profile (never claim; address honestly if required): {', '.join(an['gap']) or '—'}", "",
             "## Use for this application (profile/evidence.json)",
             f"- Resume contact line: {contact_for(j, ev).get('resume_line')}",
             f"- Form address / phone: {contact_for(j, ev).get('address', '—')} · {contact_for(j, ev).get('phone', '—')}",
             f"- Pay target: {logistics_for(j, ev)['comp']} · Work authorisation: {logistics_for(j, ev)['auth']}",
             f"- Notice: {logistics_for(j, ev)['notice']}", "",
             "## Evidence ranked for this role (ids from profile/evidence.json)"]
    brief += [f"{n}. [{bid}] (fit {s}) {text}" for n, (bid, s, text) in enumerate(an["ranked"], 1)]
    brief += ["", "Projects: " + "; ".join(f"[{pid}] {name} (fit {s})" for pid, s, name in an["projects"]), "",
              "## Core JD text (required part, nice-to-haves removed)", "", an["core_excerpt"], ""]
    (d / "brief.md").write_text("\n".join(brief), encoding="utf-8")
    pk = d / "packet.md"
    if not pk.exists():
        pk.write_text("\n".join([
            f"# Application packet — {j['company']} — {j['title']}", "", header(j), "",
            f"Resume: `{(d / 'resume.pdf').relative_to(HERE)}` (ATS PDF) · source `resume.md` · "
            f"what changed: `tailoring_diff.md`", "",
            "> Drafts for you to review. Nothing is sent or submitted for you.", "",
            "## Why this company?", "_To be written with `/tailor " + j["uid"][:8] + "` in Claude Code._", "",
            "## Describe a complex AI / frontend system you architected", "_—_", "",
            "## Application form details",
            f"- Address: {contact_for(j, ev).get('address', '—')}", f"- Phone: {contact_for(j, ev).get('phone', '—')}", "",
            "## Compensation expectations", f"{logistics_for(j, ev)['comp']} (check the posted range first)", "",
            "## Location / relocation / work authorisation", f"{logistics_for(j, ev)['auth']}", "",
            "## Notice period / start date", f"{logistics_for(j, ev)['notice']}", "",
            "## Cover note (only if the form asks)", "_—_", "",
            "## Outreach (LinkedIn / email, 3 lines)", "_—_", ""]), encoding="utf-8")
    j["packet_dir"] = str(d.relative_to(HERE))
    if j["status"] == "New":
        j["status"] = "Shortlisted"
        j.setdefault("history", []).append({"status": "Shortlisted", "at": now(), "note": "packet created"})
    save_tracker(t)
    print(f"Packet: {d.relative_to(HERE)}/ (jd.md, brief.md, packet.md)\n"
          f"Archetype: {an['archetype']}; top evidence: {', '.join(b for b, _, _ in an['ranked'][:5])}\n"
          f"Next: in Claude Code run  /tailor {j['uid'][:8]}  then  python apply_kit.py render {j['uid'][:8]}")


# --------------------------------------------------------------------------- #
# Rendering: resume.md -> ATS-safe HTML -> PDF (headless Chrome)
# --------------------------------------------------------------------------- #

RESUME_CSS = """
@page { size: A4; margin: 12mm 14mm; }
body { font-family: Arial, Helvetica, sans-serif; font-size: 10.2pt; line-height: 1.32; color: #000; margin: 0; }
h1 { font-size: 17pt; margin: 0 0 2px; }
h2 { font-size: 11pt; text-transform: uppercase; letter-spacing: .04em; border-bottom: 1px solid #000;
     margin: 9px 0 4px; padding-bottom: 1px; }
h3 { font-size: 10.4pt; margin: 6px 0 1px; }
p { margin: 2px 0; }
ul { margin: 1px 0 3px 16px; padding: 0; }
li { margin: 1px 0; }
a { color: #000; text-decoration: none; }
.contact { font-size: 9.4pt; }
"""


def _inline(s):
    s = html.escape(s, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)


def md_to_html(md, title="Resume"):
    """The small Markdown subset resumes use: # ## ### headings, - bullets,
    paragraphs, **bold**, *italic*, [links](url). One column, no tables or
    images, real text — what ATS parsers read best."""
    out, in_list, first_p = [], False, True
    for line in md.splitlines():
        s = line.rstrip()
        if s.startswith(("- ", "* ", "● ")):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_inline(s[2:].strip())}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if not s or s.startswith("<!--"):
            continue
        m = re.match(r"(#{1,3})\s+(.*)", s)
        if m:
            n = len(m.group(1))
            out.append(f"<h{n}>{_inline(m.group(2))}</h{n}>")
        else:
            cls = ' class="contact"' if first_p and out and out[-1].startswith("<h1") else ""
            out.append(f"<p{cls}>{_inline(s)}</p>")
            first_p = False
    if in_list:
        out.append("</ul>")
    return (f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{html.escape(title)}</title>"
            f"<style>{RESUME_CSS}</style></head><body>{''.join(out)}</body></html>")


def to_pdf(html_path, pdf_path):
    if not Path(CHROME).exists():
        sys.exit(f"Chrome not found at {CHROME} (set CHROME=...)")
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf_path}", html_path.resolve().as_uri()],
                   check=True, capture_output=True, timeout=120)


def ats_check(pdf_path, resume_md, j):
    """Text must come back out of the PDF cleanly, in order, with the JD's
    required terms present; flag length and anything not in the profile."""
    from pypdf import PdfReader
    with contextlib.redirect_stderr(io.StringIO()):
        r = PdfReader(str(pdf_path))
        text = "\n".join(p.extract_text() or "" for p in r.pages)
    low = text.lower()
    report = {"pages": len(r.pages), "words": len(text.split())}
    # headings as whole lines of the extracted text ("skills" also appears in prose)
    heads = [h.strip().lower() for h in re.findall(r"^##\s+(.*)$", resume_md, re.M)]
    lines = [ln.strip().lower() for ln in text.splitlines()]
    pos = [lines.index(h) if h in lines else -1 for h in heads]
    report["sections_in_order"] = all(p >= 0 for p in pos) and pos == sorted(pos)
    desc = (j or {}).get("description") or ""
    need = sorted(bot.core_stack_hits(desc)) + bot.ai_app_signals(desc)
    stem = lambda n: re.sub(r"s$", "", n.lower().split(" ")[0])      # "Agents" ~ "agent skills"
    report["jd_terms_covered"] = [n for n in need if stem(n) in low]
    report["jd_terms_missing"] = [n for n in need if stem(n) not in low]
    report["selectable_text"] = report["words"] > 150
    return report


def cmd_render(a):
    t = load_tracker()
    target = Path(a.target)
    j = None
    if target.is_dir():
        d = target
        j = next((x for x in t.values() if x.get("packet_dir") and (HERE / x["packet_dir"]).resolve() == d.resolve()),
                 None)
    else:
        j = find(t, a.target)
        d = HERE / (j.get("packet_dir") or "")
    src = d / "resume.md"
    if not src.exists():
        sys.exit(f"{src} not found — write it first (/tailor in Claude Code).")
    md = src.read_text(encoding="utf-8")
    name = re.search(r"^#\s+(.*)$", md, re.M)
    h = d / "resume.html"
    h.write_text(md_to_html(md, f"{name.group(1) if name else 'Resume'} — Resume"), encoding="utf-8")
    pdf = d / "resume.pdf"
    to_pdf(h, pdf)
    rep = ats_check(pdf, md, j)
    (d / "ats_check.json").write_text(json.dumps(rep, indent=1))
    print(f"Rendered {pdf.relative_to(HERE)}  ·  {rep['pages']} page(s), {rep['words']} words, "
          f"sections in order: {rep['sections_in_order']}, text extractable: {rep['selectable_text']}")
    if rep["jd_terms_missing"]:
        print(f"JD terms not in the resume: {', '.join(rep['jd_terms_missing'])} "
              f"(add only if the profile backs them)")
    for f in ("packet.md", "tailoring_diff.md"):
        if (d / f).exists():
            (d / f.replace(".md", ".html")).write_text(md_to_html((d / f).read_text(encoding="utf-8"), f), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Dashboard
# --------------------------------------------------------------------------- #

def cmd_dashboard(a):
    t = load_tracker()
    jobs = sorted(t.values(), key=sort_key)
    esc = html.escape
    rows = []
    for j in jobs:
        pk = j.get("packet_dir")
        files = ""
        if pk:
            for f, label in (("resume.pdf", "PDF"), ("packet.html", "packet"), ("brief.md", "brief")):
                if (HERE / pk / f).exists():
                    files += f' <a href="{esc(os.path.relpath(HERE / pk / f, OUT))}">{label}</a>'
        age = _age(j)
        rows.append(
            f'<tr data-status="{esc(j["status"])}"><td>P{j.get("geo_tier", 3)}</td><td>{j.get("fit", 0)}%</td>'
            f'<td>{esc(j["status"])}</td><td>{esc(j["company"])}</td>'
            f'<td><a href="{esc(j["url"], quote=True)}">{esc(j["title"])}</a></td>'
            f'<td>{esc(bot._short_locations([j["location"]], 2))}</td>'
            f'<td>{esc((j.get("comp") or {}).get("text", ""))}</td><td>{"" if age is None else f"{age}d"}</td>'
            f'<td>{esc(", ".join(j.get("flags") or []))}</td><td>{esc(", ".join(j.get("ai") or []))}</td>'
            f'<td><code>{j["uid"][:8]}</code>{files}</td></tr>')
    counts = " · ".join(f"{s} {sum(1 for j in jobs if j['status'] == s)}" for s in STATUSES)
    buttons = "".join(f'<button onclick="f(\'{s}\')">{s}</button>' for s in ["Open"] + STATUSES + ["All"])
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Job queue</title>
<style>body{{font:14px system-ui,sans-serif;margin:20px}}table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #ddd;padding:5px 6px;text-align:left;vertical-align:top}}th{{background:#f4f4f4;position:sticky;top:0}}
button{{margin:0 4px 10px 0}}code{{font-size:12px}}</style></head><body>
<h2>Job queue — {len(jobs)} matches ≥{bot.MATCH_MIN}%</h2>
<p>{counts} · sorted Geo tier → match % → freshness · generated {datetime.now().strftime('%d %b %Y %H:%M')}<br>
Change status: <code>python apply_kit.py status &lt;uid&gt; Applied</code> · packet: <code>python apply_kit.py packet &lt;uid&gt;</code></p>
{buttons}
<table><thead><tr><th>Tier</th><th>Match</th><th>Status</th><th>Company</th><th>Role</th><th>Location</th><th>Comp</th>
<th>Age</th><th>Flags</th><th>AI</th><th>uid / files</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<script>function f(s){{document.querySelectorAll('tbody tr').forEach(r=>{{const st=r.dataset.status;
r.style.display=(s==='All'||st===s||(s==='Open'&&(st==='New'||st==='Shortlisted')))?'':'none'}})}}f('Open')</script>
</body></html>"""
    OUT.mkdir(exist_ok=True)
    p = OUT / "dashboard.html"
    p.write_text(page, encoding="utf-8")
    print(f"Wrote {p.relative_to(HERE)} ({len(jobs)} jobs). Open: open '{p}'")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync")
    s.add_argument("--ci", type=int, default=0, help="also pull the last N CI runs' matches artifacts (gh)")
    s.add_argument("--file", action="append", help="a matches_export.json (repeatable)")
    q = sub.add_parser("queue")
    q.add_argument("--all", action="store_true")
    q.add_argument("--status", action="append")
    q.add_argument("--limit", type=int, default=40)
    for name in ("show", "packet"):
        sub.add_parser(name).add_argument("uid")
    r = sub.add_parser("render")
    r.add_argument("target", help="uid (prefix) or packet folder")
    st = sub.add_parser("status")
    st.add_argument("uid")
    st.add_argument("status")
    st.add_argument("--note")
    st.add_argument("--force", action="store_true")
    sub.add_parser("dashboard")
    a = ap.parse_args(argv)
    {"sync": cmd_sync, "queue": cmd_queue, "show": cmd_show, "packet": cmd_packet, "render": cmd_render,
     "status": cmd_status, "dashboard": cmd_dashboard}[a.cmd](a)


if __name__ == "__main__":
    main()
