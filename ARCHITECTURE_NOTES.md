# Architecture notes — 2027-01-01 rebuild

What changed in the job bot for the owner's 2027-01-01 brief (frontend-first
senior engineer moving into AI product engineering, deadline 2027-05-31), why,
and the assumptions made. `CLAUDE.md` holds the day-to-day rules; this file
records the decisions.

## Audit findings (Phase 1)

Discovery was **not** broken. The bot already ran every 6 h in GitHub Actions
(last 5 runs green, 38–60 min), read ~760 sources through public JSON APIs,
and emailed a digest. What failed on 2027-01-01, and why:

| Failure | Sources | Root cause | Handling |
|---|---|---|---|
| Workday Cloudflare bot check (HTTP 429 + `cf-mitigated: challenge`) | 16 boards (TD, Sun Life, LSEG, Airbus, BrowserStack, Samsung…) | Workday challenges non-browser clients since 2026-11-16 | Owner policy: never get past a bot check. Catch-up windows read the backlog once a board answers; blocked boards' roles come through LinkedIn's guest search. Alternative fronts (Eightfold/Phenom/Radancy) already cover 19 companies. |
| iCIMS outage | 7 (Booking.com, Docusign, AMD, Costco, SIG, Kinaxis, MSCI) | iCIMS took its systems offline after a security incident (2026-12-17); DNS no longer resolves | Automatic catch-up when it returns |
| Rippling Cloudflare 403 | 13 (Rippling, ThoughtSpot, FreshBooks, Opendoor…) | Cloudflare block on `ats.rippling.com`, API and HTML alike | Same policy, reported in the email footer |
| Moved boards | Coursera, Arteria AI (Greenhouse 404) | Company changed ATS | Listed in the footer |
| Date-dependent test | 1 of 283 tests | Fixture `lastmod` 2026-12-15 fell outside the freshness window | Fixture dates are now relative |

So the gap was **intelligence, prioritisation and the apply workflow**, not
ingestion. The existing engine was kept and upgraded in place.

## Decisions

1. **AI product roles qualify (owner confirmed 2027-01-01).** This reverses
   2026-10-24's "AI words never qualify" rule.
   `ai_product_qualifies()` needs distinct app-layer AI signals *and* product
   or UI work, with a stricter bar for generic titles. Research, training and
   MLOps roles are rejected by `is_ml_research()`.
2. **Geo tiers (owner confirmed UK/IE → P2, AU/SG/HK → P3).** P1 India + Canada,
   P2 EU + UK/IE + UAE (NL/DE get +2 geo points), P3 APAC + worldwide remote.
   A remote role open to India/Canada residents is P1. Ingestion order follows
   the tiers. The owner rule "every board runs every run" stays, so the tier
   orders work and never skips it.
3. **Composite score, hard cutoff 50; P3 needs 75.** The weights follow the
   brief's criteria: role fit 40, seniority 15, pay/upside 15, geo 15,
   company 10, feasibility 5, CRUD/agency penalty −10. Calibrated on a live
   sweep (see "Live verification").
4. **India pay floor ₹40 LPA.** A stated salary under 40 LPA is dropped. A
   stated 40+ passes at any company. With no salary, the CSV `pay_tier`
   decides: top/high pass at any level; mid/lead pass only from
   Lead/Staff/Founding, since those companies' senior bands sit around
   30–45 LPA. Low-tier and unrated employers without a stated salary are
   dropped, as they can't be verified. Undisclosed roles that pass are tagged
   "Comp Unlisted – Verify".
4b. **Pay targets and work authorisation (owner, 2027-01-02).** Targets:
   India ₹60 LPA, Canada CAD 150k, Europe €120k, UAE similar. They score and
   flag; they don't reject (only the India 40 LPA floor does). The owner
   holds a Canadian work permit, which earns Canada roles full feasibility
   points. "No sponsorship" posts are still dropped in Canada: the owner
   only wants sponsor-friendly employers.
5. **Referral order.** Referrals now lead *within* a geo tier; the brief's
   order (Geo → Match → Freshness) comes first. Referral companies also score
   10/10 for company quality.
6. **Dedup.** Keeps the per-source id keys. Adds a fingerprint
   (company + title + first location) and a canonical-URL key, so reposts
   and portal/aggregator copies don't alert twice.
7. **Aggregators.** Only keyless public APIs were added: Himalayas (remote by
   country, full JD, salary) and Arbeitnow (EU feed). Adzuna is wired in but
   stays off until the owner adds a free key. Each job names its employer,
   and `portal_skip()` drops companies already read directly, staffing
   agencies and IT-services firms.
8. **Tailoring by Claude Code on request (owner confirmed).** No API key and
   no automatic LLM calls. `apply_kit.py` prepares the JD analysis and ranks
   the owner's real bullets; `/tailor <uid>` writes the resume, diff and
   packet; `render` makes an ATS-safe PDF with the installed Chrome and checks
   it.
9. **Privacy (the repo is public).** `profile/`, `outputs/`, `tracker.json`
   and `matches_export.json` are gitignored. The committed code never names
   the current employer. The CI artifact holds public job data and scores
   only.
10. **Alerts.** Email was already configured (SMTP secrets), so it stayed as
    the channel; the meta line now shows tier, match %, comp and flags. No
    Slack/Telegram credentials exist.
11. **Bot checks (updated 2027-01-02).** Until then the owner's policy was
    never to defeat a block, and the workaround was alternative public fronts,
    aggregators, LinkedIn guest search and catch-up windows. On 2027-01-02
    the owner revoked that policy: Workday and Rippling are now read with a
    Chrome TLS fingerprint (curl_cffi), which their Cloudflare check passes.
    Logins stay out.

## Data flow

```
career-pages.csv ──► fetch_all (P1 first; Workday lane) ──► reject_reason (hard filters,
  AI-product gate, India pay) ──► score_breakdown (0-100) ──► below_cutoff? drop
  ──► dedup (id, fingerprint, canonical URL vs seen_jobs.json) ──► email digest
  └─► matches_export.json ──(CI artifact)──► apply_kit sync ──► tracker.json
        ──► queue / dashboard ──► packet (jd.md, brief.md) ──► /tailor (resume.md,
        tailoring_diff.md, packet.md) ──► render (resume.pdf + ats_check.json)
        ──► status Applied (duplicate block)
```

## Assumptions to revisit

- FX rates in `INR_PER` are approximate (January 2027) and only used to test
  an India-remote salary against the floor.
- The 50/75 cutoffs and weights were tuned on one live sweep; re-check the
  funnel (printed as `FUNNEL:` in every run log) after a few weeks.
- `mid`-tier Indian companies at Staff level are assumed to clear 40 LPA.
- The resumes disagree on two figures (Black Friday concurrency, subscription
  GMV). The profile uses the conservative numbers and lists both under
  "Verify before use".
