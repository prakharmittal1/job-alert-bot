"""Discovery probe, run in CI on a probe/* branch only. GETs a list of URLs and
runs fetchers for named rows; prints what came back. Never part of main."""
import json, re, sys, time, traceback, csv
import requests
import job_alert_bot as b

T = json.load(open("probe_targets.json"))
S = requests.Session()

def show(url, method="GET", body=None, headers=None, grep=None, n=500):
    h = {**b.BROWSER_UA, **(headers or {})}
    try:
        r = S.request(method, url, json=body, headers=h, timeout=30, allow_redirects=True)
        txt = r.text
        print(f"\n### {method} {url}\n-> {r.status_code} {r.headers.get('content-type','')} len={len(txt)} "
              f"final={r.url} cf={r.headers.get('cf-mitigated','')} server={r.headers.get('server','')}")
        if grep:
            hits = sorted(set(re.findall(grep, txt)))
            print(f"grep {grep!r}: {len(hits)} -> {hits[:40]}")
        print(txt[:n].replace("\n", " "))
    except Exception as e:
        print(f"\n### {method} {url}\n-> ERROR {e!r}"[:400])

for u in T.get("urls", []):
    if isinstance(u, str):
        show(u)
    else:
        show(**u)

rows = {r["company"]: r for r in csv.DictReader(open("career-pages.csv"))}
b._DETAIL.max_age = T.get("window")
for item in T.get("rows", []):
    row = dict(rows[item]) if isinstance(item, str) else {**rows.get(item.get("company"), {}), **item}
    t0 = time.time()
    try:
        jobs = b.fetch_for_row(row)
        print(f"\n=== ROW {row['company']} [{row.get('ats')}:{row.get('token')}] -> {len(jobs)} postings ({time.time()-t0:.0f}s)")
        show_jobs = jobs[:4] + [j for j in jobs if re.search(T.get("hl","^$"), j["title"], re.I)][:12]
        for j in show_jobs:
            print(f"   - {j['title'][:70]} | {str(j['location'])[:60]} | {j.get('posted')} | {j['url'][:90]} | desc {len(j.get('description') or '')}")
    except Exception as e:
        print(f"\n=== ROW {row['company']} -> ERROR {e!r}"[:500])

for code in T.get("py", []):
    print("\n>>> py:", code[:120].replace("\n", " "))
    try:
        exec(code, {"b": b, "S": S, "re": re, "json": json, "show": show})
    except Exception:
        traceback.print_exc(limit=2)

if T.get("dry_rows"):
    want = set(T["dry_rows"])
    b.load_companies = lambda: [r for r in csv.DictReader(open("career-pages.csv")) if r["company"] in want]
    b.dry_run(samples=15)
