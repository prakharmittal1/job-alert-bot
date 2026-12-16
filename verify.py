"""CI-only: run the bot's fetchers on candidate rows; count postings and how
many sit in the owner's target regions; show India and sample titles."""
import json, re, time, concurrent.futures as cf, requests
import job_alert_bot as b
V = json.load(open("verify.json"))
b._DETAIL.max_age = None

def one(row):
    t0 = time.time()
    try:
        jobs = b.fetch_for_row(row)
    except Exception as e:
        return f"\n=== {row['company']} [{row['ats']}:{row['token']}] ERROR {str(e)[:200]}"
    regs = {}
    for j in jobs:
        for r in b.eligible_regions(j.get("location") or "", j.get("title", "")) or []:
            regs[r] = regs.get(r, 0) + 1
    fe = [j for j in jobs if re.search(r"front|full.?stack|ui |react|web", j["title"], re.I)]
    india = [j for j in jobs if re.search(r"india|bengal|bangalore|hyderabad|pune|gurgaon|gurugram|noida|mumbai|chennai|delhi", str(j.get("location")), re.I)]
    out = [f"\n=== {row['company']} [{row['ats']}:{row['token']}] {len(jobs)} postings ({time.time()-t0:.0f}s) regions={regs} india={len(india)} fe-titles={len(fe)}"]
    for j in (fe[:5] or jobs[:3]):
        out.append(f"   - {j['title'][:70]} | {str(j['location'])[:70]} | {j.get('posted')}")
    for j in india[:3]:
        out.append(f"   IN {j['title'][:70]} | {str(j['location'])[:60]}")
    return "\n".join(out)

with cf.ThreadPoolExecutor(6) as ex:
    for s in ex.map(one, V["rows"]):
        print(s, flush=True)

for code in V.get("py", []):
    print("\n>>>", code[:100].replace("\n", " "))
    try:
        exec(code, {"b": b, "re": re, "json": json, "requests": requests})
    except Exception as e:
        print("ERR", repr(e)[:300])
