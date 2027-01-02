# CLAUDE.md — Job Alert Bot

Personal bot: watches ~800 job sources (company boards, government portals,
aggregators) and emails NEW roles scoring ≥50% for a frontend-first senior
engineer moving into AI product engineering, sorted P1 India/Canada → P2
EU/UK/UAE → P3, then referral, match %, freshness. Single-file Python + a CSV
of targets; the local apply kit (`apply_kit.py`) is the one separate tool.
Owner's deadline to switch companies: 2027-05-31. Design notes and the
2027-01-01 assumptions: `ARCHITECTURE_NOTES.md`.

## Commands
- Install: `pip install -r requirements.txt`
- Run (prints digest to stdout if SMTP env unset — but it still WRITES
  seen_jobs.json, so don't use it to test): `python job_alert_bot.py`
- Test matching without touching state: `python job_alert_bot.py --dry-run
  --cache /tmp/sweep.json [--samples 10]` — judges every open posting, prints
  the ranked digest and a count of rejection reasons, writes
  digest_preview.html. `--cache` saves postings (and fetches only rows added
  since), so a rule change can be re-judged in seconds.
- Reset alert history: `rm seen_jobs.json`
- Run the offline tests: `python test_matching.py`
- Regenerate the CI skills snapshot after editing the resume (then commit it):
  `python job_alert_bot.py --dump-skills`
- Syntax check: `python -c "import ast; ast.parse(open('job_alert_bot.py').read())"`
- Apply kit (local, personal output gitignored): `python apply_kit.py sync
  [--ci 4]` (pull matches from the last CI runs' `matches-<run>` artifacts or
  the local `matches_export.json`), `queue`, `show <uid>`, `packet <uid>`,
  then `/tailor <uid>` in Claude Code writes resume.md / tailoring_diff.md /
  packet drafts from `profile/` (master_profile_v2.md + evidence.json), then
  `render <uid>` (headless-Chrome PDF + ATS check), `status <uid> Applied`
  (refuses a second application to the same role), `dashboard`.

## Architecture — prefer public JSON, scrape only where there is none
- Order of preference: an ATS's public JSON API → the JSON a company's OWN
  careers page calls (Microsoft PCSX, Apple search, Oracle HCM, Goldman GraphQL,
  TikTok, Jibe, Kula, Meta GraphQL, TurboHire, Phenom /widgets, Revolut People,
  Emirates' and Deriv's own job APIs) → data embedded in the page
  (Shopify's Remix turbo-stream, SAP's results JSON, D. E. Shaw / Zalando /
  Citadel HTML, schema.org JSON-LD for Intuit/Deel/Optiver).
  Never anything behind a login. **LinkedIn (owner, 2026-12-16, replacing the
  earlier "not a job board" rule): the "LinkedIn job search" row
  (`ats=linkedin_search`) reads LinkedIn's public, logged-out guest search
  for every employer** — frontend/full-stack keywords, one query per target
  country (random order), newest first, `LINKEDIN_SEARCH_PAGES` pages each,
  8-minute budget. LinkedIn throttles GitHub's runners at random (the same
  request 200, then 429 seconds later), so each request gets one attempt; a
  refusal skips that country after a 15-30 s pause and 6 refusals end the
  search (first live run: 72 kept, 42 matches, before stopping). The email
  is told only when a run gets nothing. Description calls are mostly refused
  too, so LinkedIn roles usually arrive without one: they score low and the
  no-sponsorship check can't run on them. No retries-with-backoff (that held
  a test run 25 min), no login — the owner offered his account and was told
  no: LinkedIn bans logged-in scraping and restricts accounts.
  PORTAL_EMPLOYER_EXCLUDE gained the aggregators/agencies/consultancies the
  first run surfaced (Jobgether, Maxwell Bond, Franklin Fitch, PwC, Tieto,
  Grid Dynamics, common UK/EU recruiters). Treated like a portal: `employer` from the card,
  portal_skip() drops staffing/IT services and companies read directly. India
  results only for employers the CSV rates top/high (or `lead` with a
  Lead/Staff/VP title). `_read_directly()`: a `broken` row isn't read
  directly unless its notes say another row covers it, so LinkedIn and the
  portals can surface Walmart, Zepto, Clio etc. The owner approved going
  past "APIs only" on 2026-10-06 to reach dream companies.
