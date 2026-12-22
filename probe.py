import sys, json
sys.argv = ["x"]
import job_alert_bot as b
jobs = b.fetch_atlassian()
print("ATL total", len(jobs), "with desc", sum(1 for j in jobs if j["description"]))
elig = [j for j in jobs if b._location_may_match(j["location"]) and b._worth_details(j["title"])]
print("ATL candidates", len(elig))
for j in elig[:8]: print("ATL", j["title"], "|", j["location"], "|", len(j["description"]), j["description"][:160].replace("\n"," "))
row = {"company":"Atlassian","ats":"custom","token":"atlassian","pay_tier":"top"}
m = [j for j in jobs if b.matches(j, row) if hasattr(b,'matches')] if False else []
