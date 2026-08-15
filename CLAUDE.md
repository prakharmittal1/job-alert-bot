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
- **A ROLE_KEYWORDS hit in the title is decisive** — such a role always reaches
  the digest once it clears the HARD filters in `matches()`: ROLE_EXCLUDE (level:
  intern/junior/principal/architect), SPECIALISATION_EXCLUDE (ml/data/security/
  infra/gpu...), freshness (`MAX_AGE_DAYS`), out-of-reach experience
  (`EXP_HARD_MAX`), sponsorship refusal, and location. Nothing after that
  rejects: `fit_score()` and skill hits only ORDER the digest. Skills auto-load from the
  resume via `load_skills()` against `SKILL_VOCAB` — **don't hardcode skills**;
  edit the resume or extend SKILL_VOCAB.
- `fit_score()` is the profile-focus knob: CORE_TERMS (react/typescript/frontend/
  css/next.js…) weigh heavily, SUPPORTING_TERMS mildly, and a title hit counts
  `TITLE_WEIGHT`× a body hit. Digest is sorted by it. Tuned on a 7,172-posting
  snapshot. All CORE_TERMS weigh `CORE_WEIGHT` (6).
  At `MAX_AGE_DAYS=3` a full sweep yields ~13 roles; widening gives 25 (7d) /
  41 (14d) / 63 (30d).
  Digest sections are ordered by `REGION_ORDER` (india, canada, eu).
- Every fetcher must set `posted`; `_parse_date()` normalises the wildly
  different formats (lever epoch ms, workday "Posted 3 Days Ago", amazon
  "August  3, 2026" with a double space). Coverage is currently 100%.
- Experience is a SOFT preference: overlapping `EXP_MIN_YEARS..EXP_MAX_YEARS`
  adds `EXP_BONUS` to the fit score; only `EXP_HARD_MAX`+ (10 years) rejects.
  Roles stating no range are kept. Sponsorship exclusion is regex-based so
  "we DO offer sponsorship" doesn't trip the same words.
- Location gate order matters: a LOCATION_KEYWORDS hit wins first, then
  LOCATION_EXCLUDE rejects, then bare/empty remote passes. Owner is **not US
  work-authorised** — LOCATION_EXCLUDE drops US-only roles while still keeping
  multi-region posts like "Remote - USA or Canada". Target regions are India,
  Canada, and EU/UK only.
- Skill matching is **token-based**, not substring (`_skill_pattern()`). Plain
  `in` matching made "ai" hit "email"/"available" and "go" hit "good", which let
  unrelated roles clear SKILL_MIN. Keep new SKILL_VOCAB entries lowercase.
- `PRIORITY_COMPANIES` (referral network) get `REFERRAL_BONUS` added to their fit
  score and a ★ in the digest. Matched case-insensitively on the CSV `company`.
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
- Custom boards not yet fetched: Google, Meta, Apple, Microsoft, Uber, Netflix,
  TikTok, plus Hasura, Rippling, Clio, Klarna, Mistral AI, Framer, HashiCorp
  (marked `custom` in the CSV, skipped cleanly). `fetch_amazon()` /
  `fetch_atlassian()` / `fetch_nutanix()` are the templates to copy.
  `fetch_eightfold()` covers Eightfold-hosted boards (Netflix). That API caps
  page size at 10 regardless of `num`, and only SOME tenants leave it open —
  Microsoft returns HTML, DoorDash 403s, Amex reports count=0.
  **Google/Apple/Microsoft/Uber/Meta were probed and have no usable public API**: Microsoft's gcsservices endpoint fails TLS, Apple's /api/v1/search
  returns 401, Uber's RPC needs a CSRF token, Google 404s. They are JS SPAs, so
  covering them means auth or HTML scraping — neither fits this codebase.
- `fetch_jobs_xml()` handles Indeed-style `<source><job>` feeds (Nutanix). Note
  these advertise `?rss=true` but are NOT RSS — there are no `<item>` elements. Mistral runs an Ashby board but has the public posting API
  disabled, so it needs a bespoke fetcher like the rest.
- Paging is fixed but capped: `WORKDAY_MAX_POSTINGS` / `SMARTRECRUITERS_MAX_POSTINGS`
  (600). Workday reports `total` on the FIRST page only — reading it per-page
  truncated every Workday board to 40 rows. Both APIs return newest-first
  (verified: NVIDIA offset 600 is already 13 days old), so the cap is safe while
  `MAX_AGE_DAYS` stays small. Workday rejects limit>20.
- LinkedIn: no clean public API — out of scope; rely on direct ATS coverage.
- CSV `confidence` column: `ok` = fetch verified with a date + posting count in
  notes; `broken` = audited and returns 0 postings, reason in notes (do not
  re-probe blindly, read the note); `verify`/`med`/`high` = never audited.
- Audit every row with the reachability check before trusting coverage: a row can
  resolve without erroring and still return 0. That was true of 28 rows on
  2026-08-15, mostly Workday rows whose `careers_url` was a marketing page, so
  `parse_workday_url()` returned None and they skipped in silence.
- Finding a Workday host/site: POST `/wday/cxs/{tenant}/{site}/jobs`. A wrong
  SITE returns 422 while a wrong HOST/tenant fails outright — so 422 confirms the
  tenant and you only have to brute-force the slug.
- Idea: a `--dry-run` scoring mode that ranks matches by resume-fit strength.

## Testing
Pure functions (`matches`, `region_for`, `parse_workday_url`) are unit-testable
offline. Network fetchers need a live board — sanity-check against a known-good one
(e.g. Greenhouse token `stripe`) before shipping fetcher changes.
