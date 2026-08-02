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
A role qualifies only if it clears all three gates:
1. **Title** contains a `ROLE_KEYWORDS` term and none of `ROLE_EXCLUDE` (which
   also filters out new-grad / junior / entry-level postings).
2. **Location** matches `LOCATION_KEYWORDS` → pass; else `LOCATION_EXCLUDE` →
   reject; else bare "Remote" passes if `ALLOW_REMOTE`. Targets India, Canada and
   EU/UK; US-only roles are dropped, but a post open to "USA **or Canada**" is
   kept because the allowed keyword is checked first.
3. **Skills** — the bot reads `RESUME_FOR_SKILLS`, extracts skills against
   `SKILL_VOCAB`, and requires `SKILL_MIN` hits. Update your resume → matching
   updates itself. (Boards with no description, like Workday, match on title.)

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
| `RESUME_INDIA_B64` | `base64 -i resumes/prakhar_india.pdf \| pbcopy` |
| `RESUME_US_B64` | `base64 -i resumes/prakhar_us.pdf \| pbcopy` |

Resumes go in as base64 secrets rather than committed files, because `resumes/`
is gitignored on purpose. The bot needs them for skill loading *and* attachments,
so the workflow fails loudly if they're missing instead of quietly degrading to
`BASE_SKILLS`. It runs every 6 hours and force-adds `seen_jobs.json` back so state
survives between runs.

## Known gaps
- **LinkedIn** has no clean public API. Use a unified aggregator API if you want it,
  or rely on the direct ATS coverage here (which is where most of these roles
  originate anyway).
- **NL / Canada expat portals** (e.g. IND-sponsor filtered boards) can be added as
  extra `custom` fetchers.