- Official government job portals (tier `9-gov-portal`, owner 2026-10-24) are
  search sources, not one company's board: the token is the keyword list
  (`|`-separated), each job adds `employer` (shown in the digest instead of
  the row name) and `via` (the step-up line: why it's open to an applicant in
  India). Germany: Bundesagentur für Arbeit (`fetch_ba_jobsuche`; v6 search +
  v4 jobdetails with the public `X-API-Key: jobboerse-jobsuche`; zeitarbeit
  and pav excluded). Canada: Job Bank with `fglo=1` = "accepts candidates
  without a Canadian work permit" (`fetch_jobbank`, HTML; `fskl=101010/101020`
  are LMIA requested/approved; searched Canada-wide by tech NOC codes
  `noc:21230,...` plus keywords — the whole internationally-open tech pool is
  only ~60 postings, mostly junior/analyst). Tier `4-canada-lmia` rows are
  employers from ESDC's quarterly Positive LMIA Employers List (open.canada.ca,
  tech NOCs 2121x-2123x, 2025Q3-2026Q1) whose own ATS board resolved and lists
  Canada roles; consultancies, banks and government were filtered out.
  Refresh from the next quarter's list the same way. Sweden: Platsbanken via the open JobTech
  JobSearch API (`fetch_jobtech`). Finland: Työmarkkinatori search POST +
  `/api/jobposting-new/v1/public/jobpostings/{id}` (`fetch_tyomarkkinatori`).
  (Portals exist only for those four countries; the UK, EU, APAC and UAE
  are covered through company boards.) Germany/Sweden/Finland have no sponsor-licence flag to filter on — any
  employer can hire through a Blue Card / work permit — so English-language
  and seniority filters do the work there. `portal_skip()` drops postings
  from companies we read directly, staffing agencies and IT-services firms
  (`PORTAL_EMPLOYER_EXCLUDE`).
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
  `company,tier,region,careers_url,ats,token,pay_tier,confidence,notes`. `ats`
  picks the fetcher (`ATS_FETCHERS` by token, or `custom` + `CUSTOM_FETCHERS`);
  `detect` probes the common ATSs. An ATS token may list several boards with
  `|` (DoorDash: `doordashusa|doordashcanada|doordashindia` — its Canada and
  India roles live on separate Greenhouse boards). `pay_tier` is
  top/high/mid/low: India roles count only at top/high (owner: 50 LPA+ for a
  senior frontend engineer; bank/financial GCCs and IT services are low); it
  also adds 0-10 to the match score and picks the "step up" line. A source that errors is listed in the email footer
  (`notes` in `main()`), so a broken fetcher is visible.
