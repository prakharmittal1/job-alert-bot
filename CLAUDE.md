# CLAUDE.md — Job Alert Bot

Personal bot: watches ~450 target companies' job boards, emails NEW roles that
match title + location + profile, and names/attaches the right resume per region.
Single-file Python + a CSV of targets. Keep it that way.

## Commands
- Install: `pip install -r requirements.txt`
- Run (prints digest to stdout if SMTP env unset — use this to test matching):
  `python job_alert_bot.py`
- Reset alert history: `rm seen_jobs.json`
- Regenerate the CI skills snapshot after editing the resume (then commit it):
  `python job_alert_bot.py --dump-skills`
- Syntax check: `python -c "import ast; ast.parse(open('job_alert_bot.py').read())"`

## Architecture — prefer public JSON, scrape only where there is none
- Order of preference: an ATS's public JSON API → the JSON a company's OWN
  careers page calls (Microsoft PCSX, Apple search, Oracle HCM, Goldman GraphQL,
  TikTok, Jibe, Kula, Meta GraphQL, TurboHire, Phenom /widgets, Revolut People,
  Emirates' and Deriv's own job APIs) → data embedded in the page
  (Shopify's Remix turbo-stream, SAP's results JSON, D. E. Shaw / Zalando /
  Citadel HTML, schema.org JSON-LD for Intuit/Deel/Optiver).
  Never anything behind a login. **Owner rule: LinkedIn is not a job board here**
  — the only LinkedIn row is LinkedIn's own openings (referral network); never
  add LinkedIn search or LinkedIn-sourced rows for other companies. The owner approved going
  past "APIs only" on 2026-10-06 to reach dream companies.
