# Job Alert Bot

Watches ~450 target companies' job boards and emails you **new** roles that match
your title, location, and resume skills — with the right resume attached per region.

## Files
- `job_alert_bot.py` — the bot
- `career-pages.csv` — your target companies (company, ATS, token, region, notes)
- `requirements.txt` — deps (`requests`, `pypdf`)
- `job-alerts.yml` — GitHub Actions scheduler (rename to `.github/workflows/job-alerts.yml`)
- `resumes/` — put `prakhar_india.pdf` and `prakhar_us.pdf` here (you create this)

## Quick start (local)
```bash
pip install -r requirements.txt
mkdir resumes                       # add your two PDFs
python job_alert_bot.py             # no email set = prints the digest so you can test
```
Then enable email:
```bash
export SMTP_USER="you@gmail.com"
export SMTP_PASS="<gmail app password>"   # NOT your login password
export EMAIL_TO="you@gmail.com"
python job_alert_bot.py
```
Gmail app password: enable 2FA, then Google Account → Security → App passwords.

## How matching works
A role qualifies if it clears the hard filters (1–7). Fit (8) only ranks:
1. **Title** contains a `ROLE_KEYWORDS` term — frontend, react, next.js, full
   stack, UI/web engineer, product engineer, javascript/typescript, plus the
   titles big companies actually use ("Software Dev Engineer II", "SDE-II",
   "Member of Technical Staff") and EU-language ones (Entwickler, Développeur…).
2. **Level / function** (`_role_excluded`, whole-word matching so "Internal
   Tools" is not "intern"): never intern, co-op, associate, new-grad/junior,
   level-1 ("Software Engineer I", "SDE-1"), staff, principal, architect.
   Manager / designer / sales / support titles are out unless the title is an
   engineering IC role ("Software Engineer – Ads Manager" stays). Backend is out
   unless the title is also frontend/full-stack. QA / test / quality titles are
   always out, "automation" ones unless plainly frontend; .NET / C# titles are
   out; a Java/Go/ABAP… title needs a frontend term beside it (React, Next.js,
   UI, TypeScript…: "Java + React" stays); Angular/Vue need a React-family term.
   "Web Developer" always counts; "Software / Application Developer" count when
   the description matches the skill set.
3. **Specialisation** — `SPECIALISATION_EXCLUDE` (ML / data / security / infra /
   GPU…) rejects, except when the title is explicitly frontend ("Frontend
   Infrastructure", "Design Systems Engineer").
4. **Smart gate for generic titles** — a plain "Software Engineer II" only passes
   when its description reads like frontend work (React / TypeScript / Next.js /
   frontend, or two other core terms). Explicit frontend titles skip this. Any
   description that says the role is backend-focused/leaning, is backend all
   through with no UI work, is a test-automation job, is Java-dominant, uses
   Angular/Vue with no React-family framework, or (for full-stack titles) is
   a .NET/C# job is dropped. "Work with front-end engineers" or a hardware
   "sensor front-end" doesn't count as frontend work.
   AI-assisted development (Claude, Codex, Cursor, Copilot) counts as a skill.
   Roles needing a language other than English or Hindi are dropped: "(German
   speaking)" titles, local-language titles (Entwickler, Développeur…), "fluent
   French required"-style lines ("French is a plus" / "German or English" are
   fine), and job ads written in another language. Roles reserved for UAE /
   Gulf nationals ("UAEN only", "(UAE National)", Emiratisation programmes,
   "open to UAE Nationals only") are dropped too.
5. **Freshness** — posted within `MAX_AGE_DAYS` (3 days); boards with no date
   (TikTok, Kula, BambooHR) surface once and are deduped after.
