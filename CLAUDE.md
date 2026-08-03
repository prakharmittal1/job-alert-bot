# CLAUDE.md — Job Alert Bot

Personal bot: watches ~110 target companies' ATS boards, emails NEW roles that
match title + location + resume-skills, and attaches the right resume per region.
Single-file Python + a CSV of targets. Keep it that way.

## Commands
- Install: `pip install -r requirements.txt`
- Run (prints digest to stdout if SMTP env unset — use this to test matching):
  `python job_alert_bot.py`
- Reset alert history: `rm seen_jobs.json`
- Regenerate the CI skills snapshot after editing the resume (then commit it):
  `python job_alert_bot.py --dump-skills`
- Syntax check: `python -c "import ast; ast.parse(open('job_alert_bot.py').read())"`

## Architecture — do NOT scrape HTML
- Jobs come from public, no-auth **ATS JSON APIs**, not page scraping. Fetchers in
  `job_alert_bot.py`: greenhouse, lever, ashby, smartrecruiters, workable,
  personio, workday, + amazon (custom board). Each returns a list of dicts with
  keys: `id, title, location, url, description`.
- `career-pages.csv` is the source of truth for targets. Columns:
  `company,tier,region,careers_url,ats,token,confidence,notes`. The `ats` column
  selects the fetcher; `detect` probes the common ATSs in order.
- Matching gates in `matches()`, in order: ROLE_KEYWORDS/ROLE_EXCLUDE on the
  title, SPECIALISATION_EXCLUDE, location, skill hits ≥ `SKILL_MIN`, freshness
  (`MAX_AGE_DAYS`), experience band (`EXP_MIN_YEARS`..`EXP_MAX_YEARS`),
  sponsorship, and finally `fit_score() >= FIT_MIN`. Skills auto-load from the
  resume via `load_skills()` against `SKILL_VOCAB` — **don't hardcode skills**;
  edit the resume or extend SKILL_VOCAB.
- `fit_score()` is the profile-focus knob: CORE_TERMS (react/typescript/frontend/
  css/next.js…) weigh heavily, SUPPORTING_TERMS mildly, and a title hit counts
  `TITLE_WEIGHT`× a body hit. Digest is sorted by it. Tuned on a 7,172-posting
  snapshot. Current settings (`MAX_AGE_DAYS=3`, `FIT_MIN=6`) yield ~2 roles per
  full sweep; widening the window gives 13 (7d) / 16 (14d) / 26 (30d).
  Digest sections are ordered by `REGION_ORDER` (india, canada, eu).
- Every fetcher must set `posted`; `_parse_date()` normalises the wildly
  different formats (lever epoch ms, workday "Posted 3 Days Ago", amazon
  "August  3, 2026" with a double space). Coverage is currently 100%.
- Experience parsing keeps a role if ANY stated minimum lands in the band, and
  keeps roles that state nothing. Sponsorship exclusion is regex-based so
  "we DO offer sponsorship" doesn't trip the same words.
- Location gate order matters: a LOCATION_KEYWORDS hit wins first, then
  LOCATION_EXCLUDE rejects, then bare/empty remote passes. Owner is **not US
  work-authorised** — LOCATION_EXCLUDE drops US-only roles while still keeping
  multi-region posts like "Remote - USA or Canada". Target regions are India,
  Canada, and EU/UK only.
- Skill matching is **token-based**, not substring (`_skill_pattern()`). Plain
  `in` matching made "ai" hit "email"/"available" and "go" hit "good", which let
  unrelated roles clear SKILL_MIN. Keep new SKILL_VOCAB entries lowercase.
- Dedup via `seen_jobs.json` (keys `"Company:jobid"`). Email digest is grouped by
  region; resume chosen per `RESUME_BY_REGION`.

## Conventions
- Single-file, dependency-light (`requests`, `pypdf` only). No web framework.
- Adding a source: write `fetch_x(token)` returning the standard dict shape, then
  register it in `ATS_FETCHERS` (or `CUSTOM_FETCHERS`).
- Workday needs host + site: add to `WORKDAY_BOARDS`, or just put the company's
  `*.myworkdayjobs.com` URL in the CSV `careers_url` — `parse_workday_url()`
  resolves it.
- **Never commit secrets or resumes.** SMTP creds come from env vars
  (`SMTP_USER`/`SMTP_PASS`/`EMAIL_TO`). `resumes/` and `seen_jobs.json` are gitignored.
- CI can't see `resumes/` (gitignored, and the PDFs are ~5x over GitHub's 48 KB
  secret cap), so `load_skills()` falls back to the committed `resume_skills.txt`
  snapshot — skill tokens only, no PII. **It goes stale:** re-run `--dump-skills`
  and commit after any resume edit. Cloud digests therefore name the per-region
  resume but can't attach it; local runs still attach.

## Known gaps / next up
- Custom boards not yet fetched: Google, Meta, Apple, Netflix, TikTok, plus
  Hasura, Rippling, Clio, Klarna, Mistral AI, Framer, HashiCorp (marked `custom`
  in the CSV, skipped cleanly). `fetch_amazon()` / `fetch_atlassian()` are the
  templates to copy. Mistral runs an Ashby board but has the public posting API
  disabled, so it needs a bespoke fetcher like the rest.
- `fetch_smartrecruiters()` requests `limit=100` and does not paginate, so any
  company with >100 postings (Wise, Canva) is silently truncated.
- LinkedIn: no clean public API — out of scope; rely on direct ATS coverage.
- CSV rows with `confidence=verify` have a guessed ATS. The first run logs which
  resolved — correct the CSV from those results.
- Idea: a `--dry-run` scoring mode that ranks matches by resume-fit strength.

## Testing
Pure functions (`matches`, `region_for`, `parse_workday_url`) are unit-testable
offline. Network fetchers need a live board — sanity-check against a known-good one
(e.g. Greenhouse token `stripe`) before shipping fetcher changes.
