"""CI-only discovery: for each company, try the public ATS APIs with guessed
tokens and grep its careers page for ATS links. Prints counts. Never on main."""
import json, re, sys, concurrent.futures as cf
import requests
import job_alert_bot as b

UA = b.BROWSER_UA
ATS_LINK = re.compile(r"""(?:https?:)?//[a-z0-9.-]*(?:greenhouse\.io|lever\.co|ashbyhq\.com|smartrecruiters\.com|myworkdayjobs\.com|eightfold\.ai|icims\.com|ultipro\.com|successfactors\.(?:com|eu)|oraclecloud\.com|jobvite\.com|recruitee\.com|personio\.(?:de|com)|teamtailor\.com|workable\.com|bamboohr\.com|darwinbox\.in|keka\.com|zohorecruit\.(?:com|in)|turbohire\.co|freshteam\.com|avature\.net|tal\.net|pinpointhq\.com|rippling\.com|gem\.com|dover\.com|wellfound\.com|hire\.trakstar\.com|applytojob\.com|jobs\.gem\.com|kula\.ai|talentbrew\.com|phenompeople\.com)[^"'<>\s\\]*""", re.I)

def get(url, **kw):
    try:
        return requests.get(url, headers={**UA, **kw.pop("headers", {})}, timeout=25, **kw)
    except Exception as e:
        return e

def count_api(kind, tok):
    try:
        if kind == "greenhouse":
            r = get(f"https://boards-api.greenhouse.io/v1/boards/{tok}/jobs")
            return len(r.json()["jobs"]) if r.status_code == 200 else None
        if kind == "lever":
            r = get(f"https://api.lever.co/v0/postings/{tok}?mode=json")
            return len(r.json()) if r.status_code == 200 and isinstance(r.json(), list) and r.json() else (0 if r.status_code == 200 else None)
        if kind == "ashby":
            r = get(f"https://api.ashbyhq.com/posting-api/job-board/{tok}")
            return len(r.json()["jobs"]) if r.status_code == 200 else None
        if kind == "smartrecruiters":
            r = get(f"https://api.smartrecruiters.com/v1/companies/{tok}/postings?limit=1")
            return r.json().get("totalFound") if r.status_code == 200 else None
        if kind == "workable":
            r = requests.post(f"https://apply.workable.com/api/v3/accounts/{tok}/jobs", json={}, headers=UA, timeout=25)
            return r.json().get("total") if r.status_code == 200 else None
    except Exception:
        return None

def one(c):
    name, toks, pages = c["name"], c.get("tokens", []), c.get("pages", [])
    lines = [f"\n##### {name}"]
    for tok in toks:
        for kind in ("greenhouse", "lever", "ashby", "smartrecruiters", "workable"):
            n = count_api(kind, tok)
            if n:
                lines.append(f"  API {kind}:{tok} -> {n}")
    for p in pages:
        r = get(p)
        if isinstance(r, Exception):
            lines.append(f"  PAGE {p} -> ERR {str(r)[:120]}")
            continue
        t = r.text
        links = sorted(set(m.group(0)[:140] for m in ATS_LINK.finditer(t)))
        ph = "PHENOM" if "data-ph-id" in t or "phApp" in t else ""
        rad = "RADANCY" if "tbcdn.talentbrew" in t or "talentbrew" in t else ""
        ef = "EIGHTFOLD" if "eightfold" in t.lower() else ""
        lines.append(f"  PAGE {p} -> {r.status_code} len={len(t)} final={r.url[:90]} {ph} {rad} {ef} cf={r.headers.get('cf-mitigated','')}")
        if links:
            lines.append("     links: " + " | ".join(links[:12]))
    return "\n".join(lines)

C = json.load(open("discover.json"))
with cf.ThreadPoolExecutor(8) as ex:
    for out in ex.map(one, C):
        print(out, flush=True)
