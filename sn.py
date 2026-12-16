import time, requests, job_alert_bot as b
U = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
tests = [("simple India", {"keywords": "frontend", "location": "India", "start": 0}),
         ("simple Canada", {"keywords": "react", "location": "Canada", "f_TPR": "r172800", "start": 0}),
         ("company 1337", {"f_C": "1337", "keywords": "engineer", "location": "Worldwide", "start": 0}),
         ("full query UK", {"keywords": b.LINKEDIN_SEARCH_KEYWORDS, "location": "United Kingdom", "f_TPR": "r172800", "f_E": "3,4", "sortBy": "DD", "start": 0})]
for name, p in tests:
    for ua_name, ua in (("browserUA", b.BROWSER_UA), ("botUA", b.UA)):
        try:
            r = requests.get(U, params=p, headers={**ua, "Accept": "text/html"}, timeout=20)
            print(f"{name:14} {ua_name:9} {r.status_code} len={len(r.text)} cards={r.text.count('base-search-card__title')} retry-after={r.headers.get('retry-after')}", flush=True)
        except Exception as e:
            print(name, ua_name, "ERR", e, flush=True)
        time.sleep(4)
