import re, requests, job_alert_bot as b
t = requests.get("https://careers.servicenow.com/jobs/xml/?rss=true", headers=b.BROWSER_UA, timeout=60).text
print(len(t)); print(t[:1500].replace("\n", " "))
tags = re.findall(r"<([a-zA-Z_]+)[ >]", t[:200000])
from collections import Counter; print(Counter(tags).most_common(25))
i = t.find("India"); print(repr(t[max(0,i-1500):i+300]))
