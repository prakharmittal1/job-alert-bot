import csv, re, json, requests, job_alert_bot as b
NEW = json.load(open("verify2.json"))["rows"]
want = set(NEW)
for r in csv.DictReader(open("career-pages.csv")):
    if r["company"] in want:
        try:
            jobs = b.fetch_for_row(r)
            print(f"  {r['company']}: {len(jobs)} postings; sample: {[ (j['title'][:40], str(j['location'])[:30]) for j in jobs[:2]]}", flush=True)
        except Exception as e:
            print(f"  {r['company']}: ERROR {str(e)[:150]}", flush=True)
b.load_companies = lambda: [r for r in csv.DictReader(open("career-pages.csv")) if r["company"] in want and r["ats"] != "workday"]
b.dry_run(samples=40)
t = requests.get("https://careers.servicenow.com/jobs/xml/?rss=true", headers=b.BROWSER_UA, timeout=30).text
print("\nSERVICENOW RSS", len(t), t.count("<item>"), re.findall(r"<pubDate>([^<]+)", t)[:3], re.findall(r"<title>([^<]+)", t)[1:4])
p = requests.get("https://careers.servicenow.com/jobs/?page=1&sort_by=cfml10%2Cdesc#results", headers=b.BROWSER_UA, timeout=30).text
i = p.find("/jobs/7")
print("SERVICENOW page", len(p), re.findall(r'href="(/jobs/\d+/[^"]+)"', p)[:5], repr(p[i-300:i+600]) if i > 0 else "no /jobs/7")