- Matching (`matches()` → `reject_reason()`, which names the rule that fired;
  owner's rules of 2026-10-24): title keyword (`ROLE_KEYWORDS`, incl.
  Broadcom-style generic "Senior Engineer"/"Staff Engineer"/"R&D Engineer")
  → `_role_excluded()` (never intern, co-op, associate, junior/level-1,
  principal, people-manager, QA/test, mobile-only incl. React Native, SQL /
  prompt / BI / low-code / "AI trainer" titles; **Staff and SDE II/III are in
  band**) → `SPECIALISATION_EXCLUDE` (ML/data/research/SRE/DevOps/hardware;
  skipped for frontend titles) → language (`needs_other_language`: English /
  Hindi only; German/Swedish/Finnish fluency or local titles are out, "a plus"
  is fine) → citizenship / security clearance
  (`needs_citizenship_or_clearance`, plus Gulf `nationals_only`) → location
  → freshness → **smart gate** (`profile_evidence` → `core_stack_hits`):
  React, TypeScript, Next.js, JavaScript or GraphQL must be a REQUIRED skill
  or core responsibility — not inside a "Nice to have"/"Preferred" block or
  sentence, not one name in a list of 3+ other languages (Google/Microsoft's
  "Java, C++, Python, JavaScript or Go"), not "work with front-end teams".
  Frontend-only titles may have it anywhere. A frontend/full-stack title
  may instead DESCRIBE frontend work without naming a framework — 3+
  distinct `frontend_work_signals` (frontend, UI, browser, components, state
  management, rendering…) in the core text (owner, 2026-10-24: Freshworks'
  "Staff Engineer - Full Stack"); generic titles still need the stack
  named. A backend title needs a UI term, not just "TypeScript". A description under
  `SHORT_DESC` only passes on a frontend/full-stack title. **AI product
  work qualifies (owner, 2027-01-01, reversing 2026-10-24's "AI words never
  qualify")**: `ai_product_qualifies()` — AI / founding / product titles
  (`AI_TITLE_TERMS`, `FOUNDING_TITLE_TERMS`) need 2+ distinct
  `ai_app_signals` (LLM, agents, RAG, MCP, evals, streaming UX, model APIs…)
  in the core text plus product/UI work; a generic title needs 3+ AND UI
  evidence, so Copilot-usage / prompt / SQL roles stay out. Before the gate,
  `is_ml_research()` drops research / training / MLOps posts (3+
  `_ML_RESEARCH_RE` signals: PyTorch, CUDA, pretraining, PhD, kernels…)
  unless the title is plainly frontend → `off_focus()` (backend-focused, Java-dominant, .NET,
  Angular/Vue without React, QA) → experience (>`EXP_HARD_MAX`=8 years out;
  unlevelled title asking ≤2 years is junior) → sponsorship (ignored for
  India) → India pay (owner, 2027-01-01): a stated salary under
  `INDIA_LPA_FLOOR` (40 LPA; `india_pay_lakhs` reads "₹45-60 LPA", "INR
  50,00,000", "1.2 Cr", ignores insurance/bonus figures) is out at any
  company; a stated 40+ passes anywhere; with none, `india_pay_ok()` —
  top/high any level, mid/lead from Lead/Staff/Founding, low and unrated
  (portals, aggregators) no. Also kept from 2026-10-06: Java-type title needs a
  frontend term, .NET titles out, "Web 3" is crypto, "sde" whole-word.
  **Score (owner, 2027-01-01): `score_breakdown()`** = role fit (title
  family + core stack + AI product signals + resume skills) 40, seniority 15,
  pay/upside 15 (pay tier, tier, stated LPA), geo tier 15 (P1 15, P2 10, NL/DE
  12, P3 4), company quality 10 (referral 10, network 8, premium/quant 8…),
  feasibility 5 (India / sponsorship / relocation 5, remote 4), minus 10 for
  CRUD/agency signals. **Hard cutoff `MATCH_MIN`=50; P3 needs `P3_MIN`=75**
  (`below_cutoff`). Below-cutoff roles aren't marked seen (re-judged next
  run). Each match carries `comp` (`comp_info`: stated pay or "Comp Unlisted
  – Verify" for India) and `flags` (`job_flags`: Visa sponsorship,
  Relocation, Remote, No sponsorship, Below target pay). **Work authorisation
  & pay targets (owner, 2027-01-02):** Indian citizen; **holds a Canadian
  work permit** (`WORK_AUTH_REGIONS` = India + Canada → full feasibility
  points), but a Canada post that says "no sponsorship" is STILL rejected —
  owner won't apply to employers that aren't sponsor-friendly; only India
  ignores sponsorship text. `PAY_TARGETS`: India ₹60 LPA, Canada CAD 150k,
  Europe/UK/remote €120k, UAE ≈ AED 480k; a stated top of range ≥ target
  earns 15 pay points, under 85% of it caps pay at 4 and flags "Below target
  pay" (no rejection; only the India 40 LPA floor rejects). The apply kit
  picks the resume contact block by region (an Asia block for India/APAC,
  another elsewhere) and fills pay/notice/work-auth answers from the private
  `profile/evidence.json` — never put those details in tracked files.
  Cross-source dedup: `job_fingerprint`
  (company+title+first location) and `canonical_url` keys in seen_jobs.json. **Don't hardcode skills** — they load from the resume via
  `load_skills()` against `SKILL_VOCAB`.
- **Geo tiers (owner, 2027-01-01): P1 India + Canada, P2 Germany/Sweden/
  Finland/`europe` (UK, IE, NL…)/UAE, P3 `apac` + `remote`** (`GEO_TIER`).
  A remote role open to India/Canada residents files under that country.
  Ingestion follows it: `fetch_all` starts P1 boards first (random within a
  tier) and the Workday lane orders referral → `row_geo_priority` (CSV
  `region`) → oldest `ok_at`.
- Regions (owner, 2026-10-25): India, Canada, Germany, Sweden, Finland, UK &
  Ireland, western/northern Europe (NL, FR, ES, PT, IT, DK, NO, BE, AT, CH,
  LU — region `europe`), Australia / Singapore / Hong Kong (`apac`) and UAE
  (`uae`), plus remote open to them. Eastern Europe incl. Poland, the Baltics,
  Greece, Malta, Cyprus and Iceland are in `LOCATION_EXCLUDE`. (2026-10-24 →
  25 only the first five were targets; UK/EU/APAC/UAE were restored with 79
  companies.) `REGION_KEYWORDS` is the single list for both the gate
  (`eligible_regions()`) and `region_for()`; longest matching place wins. Umbrella
  areas (`REMOTE_AREA_TERMS`: Europe, EMEA, DACH, Nordics, North America)
  pass only when no ineligible place sits beside them ("London, EMEA" is UK). A blank location counts as unqualified remote — so a parser
  that drops locations leaks US roles as "Remote — worldwide" (Workable did:
  its widget has no `location_str`; city/country/`locations` are the fields). `REMOTE_ANYWHERE` words pass only when nothing in
  `LOCATION_EXCLUDE` hits ("Anywhere in the United States" is US). Owner is
  **not US work-authorised**.
- **Catch-up after an outage (2026-12-16).** A board that was blocked
  (Workday bot check), erroring, or silently returning 0 used to lose every
  role posted while it was down — MAX_AGE_DAYS is 3, and TD Bank was refused
  for 9 days. `catchup_windows()` (read from source_health.json before
  `check_health` moves ok_at; `nonzero_at` when `zero_since` is set) gives a
  returning board a window of days-since-last-good-read + 1, capped at
  `CATCHUP_MAX_DAYS` (30). It flows through `_DETAIL.max_age`: detail calls,
  `_cutoff()` (newest-first paging goes back as far) and `matches()`.
  `_backfilling()` (window ≥ BACKFILL_DAYS) is what used to be "max_age is
  not None". The email names boards that came back ("Back after an
  outage…") and the bot-check note shows "(blocked N days)". This is how
  "check everything that's blocked" is met without getting past a block.
- `RECHECK` / `RECHECK_MARK`: rows that got a fetcher or a new source were
  already marked checked (a `custom` row with no fetcher returns [] without
  error, so it is marked), so they get one first check under the mark. Add
  the row and bump the mark whenever a row's source changes.
- First check of a company (no `"<Company>:<CHECKED_MARK>"` key in
  seen_jobs.json; the mark is `__checked_2027-01-01__` (bumped for the 2027-01-01 rules) — bumping it
  re-backfills every board once, done when the rules changed): its matches
  are shown regardless of age, once (`BACKFILL_DAYS`), and candidates get
  their detail calls too — otherwise
  long-open roles (Meta's 2025 London product req) would never be alerted.
  Expect the first run after adding many companies to be big; the email caps
  itself and attaches the full list.
- `_parse_date()` handles epoch s/ms, ISO with nanoseconds or "+0000", RFC 822,
  "… UTC", Workday "Posted 3 Days Ago". TikTok/Kula/BambooHR/Pinpoint expose no
  date: those roles surface once and `seen_jobs.json` dedupes them.
- Email: one list, `ranked_matches()` = geo tier → referral → match % →
  freshness. Each role: P-tier, location, match %, comp status, age, flags,
  link, core skills matched
  (`explain_match`). Referral and referral-network companies get a ⭐
  (`STAR`, owner 2026-12-16: an emoji instead of "REFERRAL"/"★ network";
  the subject counts them). The "AI boost" and "Step up" lines were dropped
  from the email on 2026-12-16 (owner); AI terms still add to the score and
  `step_up_reason` is still computed, just not printed.
  `_group_matches()` merges identical postings across cities. One resume
  (`RESUME_FILE`) for every region. With SMTP unset the bot prints the text
  and writes `digest_preview.html` (gitignored).
- AI-assisted development (Claude Code, Cursor, GitHub Copilot, Windsurf…) is
  part of the owner's skill set: in `BASE_SKILLS` and `AI_BOOST_TERMS` (score
  only). A role whose real skills are Copilot usage / prompts / SQL is out.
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
- Pay tier `lead` (owner, 2026-12-16): Visa, Goldman Sachs, JPMorgan,
  Morgan Stanley, Mastercard, Sprinklr pay 50 LPA+ in India only from
  Lead/Staff/VP (levels.fyi, in each row's notes), so their India roles count
  only with a `LEAD_LEVEL_TERMS` title. Oracle stays mid: its 50 LPA level is
  Principal MTS, which ROLE_EXCLUDE drops anyway.
- Referrals: `STRONG_REFERRALS` (Broadcom, NVIDIA, DoorDash — owner,
  2026-10-24) are starred and listed first; `REFERRAL_GROUP` extends
  the tag to Wolt and Deliveroo (DoorDash) and VMware (Broadcom).
  `REFERRAL_NETWORK` (Google, Microsoft, LinkedIn…) gets a ★ and
  `NETWORK_BONUS`. Dedup via `seen_jobs.json` (keys `"Company:jobid"`).
- Boards are fetched with `FETCH_WORKERS` threads. `_request()` paces each
  host with a random gap (`_pace`), retries 429/503 and connection errors with
  jittered exponential backoff (honouring Retry-After), and slows a host that
  rate-limited us for the rest of the run (`_slow_down`). **Bot checks
  (owner, 2027-01-02, revoking the 2026-10-25 "never defeat a block"
  policy):** `_send()` asks `FINGERPRINT_HOSTS` (Workday, Rippling) — and
  any host that answers a plain request with `cf-mitigated: challenge`
  (`_FP_LEARNED`, retried once) — through `curl_cffi` with Chrome's TLS/HTTP-2
  fingerprint (`IMPERSONATE`). A profile that is still challenged falls back
  through `IMPERSONATE_FALLBACKS` (safari, firefox, edge) and the host
  remembers the one that worked (`_FP_PROFILE`): from GitHub's runners
  Rippling refuses every Chrome profile but passes the others (probe
  2027-01-02). The bot's own User-Agent is kept (it still passes) and so is
  the pacing. Workday's maintenance page ("Workday is currently
  unavailable", 200 HTML for every tenant of a data centre — wd1 on
  Saturday 2027-01-02) raises `WorkdayMaintenance`, named as such in the
  email; catch-up reads the gap. curl_cffi is optional: without it challenged
  boards are reported as before. Still out: anything behind a login (the
  LinkedIn account rule stands — account bans). Rows marked `broken` for
  bot walls (Clio, Zepto, Confluent, Citadel, Wayfair, Sun Life, Moneris)
  were never re-tried with the fingerprint: worth a pass.
- Amazon is fetched one search per target country (`AMAZON_COUNTRIES`,
  `normalized_country_code[]`): a single global search capped at 400 was ~70%
  US and saw 5 of India's 373 software roles. ByteDance's own site uses the
  same supplier API as TikTok (`_fetch_bytedance_supplier`); `fetch_bytedance`
  skips roles also listed on lifeattiktok.com.
- Canada (owner, 2026-11-26: "all companies that hire in Canada"): ~280
  Canada employers were added 2026-11-26/27 by parallel research agents and
  verified through the bot's own fetchers. Job Bank has two rows: `noc:` =
  employers accepting candidates without a work permit (fglo=1), `any:noc:`
  = every employer (skips postings the first row already has). Keyword
  searches on Job Bank return nothing since 2026-11 — use NOC codes.
  `fetch_successfactors(host)` reads SAP SuccessFactors career sites
  (Scotiabank, TELUS, Rogers, Canada Life, Celestica, Canada Post…).
  Province codes ("London, ON, CA", "Dundas (ON)") are Canada keywords — "London,
  ON" was being filed as the UK. No fetcher yet for classic iCIMS (Kinaxis),
  UKG UltiPro (Co-operators), Dayforce HCM (WestJet, Dayforce — Cloudflare
  403 anyway), Jobvite, JazzHR, Breezy; those rows are `broken` with notes.
- BambooHR sends `atsLocation` with every value null; `fetch_bamboohr` merges
  it with `location` (reading only atsLocation blanked every BambooHR role).
- `_request()` also retries `ChunkedEncodingError` (connection reset
  mid-response — Canada Post).
- Workflow persist step never rebases the state files: it resets to the
  current origin/main and merges this run's state in (seen keys unioned,
  this run's health entries win), then pushes, up to 4 tries. A code push
  (2026-11-26) or another run's state commit (2026-12-06, a rebase conflict)
  landing mid-run used to lose the run's alert history. Checkout uses
  `ref: github.ref_name` (the branch tip) — the default, the triggering SHA,
  made a run queued behind another start from stale seen_jobs.json.
- New fetchers (2026-12-16): `fetch_icims(host)` (classic iCIMS iframe
  search `?ss=1&in_iframe=1&pr=N` + JSON-LD job pages; Kinaxis),
  `fetch_ultipro("TENANT/board-guid")` (UKG Pro LoadSearchResults POST;
  Co-operators). `fetch_sitemap_jobs` follows a sitemap index, keys by an
  id-like path segment (Criteo `/en/jobs/r21002/<slug>/`, Loblaw
  `/<slug>/job/R2000719901` — upper-cased to match Workday req ids), uses
  lastmod to skip stale roles before any page call, reads JSON-LD, and caps
  page calls at `SITEMAP_DETAILS_MAX`. Grocery "front end" titles (clerk,
  cashier, part time, department manager) are in ROLE_EXCLUDE: Loblaw's
  store roles ate the page budget. Shopify's list moved into `<script
  id="rmx-data">` JSON (Dec 2026); the turbo-stream parser is the fallback.
  `boards-api.eu.greenhouse.io` stopped resolving: a board missing from the
  US API now errors as "not found (404)" instead of a DNS error.
- Workday rows moved to another front on 2026-12-16: Manulife (Phenom
  careers.manulife.com), Criteo (careers.criteo.com sitemap). TELUS Health
  is covered by the TELUS SuccessFactors row, Loblaw Digital by the
  careers.loblaw.ca row. Checked and found Workday-only: TD (careers.td.com
  search goes to Workday), CAE, BrowserStack; Sun Life (DataDome) and
  Moneris (Cloudflare) wall their careers pages — those rely on catch-up.
- **iCIMS outage (2026-12-17).** iCIMS took its systems offline after a
  security incident (github.careers redirects to a notice). Every `jibe` /
  `icims` row (GitHub, Docusign, Costco, AMD, Booking, SIG, Kinaxis, MSCI)
  times out, fails DNS or gets an HTML fallback page; `_icims_down()` groups
  them into one email note and catch-up backfills them when iCIMS is back.
  Atlassian's list is read from its all-jobs page's embedded JSON
  (`fetch_atlassian`, careersGallery component) — no date, descriptions from
  the details page for candidates only.
- **Rippling's boards (2026-12) sit behind a Cloudflare challenge**
  (`cf-mitigated: challenge` to CI, open to a home browser). Read with the
  browser fingerprint since 2027-01-02 (423 postings on the Rippling board);
  `_other_challenged()` still groups any that stay challenged in one note.
- `check_health` skips `broken` rows (0 is expected) and doesn't flag
  sitemap boards for blank list locations (they come from each job page).
  `catchup_note` names a board as back only if it listed something
  (Workday excepted: it reads fresh pages only).
- Probing live sites: the sandbox and the Mac's shell can't reach job
  boards. Push a `probe/*` branch with a `probe.yml` workflow (push trigger,
  no secrets, contents: read) and a `probe.py` that GETs URLs / runs
  `fetch_for_row` / `dry_run` on a subset; read it with `gh run view --log`.
  Never merge the probe files into main.
- Fallback sources when there's no ATS API (2026-10-25): page-embedded data
  (`fetch_deel_careers` reads deel.com/careers' Next.js payload), Attrax
  server-rendered tiles (`fetch_attrax`, Wise), Radancy (NetApp uses `<h3>`),
  and sitemaps listing one page per role (`fetch_sitemap_jobs`, Framer:
  token `sitemap_url /careers/` — space, since `|` means several boards). Check a site's sitemap before giving up.
- Email is deliberately plain (owner's call): unstyled HTML — headings,
  numbered list, links, no CSS or colours — plus a plain-text part.
- Finding a board for a JS-rendered careers site: open it in headless Chrome
  (Playwright, `channel="chrome"`) and log every XHR/fetch response; the job
  list is one of them. That found Uber (Oracle), Booking (Jibe), Snap
  (Workday `snap`), PhonePe (SmartRecruiters `PHONEPELIMITED`), Meta (GraphQL)
  on 2026-10-06. Playwright is a discovery tool only — fetchers use `requests`.

## Conventions
- Single-file, dependency-light (`requests`, `pypdf`, plus optional
  `curl_cffi` for bot-checked hosts). No web framework.
  `apply_kit.py` (local only: queue, packets, rendering, tracker) imports the
  bot; PDFs come from the installed Chrome (`--headless --print-to-pdf`), no
  new dependency. Tailoring text is written by Claude Code on request
  (`.claude/commands/tailor.md`), never by an API call (owner, 2027-01-01).
- Greenhouse search (row `ats=greenhouse_search`, owner 2027-01-02):
  Greenhouse has no public cross-board search (MyGreenhouse needs a login),
  so `greenhouse_boards.txt` (committed) lists every board token in the
  latest Common Crawl URL index (`--gh-boards` rebuilds it, no key).
  `fetch_greenhouse_search` skips boards the CSV reads directly, reads each
  board's list with `GH_SEARCH_WORKERS` threads (`FAST_HOST_GAPS` paces the
  Greenhouse API at 0.05 s), makes a detail call only for searched titles
  in target places (`GH_SEARCH_DETAILS_MAX`), and stops at
  `GH_SEARCH_MINUTES`. A portal: `employer` = the board's name.
- Schedule (owner, 2027-01-02: applies at night, India time): cron
  `30 11,23 * * *` — 17:00 and 05:00 IST.
- Aggregators (tier `9-aggregator`, 2027-01-01): Himalayas search
  (`fetch_himalayas`, keyless, country=IN/CA/NL/DE/GB/IE/AE, salary field),
  Arbeitnow (`fetch_arbeitnow`, keyless EU feed), Adzuna (`fetch_adzuna`, off
  until `ADZUNA_APP_ID`/`ADZUNA_APP_KEY` secrets exist). They're in
  `PORTAL_FETCHERS`, so `portal_skip()` applies and each job names `employer`.
- `matches_export.json` (gitignored): this run's ≥50% matches with full JD,
  score parts, comp and flags — CI uploads it as artifact `matches-<run id>`
  (30 days); the dry run writes every current match there.
- Source health also keeps `last_run`, `status` (ok/zero/error/blocked),
  `jobs_fetched`, `http_error_count` (consecutive failing runs) and
  `consecutive_zero_runs`; 3 zero runs on a small board is an email note.
- Adding a source: write `fetch_x(token)` returning the standard dict shape, then
  register it in `ATS_FETCHERS` (or `CUSTOM_FETCHERS`).
- Workday needs host + site: add to `WORKDAY_BOARDS`, or just put the company's
  `*.myworkdayjobs.com` URL in the CSV `careers_url` — `parse_workday_url()`
  resolves it. A hyphen in the host is an underscore in the CXS tenant
  (`osv-rubicon` host → `osv_rubicon`; the hyphen 422s): `_workday_tenant()`.
- **Never commit secrets or resumes.** SMTP creds come from env vars
  (`SMTP_USER`/`SMTP_PASS`/`EMAIL_TO`). `resumes/` and `seen_jobs.json` are gitignored.
- CI can't see `resumes/` (gitignored, and the PDFs are ~5x over GitHub's 48 KB
  secret cap), so `load_skills()` falls back to the committed `resume_skills.txt`
  snapshot — skill tokens only, no PII. **It goes stale:** re-run `--dump-skills`
  and commit after any resume edit. Cloud digests therefore name the resume
  (`RESUME_FILE`) but can't attach it; local runs still attach.

## Known gaps / next up
- Grace Gong's hiring lists ("… AI COMPANIES (HIRING LIST)") put the careers
  links in her own comments; reading her comment activity needs a logged-in
  LinkedIn session. The browser-use plugin needs `uv` installed and Chrome's
  "Allow remote debugging" (chrome://inspect/#remote-debugging); without it
  LinkedIn answers 429 to every logged-out client. The sandbox also blocks
  reading Chrome's profile directly — don't work around that.
- Big-tech India GCCs without a working source (2026-10-24): Walmart Global
  Tech (its Workday tenant redirects to a maintenance page, API 422), NetApp
  (Eightfold 403), Dell (same Workday 422). Myntra, Innovaccer, Juspay,
  Chargebee, Qdrant, Aiven, Kognic, Langfuse had no public board found.
- No public source (rows marked `broken`, reason in notes): Revolut, Clio and
  Zepto (bot walls), Delta (WAF), Lockheed (Eightfold refuses), Zomato/Eternal,
  Media.net, Directi, Dream11, Deel, Remote, CoinSwitch, NK, AlphaGrep,
  HashiCorp (now IBM), noon (LinkedIn only), Kitopi (Lever board 404s), Wio,
  plus a few non-target conglomerates.
- UAE coverage (tier `8-uae`, added 2026-10-06; UAE stopped being eligible on
  2026-10-24, so rows with no India/Canada/DE/SE/FI postings were dropped): talabat/Instashop come through
  the Delivery Hero SmartRecruiters row. Phenom ignores its "Most recent" sort,
  so `fetch_phenom` pages everything (cap `PHENOM_MAX_POSTINGS`). eBay's list has no
  locations; `_phenom_location()` reads `standardised_multi_location` off the job page. Emirates'
  Avature RSS feed is the 20 OLDEST roles — use its JSON API (`fetch_emirates`).
  Revolut People job pages sit behind a Cloudflare check headless Chrome can't
  pass; the API is open. Anghami (Zenats, ~4 roles) and Emaar were skipped. LinkedIn's own row
  may get 429/999 from CI IPs; that shows up in the email footer.
- Company review (2026-12-16, owner: "more India GCCs and mainstream tech,
  prestige and high pay"): 32 rows added. India: JioStar/JioHotstar
  (Workday `jiostar` wd102), Netskope, Innovaccer (Workable
  `innovaccer-analytics`, Noida), MakeMyTrip, Urban Company, ShareChat,
  Myntra, Juspay, Target (Workday), Disney (Phenom, Bengaluru), WBD,
  Nasdaq, LSEG, MSCI (classic iCIMS). Quant: QRT, XTX, Man Group. EU/APAC:
  Checkout.com (Ashby `checkout.com`), Intercom, GoCardless, Ocado, Qonto,
  Pennylane, Dataiku, Contentsquare, Wayflyer, bunq, Squarespace, Airtable,
  Retool, Culture Amp, Linktree. AlphaGrep's real board is Greenhouse
  `alphagrepsecurities`. ServiceNow's SmartRecruiters board had emptied (2
  postings); it now reads careers.servicenow.com's Indeed-style XML feed
  (`ats=jobs_xml`, token = feed URL; 1,003 postings). No public feed (rows `broken`, reason in notes):
  Millennium (403 to CI), G-Research, Two Sigma, Starling, Skyscanner,
  Rokt. Dropped after checking: Lowe's (Phenom list is US stores), Gemini
  (US-only Greenhouse board), "Maven" on Ashby (a course marketplace).
- Top-tech sweep (owner, 2027-01-02: "all major tech companies in the top
  100, upcoming, prestigious and high pay"): ~316 names checked against the
  CSV; 27 rows added after a live fetch — Graphcore, Pigment, Alan, Mirakl,
  Proton, Farfetch, ASOS, Trainline, Netlify, Thought Machine, PhysicsX,
  Darktrace (Workday `DarktaceExternal`, sic), Strava, Substack, Patreon,
  AppLovin, GoDaddy, Yelp (Phenom), PolyAI, Improbable, Arm (classic iCIMS,
  offline), Verkada, Wayve, Box (`boxinc`), Lucid, Stability AI,
  DigitalOcean (`digitalocean98`), Wix (SmartRecruiters `Wix2`). No board
  found (careers pages JS-only or own systems): IBM, Tesla (403), Revolut,
  Monday.com, Zerodha, Zoho, Nykaa, Alibaba, Sea/Shopee, Rakuten, EA, Etsy,
  Marqeta, Bumble, Dynatrace, Sky, Bolt, Tencent, Chime — LinkedIn search
  and the Greenhouse search are their only cover. Covered by a parent row:
  DeepMind/Alphabet (Google), AWS/Twitch (Amazon), Slack (Salesforce),
  Splunk (Cisco), Activision (Microsoft), Red Hat, Tinder (Match Group).
  Not eligible: SpaceX/Anduril (US persons/clearance), Cruise (closed),
  Builder.ai (bankrupt).
- India feeds found by logging each site's XHRs in a browser (all public):
  `fetch_makemytrip` (careers.makemytrip.com/api/jobs + /api/jobDetails;
  hangs for the bot UA, so `_bget`), `fetch_urbancompany` (POST
  urbanclap.com platform-gateway getAllJobs), `fetch_sharechat`
  (sharechat.com/api/careersList; jobs open on mynexthire with a base64
  state), `fetch_spire2grow("WORKSPACE host")` (Myntra: workspaceId header,
  pages /jobs/<displayId>), `fetch_juspay` (joinus.juspay.in feed;
  opening_status false = closed). Several are Darwinbox underneath.
- `_drop_us_places()` runs before both region matchers: "Bristol, CT, USA"
  and "Dublin, OH, USA" were filed as UK/Ireland (Disney). Two-letter state
  codes count only with an explicit USA after them (IN/DE/CA are also India,
  Germany, Canada).
- Closed, not blocked (2026-12-16): Cursor ("No open positions", now Grok
  Build), xAI (careers redirect to SpaceX), Automattic (no board), Spotify
  (0 positions on lifeatspotify.com too — a pause; row kept).
- Scraped-HTML fetchers (Zalando, D. E. Shaw, Citadel, Optiver, SAP, Shopify)
  break on a redesign; they raise or return 0, and the footer names them.
- `fetch_jobs_xml()` handles Indeed-style `<source><job>` feeds (Nutanix) —
  NOT RSS despite the `?rss=true`. Ashby boards whose posting API "is disabled"
  may just use a different org name: Mistral's is `mistral.ai`.
- Paging caps: `WORKDAY_MAX_POSTINGS` / `SMARTRECRUITERS_MAX_POSTINGS` /
  `EIGHTFOLD_MAX_POSTINGS` (600). Workday reports `total` on the FIRST page only
  and rejects limit>20. A Workday board bigger than the cap is re-queried with
  its own country facet (`_workday_country_facet`, `ELIGIBLE_COUNTRIES` — every target country) —
  NVIDIA lists 2,000+ and the cap used to drop most of its 308 eligible roles. Newest-first boards stop at `_cutoff()`.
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
- Every board runs every run (owner rule, 2026-11-26) — never skip boards to
  save time. One forced exception: the Workday lane has a wall-clock budget
  (`WORKDAY_LANE_MINUTES`, 90). Every other board finishes in ~10 min, but
  while bot-check 429s were treated as rate limits (retries, backoff) an
  unbounded lane hit the 5 h step timeout on every run from 2026-11-28 to
  12-03, so no email was sent. Boards the lane doesn't reach become
  `WorkdayDeferred` (one email note; health and CHECKED_MARK untouched) and
  go first next run: referral boards always first, then the oldest
  `source_health.json` `ok_at`. `fetch_all` submits boards in a fresh random order; pauses are
  random (`BOARD_PAUSE`, per-host jitter in `_pace`). Polite pacing only: no
  proxies, disguise or challenge-solving.
- Workday pacing: `_rate_key` paces all `*.myworkdayjobs.com` hosts as one
  key (`WORKDAY_GAP_MIN`, `WORKDAY_RETRIES`) and Workday rows run in a
  one-thread lane — polite either way, though the refusals since 2026-11-16
  turned out to be a bot check, not this limit (next note). Boards read via
  sitemap + JSON-LD (`fetch_workday`, description cache `workday_cache.json`).
  Workday counts are exempt from the health drop alert; refused boards
  collapse into one email note per cause.
- **Workday's bot check (since 2026-11-16).** Most Workday 429s are not rate
  limits: Workday's Cloudflare serves a managed challenge as HTTP 429 with
  `cf-mitigated: challenge` to non-browser clients, per tenant and on and
  off (Visa refused, then fine 10 min later; Salesforce/Zendesk mostly
  fine), from GitHub's runners and a home line alike — pacing, waiting or
  another IP change nothing. Last good run 2026-11-16 04:13 UTC, first bad
  14:28, no code change between; other job tools hit it the same day
  (github.com/career-ops-hq/career-ops/issues/7182, #7785 — some now strip
  TLS ALPN to look like curl). **Since 2027-01-02 the bot sends Workday
  requests with a Chrome TLS fingerprint (curl_cffi, see `_send`) and the
  check lets them through** (tested: Broadcom 527, Visa 978, TD 1,403, CIBC
  465 from the Mac that was refused with plain requests). If a request is
  still challenged, `_request` fails it at once (no retry, no
  penalty), `fetch_workday` doesn't fall back to more calls, the lane asks
  refused boards again in up to `WORKDAY_RETRY_ROUNDS` end passes, and the
  email names them as "bot check". A real 429 (no header) still gets
  `WORKDAY_PENALTY` of silence. A Mac-side export was tried and removed
  (2026-12-06): same client, same challenge.
  **Workaround (owner, 2026-12-22): read blocked boards through LinkedIn.**
  `mark_workday_blocked()` saves `workday_blocked` per Workday row in
  source_health.json; next run `load_workday_blocked()` fills
  `WORKDAY_BLOCKED`. While a board is blocked, `portal_duplicate()` stops
  dropping that employer's LinkedIn postings, and `fetch_linkedin_search`
  first runs up to `LINKEDIN_BLOCKED_QUERIES` searches for the blocked
  companies by name (referral companies first). Those roles carry
  `LINKEDIN_BLOCKED_VIA`; main() also saves a `title:<company>:<title>` seen
  key so the same role isn't alerted again when the Workday board answers
  and catch-up reads it. Boards stop being "blocked" once the fingerprinted
  request passes. Since 2027-01-02 iCIMS rows offline on the last run
  (`icims_down`) get the same LinkedIn name searches (`_is_icims`).
- Boards with ANOTHER public front read that instead of Workday (19 moved
  on 2026-12-05): Eightfold PCSX (NVIDIA, Autodesk, PayPal, Morgan Stanley,
  HP, Micron), Phenom (Adobe, King, Cisco, Mastercard, HPE, Philips
  `global/en`, RBC, BMO, eBay) and Radancy (BlackRock, Barclays, Palo Alto
  Networks `/en`, Capital One). They report the same requisition ids as
  Workday (Eightfold `displayJobId`, Phenom `jobId`, Radancy's JSON-LD "Job
  ID"), so seen_jobs.json still dedupes. Check for such a front before
  adding a Workday row. Broadcom / VMware, Salesforce, Fidelity, Visa,
  Intel, CrowdStrike and ~50 others have none found.
  **2027-01-02: five more moved off the bot check.** Snap → careers.snap.com
  `/api/jobs` (`fetch_snap`; the site's own Elasticsearch feed, R req ids;
  descriptions from `/job?id=` pages). Nike and Intact → their Paradox
  career sites (`sitemap_jobs` on the hashed `sitemap-<hash>-en(-us).xml`,
  `/<slug>/job/R-…`, JSON-LD). Gartner → jobs.gartner.com sitemap (needs an
  XML Accept header: the bot's default JSON Accept gets 406; ids are the
  leading number of `/jobs/job/<id>-<slug>`). ecobee → careers.generac.com
  sitemap (JSON-LD `type="application/ld&#x2B;json"`, now accepted). Found
  by grepping each blocked company's careers page for ATS/Paradox links and
  reading robots.txt sitemaps; Target, Zendesk, CrowdStrike, BrowserStack,
  Blackstone, Trend Micro, Magnite, Paper, Interac, BlackBerry, CAE, Ciena,
  Samsung and Fidelity's own sites link straight to Workday (none found).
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
