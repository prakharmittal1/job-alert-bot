# Job Alert Bot

Watches ~110 target companies' job boards and emails you **new** roles that match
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
A role qualifies if it clears the hard filters (1–6). Fit (7) only ranks:
1. **Title** contains a `ROLE_KEYWORDS` term and none of `ROLE_EXCLUDE` — which
   drops new-grad / junior / entry-level, and also **staff, backend, associate,
   principal, architect**.
2. **Location** matches `LOCATION_KEYWORDS` → pass; else `LOCATION_EXCLUDE` →
   reject; else bare "Remote" passes if `ALLOW_REMOTE`. Targets India, Canada and
   EU/UK; US-only roles are dropped, but a post open to "USA **or Canada**" is
   kept because the allowed keyword is checked first.
3. **Specialisation** — `SPECIALISATION_EXCLUDE` rejects ML / data / security /
   infrastructure / network / kernel / GPU / blockchain titles outright. (Resume
   skills are no longer a gate — they feed the ranking in 7.)
4. **Freshness** — posted within `MAX_AGE_DAYS` (**3 days**). Deliberately
   narrow: most 6-hourly runs will send nothing. Raise to 7/14/30 for volume
   (25 / 41 / 63 roles respectively on the 2026-08-03 snapshot).
5. **Experience** — anything asking **more than `EXP_MAX_YEARS` (7)** is rejected;
   "7+ years" passes, "8+ years" does not. Overlapping the ideal 3–7 band earns
   `EXP_BONUS` in the ranking. Posts stating no range are kept.
6. **Sponsorship** — dropped if the text explicitly rules out sponsoring.
7. **Profile fit** — ranking only, **never rejects**. Any title carrying a
   `ROLE_KEYWORDS` term (frontend, react, software engineer, product engineer,
   javascript, typescript, web, graphql, full-stack…) always reaches the digest
   once it clears the hard filters above. `fit_score()` then decides the order:
   every `CORE_TERMS` hit is worth 6, a hit in the *title* counts 3× one in the
   body, plus resume-skill overlap and the experience bonus. Sections are ordered
   **India → Canada → EU** per `REGION_ORDER`, best fit first within each.

**Referral network** — companies in `PRIORITY_COMPANIES` (Google, Workday, Apple,
Microsoft, Broadcom, NVIDIA, Uber, Nutanix, Coinbase) get `REFERRAL_BONUS` added to
their score, so they sort to the top of their region and are marked `★ REFERRAL`.

`seen_jobs.json` tracks what you've already been alerted to, so you only ever get
new postings. Delete it to reset.

## Sources supported
Greenhouse · Lever · Ashby · SmartRecruiters · Workable · Personio · Workday ·
Amazon. Each company's `ats` column in the CSV picks the fetcher; `detect` probes
the common ATSs automatically. Rows marked `verify` in the CSV are best-guess ATS
assignments — the first run tells you which resolved.

### Adding a Workday company
Either paste its `*.myworkdayjobs.com` careers URL into the CSV `careers_url`
column (the bot parses host + site), or add an entry to `WORKDAY_BOARDS` in the
script:
```python
"Adobe": ("adobe.wd5.myworkdayjobs.com", "external_experienced"),
```
Find the host/site by opening the company's Workday careers page and copying the
URL — format is `https://{tenant}.{dc}.myworkdayjobs.com/{lang}/{SITE}`.

### Still custom (need bespoke fetchers)
Google, Meta, Apple, Netflix, TikTok, Hasura, Rippling, Clio, Klarna, Mistral AI,
Framer, and HashiCorp run non-standard boards. They're marked `custom` and skipped
cleanly. Add a function to `CUSTOM_FETCHERS` when you want them (Amazon and
Atlassian are already done as templates).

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

## Known gaps
- **LinkedIn** has no clean public API. Use a unified aggregator API if you want it,
  or rely on the direct ATS coverage here (which is where most of these roles
  originate anyway).
- **NL / Canada expat portals** (e.g. IND-sponsor filtered boards) can be added as
  extra `custom` fetchers.
