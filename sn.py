import csv, job_alert_bot as b
want = {"ServiceNow"}
b.load_companies = lambda: [r for r in csv.DictReader(open("career-pages.csv")) if r["company"] in want]
b.dry_run(samples=15)