6. **Experience** — rejects asks above `EXP_MAX_YEARS` (7). Only counts real
   requirements ("5+ years of experience"), not company history ("the last 25
   years").
7. **Sponsorship + location** — explicit no-sponsorship posts are dropped
   (except India roles — no visa needed there). Locations: India, Canada,
   EU/UK, Australia, Singapore, Hong Kong, UAE/Dubai, and remote-worldwide.
   US-only is dropped; "Remote – USA or Canada" is kept. Multi-location posts
   (Workday "2 Locations", Lever/Ashby secondary cities) are expanded first.
8. **Profile fit** — ranking only. `fit_score()` weighs core frontend terms,
   title hits ×3, resume-skill overlap and the experience band.

The email is plain on purpose: a numbered list per region (no CSS or colours)
with a plain-text twin. Each role links to its **job description page** and
says why it matched — location · age · level · years asked · skills overlap,
then "Matches: React, TypeScript…" — with ★ for referral companies. Identical
postings in several cities are merged. The first time a company is checked,
all its currently listed matches are shown once, whatever their age.

**Referral network** — companies in `PRIORITY_COMPANIES` (Google, Workday, Apple,
Microsoft, Broadcom, NVIDIA, Uber, Nutanix, Coinbase) get `REFERRAL_BONUS` added to
their score, so they sort to the top of their region and are marked `★ REFERRAL`.

`seen_jobs.json` tracks what you've already been alerted to, so you only ever get
new postings. Delete it to reset.

## Sources supported
**ATS APIs:** Greenhouse · Lever · Ashby · SmartRecruiters · Workable · Personio ·
Workday · Gem · Rippling · Recruitee · Pinpoint · BambooHR · Teamtailor ·
Phenom (G42, TII, Majid Al Futtaim) · Revolut People (Huspy).

**Self-hosted career sites** (each replays the request its own careers page
makes — no login): Google (all-jobs XML feed, incl. DeepMind) · Microsoft
(Eightfold PCSX) · Apple (search API + page CSRF token) · Meta (GraphQL) ·
Uber, Amex, Akamai, Marriott, Emirates NBD, Mashreq, FAB, DP World, du, e&
(Oracle Recruiting Cloud) · Emirates Group · Deriv · Booking, Docusign,
GitHub, Costco (iCIMS Jibe) · Intuit (Radancy) · Shopify (Remix data) · SAP ·
Goldman Sachs (GraphQL) · TikTok · Binance (Lever proxy) · Flipkart
(TurboHire) · Navi · Zoho, Quadeye (Zoho Recruit) · Bloomberg (Avature RSS) ·
D. E. Shaw (US + India), Citadel, Citadel Securities, Optiver, Zalando (page
HTML) · Klarna (Deel ATS) · CleverTap (Kula) · Amazon · Atlassian · Netflix ·
Nutanix · Zerodha. Snap, King, Criteo, Pinterest, DoorDash, PhonePe and Arista
turned out to be on Workday / Greenhouse / SmartRecruiters.

**LinkedIn (the company only)** — LinkedIn posts its own openings only on
linkedin.com, so its row (`ats=linkedin`, token 1337) reads them from the public
guest job search. LinkedIn is deliberately NOT used as a job board for other
companies; Meta, Uber, Shopify, Booking, Revolut etc. have no public careers API
and stay `custom` (skipped) until one turns up.

### Adding a Workday company
Either paste its `*.myworkdayjobs.com` careers URL into the CSV `careers_url`
column (the bot parses host + site), or add an entry to `WORKDAY_BOARDS` in the
script:
```python
"Adobe": ("adobe.wd5.myworkdayjobs.com", "external_experienced"),
```
Find the host/site by opening the company's Workday careers page and copying the
URL — format is `https://{tenant}.{dc}.myworkdayjobs.com/{lang}/{SITE}`.

### Finding a Workday host/site
POST `https://{tenant}.wd{N}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs`:
right host with a wrong site returns **404**, a wrong host **422**. Find the wdN
that 404s, then try site slugs (`External`, `Careers`, `Ext`, `{Tenant}Careers`…).

## Deploy (free, hands-off)
The workflow already lives at `.github/workflows/job-alerts.yml`. Push to a
**private** GitHub repo and add five Actions secrets:

| Secret | Value |
|---|---|
| `SMTP_USER` | your Gmail address |
| `SMTP_PASS` | Gmail **app password**, not your login password |
| `EMAIL_TO` | where the digest goes |

Your resumes are **never uploaded**. `resumes/` stays gitignored, and the PDFs are
~5× over GitHub's 48 KB secret cap anyway. Instead `resume_skills.txt` — skill
tokens only, no personal detail — is committed so CI matches exactly as accurately
as a local run. The workflow fails loudly if that file is missing rather than
quietly degrading to `BASE_SKILLS`.

**Trade-off:** cloud digests name the right resume per region (`use
prakhar_india.pdf`) but can't attach it. Local runs still attach normally.

**Regenerate the snapshot whenever you edit your resume**, or CI keeps matching on
stale skills:
```bash
python job_alert_bot.py --dump-skills && git commit -am "update skills" && git push
```

It runs every 6 hours and force-adds `seen_jobs.json` back so state survives
between runs.

**Source health** — each run records how many postings every source returned
(`source_health.json`). A source that used to list postings and suddenly
returns 0, a big board that collapses, or one whose postings all come back
without a location, is named in the email footer — so a broken scraper is
noticed even when it doesn't error.

## Known gaps
- No public source for Revolut, Clio, Zepto (bot walls), Zomato, Media.net,
  Directi, Dream11, Deel, Remote, CoinSwitch, noon (LinkedIn only), Kitopi,
  Wio and a few others — `broken` rows in the CSV, each with the reason.
- Boards without posted dates (TikTok, Kula, BambooHR, Pinpoint) show each role
  once, the first time it is seen.
