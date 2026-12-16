import csv, job_alert_bot as b
want = {"MakeMyTrip", "Disney", "JioStar (JioHotstar)"}
b.load_companies = lambda: [r for r in csv.DictReader(open("career-pages.csv")) if r["company"] in want]
b.dry_run(samples=20)
