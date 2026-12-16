import time, requests, job_alert_bot as b
for ua in (b.UA, b.BROWSER_UA):
    for u in ("https://careers.makemytrip.com/api/jobs", "https://careers.makemytrip.com/"):
        t0 = time.time()
        try:
            r = requests.get(u, headers=ua, timeout=90)
            print(u, ua["User-Agent"][:20], r.status_code, len(r.text), f"{time.time()-t0:.1f}s", r.headers.get("server"), flush=True)
        except Exception as e:
            print(u, ua["User-Agent"][:20], "ERR", str(e)[:120], f"{time.time()-t0:.1f}s", flush=True)
