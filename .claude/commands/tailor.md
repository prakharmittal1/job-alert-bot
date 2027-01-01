---
description: Tailor the resume + application packet for a queued job (apply kit)
argument-hint: <uid prefix from `python apply_kit.py queue`>
---

Tailor an application for job `$ARGUMENTS` from the apply kit. Human in the
loop: write drafts only. Never submit, email or message anyone.

1. Run `python apply_kit.py packet $ARGUMENTS` (creates or refreshes the packet
   folder) and read its `jd.md` and `brief.md`, plus `profile/master_profile_v2.md`
   and `profile/evidence.json`. If the match is under 50%, stop and say so.
2. Write `resume.md` in the packet folder, one page:
   - `# Name`, then the contact line the brief's "Use for this application"
     section gives (the Asia block for India/APAC, the other block elsewhere). Canada roles add
     "Canadian work permit holder" to that line.
   - `## Summary`: 2–3 lines written for THIS company's product and the JD's
     problems, bridging frontend depth and AI engineering. Lead with the
     archetype the brief names (master_profile_v2.md §4).
   - `## Experience`: roles in date order with `### Company — Title | Location | Dates`.
     Use only evidence.json bullets: reorder by the brief's ranking, drop
     weak ones, and reword for the JD's vocabulary. Keep every number exactly as
     in the profile. If a figure is on the profile's Verify list, use the
     conservative version.
   - `## Projects` (PRJ-1 when it helps), `## Skills` (JD-relevant first;
     only skills in the profile; working-knowledge items never as expertise),
     `## Education`.
   - ATS: plain text, standard headings, no tables, columns, icons or images.
     Put the JD's required terms in naturally where the profile backs them,
     without stuffing.
3. Honesty check, line by line: every claim must trace to a bullet id or
   profile line. No invented titles, metrics, employers, dates or
   technologies. Anything on the brief's "NOT in profile" list stays out.
   Mention an honest adjacent strength instead.
4. Write `tailoring_diff.md`: archetype chosen, summary angle, which bullets
   moved up or down and why, the JD terms covered and the ones left out
   (with reason), and any Verify-list items the resume depends on.
5. Fill `packet.md`. Keep the header and fill each section with concise,
   specific drafts (no generic filler):
   - Why this company (from the JD: product, problem, stage).
   - The complex AI/frontend system answer: pick W-SUB-1/W-SUB-2/OS-2/W-LR-2 by
     fit, in situation → architecture → trade-offs → result form.
   - Compensation, location/relocation/work authorisation, notice period,
     form address/phone: from the brief's "Use for this application" section
     (evidence.json `logistics` / `contacts`). Never state a US address as US
     work authorisation.
   - A cover note only if the role or form benefits, and a 3-line outreach
     message for a recruiter or hiring manager.
6. Run `python apply_kit.py render $ARGUMENTS`, then read the ATS report. It
   must be 1 page, show sections in order and have extractable text. Fix and
   re-render if not.
7. Report the packet folder, the PDF path, the top 3 tailoring choices and
   anything the owner must verify before applying.
