# Job Alert Bot

Watches ~800 job sources (company boards, government portals, aggregators) and
emails you **new** roles scoring **≥50%** for a frontend-first senior engineer
moving into AI product engineering: senior/staff frontend, full-stack, AI
product / applied AI (app layer) and founding-engineer roles. Sorted by geo tier
(**P1** India + Canada → **P2** EU, UK/Ireland, UAE → **P3** APAC and worldwide
remote, shown only at ≥75%), then referral, match %, freshness. A local apply kit
turns matches into tailored resumes and application packets.
Design decisions: [ARCHITECTURE_NOTES.md](ARCHITECTURE_NOTES.md).

## Files
- `job_alert_bot.py` — the bot
- `career-pages.csv` — your target companies (company, tier, region, careers URL,
  ATS, token, pay tier, confidence, notes)
- `apply_kit.py` — local queue, application packets, resume rendering, tracker
- `.claude/commands/tailor.md` — `/tailor <uid>` in Claude Code writes the tailored resume + packet
- `requirements.txt` — deps (`requests`, `pypdf`, `curl_cffi` for bot-checked boards)
- `.github/workflows/job-alerts.yml` — GitHub Actions scheduler (twice a day: 17:00 and 05:00 IST)
- `resumes/Prakhar_Mittal.pdf` — your resume (gitignored; skills are read from it)

## Quick start (local)
```bash
pip install -r requirements.txt
python job_alert_bot.py --dry-run --cache /tmp/sweep.json   # test: no state written, no email
python test_matching.py                                     # offline rule tests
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
A role qualifies only if it clears every filter below; the match score only ranks.
1. **Title** — frontend, UI, full-stack, web, product or general software engineer
   (incl. "SDE-II", "Member of Technical Staff", GraphQL, and Broadcom-style
   "Senior Engineer" / "Staff Engineer" / "R&D Engineer").
2. **Level / function** — Senior, Staff and SDE II/III are the band. Never intern,
   co-op, associate, junior / level-1, principal, people-manager, QA/test,
   mobile-only (iOS / Android / React Native), or roles whose real skills are
   SQL, prompt writing, BI or low-code ("Prompt Engineer", "AI Trainer – React").
   .NET titles are out; a Java/Go title needs a frontend term beside it.
3. **Specialisation** — ML / data / research / SRE / DevOps / infra / hardware titles
   are out (unless the title is explicitly frontend, e.g. "Frontend Infrastructure").
4. **Language** — English or Hindi only: "fluent German / Swedish / Finnish
   required", local-language titles and ads written in another language are out;
   "German is a plus" is fine.
5. **Citizenship / clearance** — "must be a citizen", security clearance,
   Sicherheitsüberprüfung, Canadian Reliability Status, ITAR are out.
6. **Location** — India, Canada, Germany, Sweden, Finland, UK, Ireland, Netherlands,
   France, Spain, Portugal, Italy, Denmark, Norway, Belgium, Austria, Switzerland,
   Luxembourg, Australia, Singapore, Hong Kong, UAE — or remote open to them.
   Eastern Europe (incl. Poland), the Baltics, Greece, Malta, Cyprus, Iceland and
   the US are out.
7. **Smart gate** — React, TypeScript, Next.js, JavaScript or GraphQL must be a
   *required* skill or core responsibility: not a nice-to-have, not "work with
   our front-end team", not one name in "Java, C++, Python, JavaScript or Go".
   A frontend / full-stack title may instead describe frontend work without
   naming a framework (frontend, browser, components, state management…).
   **AI words never qualify a job** — LLM, agents, MCP, RAG, AI SDK only add to
   the score. Descriptions that are backend-focused, Java-dominant, .NET, Angular/
   Vue without React, or test automation are out.
8. **Experience** — more than 8 years asked is out; an unlevelled title asking
   0–2 years is a junior role. No-sponsorship posts are out outside India.
9. **India pay tier** — India roles count only at companies whose CSV `pay_tier` is
   `top` or `high` (plausibly 50 LPA+ for a senior frontend engineer). Bank /
   financial-services GCCs (JPMorgan, Morgan Stanley, Amex, Barclays…) and IT
   services are `low`; they still count outside India.

**Government job portals** — also searched, for roles open to someone applying
from abroad: Germany's Bundesagentur für Arbeit (the data behind Make it in
Germany), Canada's Job Bank filtered to employers accepting candidates without a
Canadian work permit (LMIA route), Sweden's Platsbanken (JobTech API) and
Finland's Job Market Finland. Staffing agencies, IT-services firms and companies
already read directly are skipped; the digest names the real employer.

**Match score (0–100)** = role fit 40 (title family, frontend stack, AI product
work, resume skills) + seniority 15 + pay/upside 15 + geo tier 15 + company
quality 10 + remote/relocation feasibility 5, minus a CRUD/agency penalty.
Below 50 is dropped silently. India roles stating under ₹40 LPA are dropped;
undisclosed pay at a strong company is tagged "Comp Unlisted – Verify".
Stated pay is held against the owner's targets (India ₹60 LPA, Canada CAD
150k, Europe €120k, UAE similar): under 85% of target is flagged "Below target
pay". A "no sponsorship" post is dropped everywhere except India.

## Apply kit (local; everything it writes is gitignored)
```bash
python apply_kit.py sync --ci 4        # pull the last 4 CI runs' matches (or the local dry run's)
python apply_kit.py queue              # New + Shortlisted, Geo tier → match % → freshness
python apply_kit.py packet <uid>       # outputs/resumes/{company}_{role}_{date}/ jd.md brief.md packet.md
#   then in Claude Code:  /tailor <uid>   (resume.md, tailoring_diff.md, packet drafts)
python apply_kit.py render <uid>       # resume.pdf via headless Chrome + ATS check
python apply_kit.py status <uid> Applied   # New/Shortlisted/Applied/Interviewing/Rejected/Archived
python apply_kit.py dashboard          # outputs/dashboard.html
```
Nothing is ever submitted for you. The master profile (`profile/`) is the only
source tailored resumes may draw from.

The email is plain on purpose: one numbered list, **geo tier, then referral, then
match %**; each line shows tier, match %, comp status, age and visa/relocation/remote flags.
Each role shows company, title, location, link (the job description, not the
apply form), score, core skills matched, AI boost terms, the REFERRAL tag, and
a one-line reason it is a step up. Identical postings in several cities are
merged. The first time a company is checked, all its open matches are shown
once, whatever their age.

**Referrals** — Broadcom (incl. VMware), NVIDIA and DoorDash (incl. Wolt and
Deliveroo) are tagged `REFERRAL` and pinned to the top. Google, Microsoft,
LinkedIn, Apple, Uber, Nutanix, Coinbase and Workday get a `★ network` mark and a
small score bump.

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

**Trade-off:** cloud digests name the resume (`Prakhar_Mittal.pdf`) but can't
attach it. Local runs still attach it.

**Regenerate the snapshot whenever you edit your resume**, or CI keeps matching on
stale skills:
```bash
python job_alert_bot.py --dump-skills && git commit -am "update skills" && git push
```

It runs twice a day (11:30 and 23:30 UTC) and force-adds `seen_jobs.json` back so state survives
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
