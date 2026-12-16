import csv, time, collections, job_alert_bot as b
want = {"LinkedIn job search"}
b.load_companies_orig = b.load_companies
rows = [r for r in csv.DictReader(open("career-pages.csv"))]
t0 = time.time()
row = [r for r in rows if r["company"] == "LinkedIn job search"][0]
try:
    jobs = b.fetch_for_row(row)
except Exception as e:
    print("ERROR", e); jobs = []
print(f"{len(jobs)} kept postings in {time.time()-t0:.0f}s; notes={b.RUN_NOTES}")
print(collections.Counter(next(iter(b.eligible_regions(j['location'], j['title'])), '?') for j in jobs))
print(collections.Counter(j['employer'] for j in jobs).most_common(25))
b.load_companies = lambda: [r for r in rows if r["company"] in want]
# reuse fetched postings: judge them like the bot would
found = []
for j in jobs:
    why = b.reject_reason(dict(j), frozenset(), b.LINKEDIN_SEARCH_DAYS, "high")
    found.append(why)
print(collections.Counter(w or "MATCH" for w in found).most_common())
items = b.ranked_matches([b._match_record(row, dict(j, region=b.region_for(j['location']))) for j, w in zip(jobs, found) if w is None])
print(b.render_text(items[:25]))