- Every fetcher returns dicts with `id, title, location, url, description,
  posted`. `url` must be the **job description page**, never an apply form
  (Atlassian's `applyUrl` was an iCIMS `?mode=apply` page — fixed). Multi-site
  posts must list every location (`_join_locations`): Workday's list says "2
  Locations", Lever has `allLocations`, Ashby `secondaryLocations` — reading only
  the primary dropped ~120 matching roles a month.
- Boards that need a per-posting call (Workday, Microsoft, Oracle, Radancy,
  Rippling, SmartRecruiters, LinkedIn) make it only for candidates:
  `_worth_details()` (title passes, fresh) + `_location_may_match()`.
- `career-pages.csv` is the source of truth. Columns:
  `company,tier,region,careers_url,ats,token,confidence,notes`. `ats` picks the
  fetcher (`ATS_FETCHERS` by token, or `custom` + `CUSTOM_FETCHERS`); `detect`
  probes the common ATSs. A source that errors is listed in the email footer
  (`notes` in `main()`), so a broken fetcher is visible.
- Matching (`matches()`), all title checks are whole-TOKEN (`_has_token`) except
  `ROLE_KEYWORDS`: title keyword → `_role_excluded()` (owner: never intern, co-op,
  associate, manager, junior/level-1, staff, principal) → specialisation (skipped
  for explicit frontend titles) → **smart gate**: a generic title ("Software
  Engineer II") needs `profile_evidence()` in its description; titles with an
  `EXPLICIT_TITLE_TERMS` term are decisive (incl. Meta's "Software Engineer,
  Product"); a backend language in the title with no frontend term
  (`LANGUAGE_TITLE_TERMS`: Java, .NET, ABAP…) is out; "sde" is matched as a
  whole word (`ROLE_TOKEN_KEYWORDS`) because "Dresden" contains it. Owner rules
  (2026-10-06): never QA/test titles; "automation" titles only when plainly
  frontend; a Java-type language in the title needs React/Angular/UI beside it;
  "Web 3" is crypto, not web; .NET / C# titles are out even with React;
  Angular / Vue titles need a React-family term (React, Next.js, Remix,
  Gatsby, React Native). `off_focus()` then drops descriptions that say
  backend-focused/leaning, are test-automation jobs, are Java-dominant (3+
  JVM-stack mentions, ≥2× the frontend ones; frontend-only titles exempt),
  say "backend" 3+ times with no UI work anywhere (TypeScript alone is not UI —
  Node backends use it), Angular/Vue stacks with no React-family term, and (non-frontend titles)
  2+ .NET/C# mentions → `needs_other_language()` (owner speaks English and
  Hindi only): "(German speaking)"-style titles, local-language titles
  (Entwickler, Développeur, H/F — bilingual "X / Software Developer" titles
  are left to the description), a language named within ~60 chars of a cue
  (fluent, native, C1, spoken/written…) with no "a plus" nearby and no
  "X or English", or a description written mostly in another language →
  `nationals_only()` (UAE/Gulf-citizens-only roles: "UAEN", "(UAE National)",
  Emiratisation, "open to UAE Nationals only" — plain "we support
  Emiratisation" boilerplate doesn't count) → freshness → experience (only
  requirement-shaped year counts, ≤15) → sponsorship (ignored for India) →
  location. `fit_score()` only orders. **Don't hardcode skills** — they load
  from the resume via `load_skills()` against `SKILL_VOCAB`.
- Regions: `REGION_KEYWORDS` (india, canada, eu, apac, uae) is the single list
  for both the gate and `region_for()`; longest matching place wins ("New South
  Wales" ≠ Wales). A blank location counts as unqualified remote — so a parser
  that drops locations leaks US roles as "Remote — worldwide" (Workable did:
  its widget has no `location_str`; city/country/`locations` are the fields). `REMOTE_ANYWHERE` words pass only when nothing in
  `LOCATION_EXCLUDE` hits ("Anywhere in the United States" is US). Owner is
  **not US work-authorised**.
- First check of a company (no `"<Company>:__checked__"` key in
  seen_jobs.json): its matches are shown regardless of age, once
  (`BACKFILL_DAYS`), and candidates get their detail calls too — otherwise
  long-open roles (Meta's 2025 London product req) would never be alerted.
  Expect the first run after adding many companies to be big; the email caps
  itself and attaches the full list.
- `_parse_date()` handles epoch s/ms, ISO with nanoseconds or "+0000", RFC 822,
  "… UTC", Workday "Posted 3 Days Ago". TikTok/Kula/BambooHR/Pinpoint expose no
  date: those roles surface once and `seen_jobs.json` dedupes them.
- Email: `render_html()` + `render_text()`; `_group_matches()` merges identical
  postings across cities; `explain_match()` gives the "why" line. With SMTP
  unset the bot prints the text and writes `digest_preview.html` (gitignored).
- AI-assisted development (Claude / Claude Code, Codex, Cursor, Copilot,
  Windsurf…) is part of the owner's skill set: in `BASE_SKILLS` (shown under
  "Matches") and `SUPPORTING_TERMS` (fit credit). It never gates a role.
- Source health (`check_health`, `source_health.json`, committed by CI): a
  source that listed `HEALTH_MIN_POSTINGS`+ and now returns 0 is named in the
  email footer for up to `HEALTH_ALERT_DAYS`; a 20+ board falling below 20% is
  flagged too, and so is a board of 5+ postings that all lack a location.
  Errors are reported separately. This is what catches a parser
  that a site redesign broke without raising.
- Evidence text (`_evidence_text`) drops frontend words that aren't the job:
  "work with front-end teams", role lists ("collaborate with product managers,
  front end, qa and infra engineers" — only the frontend words go, so React
  in the same sentence still counts), and hardware/compiler "sensor/analog/RF
  front-ends". Diff any rule change against a saved sweep before shipping:
  the 2026-10-06 change moved 4 of 645 sweep matches, all backend roles.
- `PRIORITY_COMPANIES` (referral network) get `REFERRAL_BONUS` and a ★.
  Dedup via `seen_jobs.json` (keys `"Company:jobid"`).
- Boards are fetched with `FETCH_WORKERS` threads. `_request()` retries 429/503
  and connection errors with backoff — Microsoft rate-limits fast paging.
- Email is deliberately plain (owner's call): unstyled HTML — headings,
  numbered list, links, no CSS or colours — plus a plain-text part.
- Finding a board for a JS-rendered careers site: open it in headless Chrome
  (Playwright, `channel="chrome"`) and log every XHR/fetch response; the job
  list is one of them. That found Uber (Oracle), Booking (Jibe), Snap
  (Workday `snap`), PhonePe (SmartRecruiters `PHONEPELIMITED`), Meta (GraphQL)
  on 2026-10-06. Playwright is a discovery tool only — fetchers use `requests`.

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
- No public source (rows marked `broken`, reason in notes): Revolut, Clio and
  Zepto (bot walls), Delta (WAF), Lockheed (Eightfold refuses), Zomato/Eternal,
  Media.net, Directi, Dream11, Deel, Remote, CoinSwitch, NK, AlphaGrep,
  HashiCorp (now IBM), noon (LinkedIn only), Kitopi (Lever board 404s), Wio,
  plus a few non-target conglomerates.
- UAE coverage (tier `8-uae`, added 2026-10-06): talabat/Instashop come through
  the Delivery Hero SmartRecruiters row. Phenom ignores its "Most recent" sort,
  so `fetch_phenom` pages everything (cap `PHENOM_MAX_POSTINGS`). Emirates'
  Avature RSS feed is the 20 OLDEST roles — use its JSON API (`fetch_emirates`).
  Revolut People job pages sit behind a Cloudflare check headless Chrome can't
  pass; the API is open. Anghami (Zenats, ~4 roles) and Emaar were skipped. LinkedIn's own row
  may get 429/999 from CI IPs; that shows up in the email footer.
- Scraped-HTML fetchers (Zalando, D. E. Shaw, Citadel, Optiver, SAP, Shopify)
  break on a redesign; they raise or return 0, and the footer names them.
- `fetch_jobs_xml()` handles Indeed-style `<source><job>` feeds (Nutanix) —
  NOT RSS despite the `?rss=true`. Ashby boards whose posting API "is disabled"
  may just use a different org name: Mistral's is `mistral.ai`.
- Paging caps: `WORKDAY_MAX_POSTINGS` / `SMARTRECRUITERS_MAX_POSTINGS` /
  `EIGHTFOLD_MAX_POSTINGS` (600). Workday reports `total` on the FIRST page only
  and rejects limit>20. Newest-first boards stop at `_cutoff()`.
- CSV `confidence` column: `ok` = fetch verified with a date + posting count in
  notes; `broken` = audited and returns 0 postings, reason in notes (do not
  re-probe blindly, read the note); `verify`/`med`/`high` = never audited.
- Tier `6-ai-startup` (192 rows, added 2026-10-05/06) came from
  `startup_careers_list.xlsx`; only companies with a live public board were
  added. To find a board, guess tokens from the name AND fetch the careers page
  and grep its HTML for ATS links (`jobs.ashbyhq.com/<t>`, `*.myworkdayjobs.com`,
  ...) — the page often uses a token you would never guess (`cleo-2`, `gigaml`).
  JS-rendered pages show no links; those stay unresolved. Short tokens collide across ATSs: `greenhouse/lovable` is an Italian
  lingerie brand, `ashby/twenty` a cyber firm, `greenhouse/parallel` a rail
  company. Check a posting's description names the company before trusting a
  guessed token.
- Audit every row with the reachability check before trusting coverage: a row can
  resolve without erroring and still return 0. That was true of 28 rows on
  2026-08-15, mostly Workday rows whose `careers_url` was a marketing page, so
  `parse_workday_url()` returned None and they skipped in silence.
- Finding a Workday host/site: POST `/wday/cxs/{tenant}/{site}/jobs`. Right
  host+tenant with a wrong SITE returns **404 (errorCode S21)**; a wrong host or
  tenant returns **422** (re-verified 2026-10-06 — this note previously had it
  backwards, which is why Autodesk/Fidelity looked unfindable). Find the wdN
  that gives 404, then brute-force the slug (`External`, `Careers`, `Ext`,
  `{Tenant}Careers`, `Professional` ...) until one returns 200.
- Idea: a `--dry-run` scoring mode that ranks matches by resume-fit strength.

## Testing
Pure functions (`matches`, `region_for`, `_role_excluded`, `profile_evidence`,
`_parse_date`, `parse_workday_url`) are unit-testable offline. Network fetchers need a live board — sanity-check against a known-good one
(e.g. Greenhouse token `stripe`) before shipping fetcher changes.
