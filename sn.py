import csv, time, collections, job_alert_bot as b
rows = list(csv.DictReader(open("career-pages.csv")))
row = [r for r in rows if r["company"] == "LinkedIn job search"][0]
t0 = time.time()
try:
    jobs = b.fetch_for_row(row)
except Exception as e:
    print("ERROR", e); jobs = []
print(f"\n{len(jobs)} kept postings in {time.time()-t0:.0f}s; described={sum(1 for j in jobs if j['description'])}; notes={b.RUN_NOTES}")
print(collections.Counter(next(iter(b.eligible_regions(j['location'], j['title'])), '?') for j in jobs))
print(collections.Counter(j['employer'] for j in jobs).most_common(30))
whys = [b.reject_reason(dict(j), frozenset(), 3, "high") for j in jobs]
print(collections.Counter(w or "MATCH" for w in whys).most_common())
recs = []
for j, w in zip(jobs, whys):
    if w is None:
        jj = dict(j); b.reject_reason(jj, frozenset(), 3, "high")
        recs.append(b._match_record(row, jj))
print(b.render_text(b.ranked_matches(recs)[:30]))
