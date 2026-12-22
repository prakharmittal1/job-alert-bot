import sys, json, traceback, requests
sys.argv = ["x"]
import job_alert_bot as b

RAW = [
  "https://ats.rippling.com/api/v2/board/rippling/jobs?page=0&pageSize=5",
  "https://ats.rippling.com/rippling/jobs",
  "https://www.atlassian.com/endpoint/careers/listings",
  "https://www.github.careers/api/jobs?page=1&limit=5",
  "https://careers.docusign.com/api/jobs?page=1&limit=5",
  "https://careers.costco.com/api/jobs?page=1&limit=5",
  "https://careers.amd.com/api/jobs?page=1&limit=5",
  "https://jobs.booking.com/api/jobs?page=1&limit=5",
  "https://careers.sig.com/api/jobs?page=1&limit=5",
  "https://careers-kinaxis.icims.com/jobs/search?ss=1&in_iframe=1",
  "https://globalcareers-msci.icims.com/jobs/search?ss=1&in_iframe=1",
  "https://boards-api.greenhouse.io/v1/boards/coursera/jobs",
  "https://api.smartrecruiters.com/v1/companies/Gameloft/postings?limit=5",
  "https://api.ashbyhq.com/posting-api/job-board/forto",
  "https://api.ashbyhq.com/posting-api/job-board/alephalpha",
]
for u in RAW:
    for name, h in (("bot", b.UA), ("plain", {})):
        try:
            r = requests.get(u, headers=h, timeout=25)
            hd = {k: v for k, v in r.headers.items() if k.lower() in ("server","cf-mitigated","content-type","location","cf-ray")}
            print(f"RAW {name} {r.status_code} {u} {hd} :: {r.text[:200]!r}")
        except Exception as e:
            print(f"RAW {name} ERR {u} {type(e).__name__}: {str(e)[:150]}")

rows = {r["company"]: r for r in b.load_companies()}
for c in ["Atlassian","GitHub","Docusign","Coursera","Gameloft","Forto","Aleph Alpha","Criteo","Shoppers Drug Mart / Loblaw corporate","TELUS Health","Rippling"]:
    row = rows.get(c)
    if not row:
        print("ROW missing", c); continue
    try:
        jobs = b.fetch_for_row(row)
        locs = sum(1 for j in jobs if j.get("location"))
        print(f"ROW {c}: {len(jobs)} jobs, {locs} with location; sample={json.dumps(jobs[:2])[:400]}")
    except Exception as e:
        print(f"ROW {c}: ERR {type(e).__name__}: {str(e)[:300]}")
