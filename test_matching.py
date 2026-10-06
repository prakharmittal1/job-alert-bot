"""Offline regression cases for matches(). Run: python test_matching.py

Each case is a real title/location shape seen on a board, with the outcome the
owner wants. Add a case whenever a filter change fixes or breaks something.
"""
import sys
from datetime import datetime, timedelta, timezone

import job_alert_bot as bot

NOW = datetime.now(timezone.utc).isoformat()
FE = "We build with React, TypeScript and Next.js. 5+ years of experience."
BE = "You will build distributed Java services on Kubernetes. 5+ years of experience."

CASES = [
 # (title, location, desc, expected)
 ("Senior Frontend Engineer", "Bengaluru, India", FE, True),
 ("Software Dev Engineer II, Amazon Pay", "Bengaluru, Karnataka, IND", FE, True),
 ("SDE-II, Alexa", "Hyderabad, Telangana, IND", FE, True),
 ("SDE-1, Expansions", "Hyderabad, IND", FE, False),                # level 1
 ("Software Engineer I", "Toronto, Canada", FE, False),             # level 1
 ("Software Engineer II", "Toronto, Canada", FE, True),
 ("Member Of Technical Staff 2", "Noida", FE, True),                # MTS exempt from staff
 ("Staff Software Engineer, Frontend", "London, UK", FE, False),    # staff
 ("Senior Full-Stack Engineer, Internal Applications", "Toronto", FE, True),  # intern != internal
 ("Software Engineer Intern", "London", FE, False),
 ("Frontend Developer (Co-op)", "Waterloo, Ontario", FE, False),
 ("Full Stack Software Engineer, Associate", "London", FE, False),  # owner: no associate
 ("Engineering Manager, Web", "Berlin", FE, False),
 ("Sr Software Engineer II - Ads Manager (Front End)", "Canada - Remote (ON, AB, BC, or NS Only)", FE, True),
 ("Software Engineer - Frontend & Backend", "Dublin", FE, True),
 ("Senior Backend Engineer", "Dublin", FE, False),
 ("Software Development Engineer - Frontend Infrastructure", "Sweden, Stockholm", FE, True),
 ("Design Systems Engineer", "Amsterdam", FE, True),
 ("Senior Software Engineer", "Remote Belgium", "Mozilla shaped the internet over the last 25 years. React + TypeScript.", True),
 ("Senior Software Engineer", "Remote - UK", BE, False),           # generic title, backend description
 ("Senior Software Engineer", "Remote - UK", "", True),            # no description -> keep
 ("Senior Frontend Engineer", "Indianapolis, Indiana", FE, False), # Indiana != India
 ("Senior Frontend Engineer", "US, CA, Remote", FE, False),
 ("Senior Frontend Engineer", "Remote (US)", FE, False),
 ("Senior Frontend Engineer", "Remote - Worldwide", FE, True),
 ("Senior Frontend Engineer", "Anywhere in the United States", FE, False),
 ("Senior Frontend Engineer", "Sydney, Australia", FE, True),
 ("Senior Frontend Engineer", "Singapore", FE, True),
 ("Senior Frontend Engineer", "Dubai, UAE", FE, True),
 ("Senior Frontend Engineer", "Hong Kong", FE, True),
 ("Senior Frontend Engineer", "Tokyo, Japan", FE, False),
 ("Senior Frontend Engineer", "Chennai, Tamil Nadu, IND", FE, True),
 ("Senior Frontend Engineer", "Cambridge, UK", FE, True),
 ("Senior Frontend Engineer", "Bratislava, Slovakia", FE, True),
 ("Senior Frontend Engineer", "Remote - USA or Canada", FE, True),
 ("Senior Frontend Engineer", "London", "Applicants must be authorized to work in the U.S. without sponsorship.", False),
 ("Senior Frontend Engineer", "Bengaluru", "We do not sponsor visas. React.", True),  # India ignores sponsorship
 ("Senior Frontend Engineer", "London", "Export ... without sponsorship for an export license. React.", True),
 ("Senior Frontend Engineer", "London", "We sponsor visas but can't guarantee sponsorship for every role.", True),
 ("Senior Frontend Engineer", "London", "8+ years of professional frontend experience.", False),
 ("Senior Frontend Engineer", "London", "Clay spent 18 years at Google engineering things. 5 years experience.", True),
 ("Frontend-Entwickler (m/w/d)", "Berlin", FE, False),            # German title => German job
 ("Développeur Front-End Senior", "Paris, France", FE, False),   # French title => French job
 ("Senior Next.js Engineer", "Lisbon", FE, True),
 ("Product Engineer", "Remote - Europe", FE, True),
 ("Graduate Software Engineer", "London", FE, False),
 ("Senior Web Developer, Marketing Site", "London", FE, True),
 ("Product Marketing Manager", "London", FE, False),
 ("Web Support Engineer", "London", FE, False),
 ("Senior Software Engineer I", "Toronto, Canada", FE, True),       # senior band level 1
 ("Senior Eng/Engineer, Global Front End Planning SG Satellite", "Singapore", FE, False),
 ("Senior Engineer, GPU Front-End Integration", "Singapore", FE, False),
 ("Frontend Engineer 🚨 Urgent Hiring Immediate Joiner", "Bengaluru", FE, False),
 ("Software Developer (React) - Up to £200,000 + Bonus", "London", FE, False),
 ("Product Designer - Design Systems", "Toronto", FE, False),
 ("Senior Frontend Engineer", "Sydney, New South Wales, Australia", FE, True),
 # lower-case "react" is the verb (Confluent's template), not the library
 ("Senior Software Engineer", "Remote - UK", "Data streaming so companies can react faster. Java, Kafka.", False),
 ("Senior Software Engineer", "Remote - UK", "Our UI is built in React and GraphQL.", True),
 # working WITH frontend teams is not frontend work (Google Cloud Dataform)
 ("Senior Software Engineer", "Warsaw, Poland", "Build Go services and partner with front-end teams.", False),
 # "sde" must be a whole word: Zalando's "...Verkaufsfläche - Dresden" got in
 ("Abteilungsleiter (all genders) Verkaufsfläche - Dresden", "Dresden, Germany", "", False),
 ("SDE II, Shopping Experience", "Bengaluru, India", FE, True),
 # Meta's full-stack product role, whose page summary is too short to judge
 ("Software Engineer, Product (Singapore)", "Singapore", "Build products used by billions.", True),
 # a backend language in the title with no frontend term is a backend role
 ("Lead Software Engineer (Java)", "Pune, India", "", False),
 ("Java Development Lead _Vice President _Software Engineering", "Mumbai, India", "", False),
 ("Senior Software Engineer - SAP ABAP + Retail (all genders)", "Berlin", "", False),
 ("Full Stack Engineer Kotlin & React", "Berlin", "", True),
 ("Senior Software Engineer – Full Stack, Ruby on Rails/Python/React.js", "Bangalore, India", FE, True),
 # never QA / test / automation roles
 ("Senior Software Engineer in Test (SET)", "Toronto, Canada", FE, False),
 ("QA Automation Engineer - Web", "Pune, India", FE, False),
 ("Frontend Test Automation Engineer", "Berlin", FE, False),
 ("Software Engineer II – System Automation", "Eindhoven, Netherlands", FE, False),
 ("Sr. Frontend Software Engineer - Orchestration and Automation", "Munich, Germany", FE, True),
 ("Software Engineer, Quality Engineering", "London", FE, False),
 ("Senior Software Engineer", "London", "You will own our test automation framework. React, TypeScript.", False),
 # backend-focused or Java-dominant descriptions are out, even as full stack
 ("Senior Full Stack Engineer", "Toronto", "This role is backend-leaning; some React. 5+ years of experience.", False),
 ("Full Stack Engineer", "Pune, India", "Java, Spring Boot, Hibernate, Kafka and microservices. Some HTML.", False),
 ("Full Stack Engineer", "Pune, India", "React, TypeScript, CSS and HTML on the front end; Java and Spring behind it.", True),
 ("Software Technologist I - Java Full Stack Developer", "Bengaluru, India", FE, False),
 ("Backend Engineer, Java - Web 3 Wallet", "Singapore", FE, False),
 ("Senior Fullstack Engineer (Java + React.js)", "Bengaluru, India", FE, True),
 # Next.js (not just React) counts as the frontend half of a language title
 ("Java Developer (Next.js)", "Pune, India", FE, True),
 # .NET / C# roles are out, even with React
 (".Net/React Full Stack Developer", "Dubai, UAE", FE, False),
 ("Full Stack Engineer", "London", "C#, .NET Core and Azure behind a React UI. 5+ years of experience.", False),
 ("Senior Frontend Engineer", "London", "React UI talking to .NET services written in C#.", True),
 # Angular / Vue with no React-family framework mentioned are out
 ("Angular Developer", "Bengaluru, India", FE, False),
 ("Senior Frontend Engineer (Vue.js)", "Amsterdam", FE, False),
 ("Senior Frontend Engineer", "Amsterdam", "Our stack: Vue 3, Nuxt and TypeScript.", False),
 ("Senior Frontend Engineer", "Amsterdam", "Experience with React or Angular. TypeScript.", True),
 ("Senior React Native Engineer", "Toronto", FE, True),
 # broad developer titles stay; generic ones still need matching skills
 ("Web Developer", "London", "", True),
 ("Software Developer", "Toronto", "Build features in React and TypeScript.", True),
 ("Software Developer", "Toronto", "Java, Spring Boot, Hibernate, Kafka, microservices.", False),
 ("Applications Developer", "Pune, India", "React, TypeScript and Node.js.", True),
 # English / Hindi only: other languages required => out
 ("Software Engineer, Agent (German speaking)", "Berlin", FE, False),
 ("Account Executive, SMB, German-speaking", "Dublin", FE, False),
 ("Senior Frontend Engineer (m/w/d)", "Berlin", FE, True),           # legal marker only
 ("Senior Frontend Engineer", "Paris, France", "React and TypeScript. Fluent in both English and French (required), written and spoken.", False),
 ("Senior Frontend Engineer", "Paris, France", "React and TypeScript. French is a plus.", True),
 ("Senior Frontend Engineer", "Tokyo office, Singapore", "React. Business-level Japanese (N2) and English.", False),
 ("Senior Frontend Engineer", "Bengaluru, India", "React. Must speak Kannada with local merchants.", False),
 ("Senior Frontend Engineer", "Bengaluru, India", "React. Hindi and English speakers welcome.", True),
 ("Senior Frontend Engineer", "Berlin", "Wir suchen eine erfahrene Person für unser Team. Du arbeitest mit React und TypeScript an der Oberfläche unserer Plattform und bist für die Qualität des Codes verantwortlich. Wir bieten dir ein tolles Team, flexible Arbeitszeiten und die Möglichkeit, mit uns zu wachsen. Bei uns kannst du Verantwortung übernehmen und deine Ideen einbringen, die von der ganzen Firma gehört werden.", False),
 ("Senior Software Engineer", "London", "React UI. Export controls apply to nationals of sanctioned regions (Cuba, Iran, Ukrainian regions); see requirements.", True),
 ("Senior Software Engineer", "Berlin", "React frontend for the integration with German governmental health services.", True),
 ("Développeur(-euse) de logiciels III / Software Developer III", "Montreal, Quebec, Canada", FE, True),
 ("Full Stack Engineer (all genders)", "Munich, Germany", "React and TypeScript. Fluency in German or English.", True),
 # a frontend title stays even when the post describes the Java backend
 ("Senior Frontend Engineer", "Dublin", "React UI over Java, Spring Boot, Kafka and microservices.", True),
 # roles reserved for UAE / Gulf nationals => out; Emiratisation boilerplate stays
 ("Senior Frontend Engineer (UAEN only)", "Dubai, UAE", FE, False),
 ("UAEN Specialist UI Design (Graduate Trainee)", "Dubai, UAE", FE, False),
 ("Senior Frontend Developer (UAE National)", "Abu Dhabi, UAE", FE, False),
 ("Frontend Engineer - Emiratisation", "Dubai, UAE", FE, False),
 ("Senior Frontend Engineer", "Dubai, UAE", "React and TypeScript. This position is open to UAE Nationals only.", False),
 ("Senior Frontend Engineer", "Dubai, UAE", "React and TypeScript. We proudly support Emiratisation and welcome UAE nationals to apply.", True),
 ("Senior Frontend Engineer", "Emirates Group Headquarters, Dubai, United Arab Emirates", FE, True),
 ("Senior Frontend Engineer", "Sharjah", FE, True),
 ("Senior Frontend Engineer", "Ras Al-Khaimah", FE, True),
 # frontend named only as a team to work with, or as hardware, isn't evidence
 ("Senior Software Engineer, Trading Service", "Singapore", "Build low-latency order services in Go. Collaborate cross-functionally with product managers, front end, qa and infra engineers to get things done.", False),
 ("Senior Software Engineer", "Abu Dhabi, UAE", "Embedded C/C++ firmware on ARM Cortex-M; driver development for analog and digital sensor front-ends; Zephyr RTOS.", False),
 ("Senior Software Engineer", "Dubai, UAE", "Design, build, and operate backend services. Build new services primarily in TypeScript (Node.js) and Go. 6+ years of backend engineering experience; contribute to backend standards.", False),
 ("Senior Software Engineer", "Dubai, UAE", "Backend services in Node and TypeScript, backend APIs and backend jobs, plus the React web app that customers use.", True),
 ("Senior Software Engineer", "Toronto", "Work with designers and backend engineers to build React and TypeScript features.", True),
]


def boilerplate_cases():
    """Google prints "across the full-stack" and "beyond web search" in every
    SWE post; those two words must not carry a generic backend role."""
    template = "Take on problems across the full-stack. We go well beyond web search. "
    jobs = [{"title": f"Software Engineer III, Team {i}", "description": template + "Distributed C++.",
             "location": "Zurich, Switzerland", "posted": NOW, "id": str(i), "url": ""} for i in range(12)]
    bp = bot.boilerplate_terms(jobs)
    backend = dict(jobs[0])
    frontend = dict(jobs[0], description=template + "You will build the UI in React and TypeScript.")
    return [("template detected", bp >= {"full-stack", "web"}),
            ("backend role with only template words rejected", not bot.matches(dict(backend), bp)),
            ("frontend role from same company kept", bot.matches(dict(frontend), bp))]


def backfill_cases():
    """A company checked for the first time shows matches up to BACKFILL_DAYS
    old (once); everyone else keeps the MAX_AGE_DAYS window."""
    old = datetime.now(timezone.utc) - timedelta(days=30)
    job = {"title": "Senior Frontend Engineer", "location": "London, UK", "description": FE,
           "posted": old.isoformat(), "id": "x", "url": ""}
    return [("30-day-old role hidden in the normal window", not bot.matches(dict(job))),
            ("30-day-old role shown on a company's first check", bot.matches(dict(job), max_age=bot.BACKFILL_DAYS))]


def health_cases():
    """A board that listed postings and now lists none must be named; a source
    that was always empty, or that errored, must not."""
    health = {"Shopify": {"count": 116, "nonzero": 116, "nonzero_at": "2026-10-05", "zero_since": None},
              "Zerodha": {"count": 0, "nonzero": 0, "nonzero_at": None, "zero_since": None},
              "Snap": {"count": 200, "nonzero": 200, "nonzero_at": "2026-10-05", "zero_since": None}}
    row = lambda n: {"company": n}
    notes = bot.check_health([(row("Shopify"), [], None), (row("Zerodha"), [], None),
                              (row("Snap"), [{}] * 12, None), (row("Meta"), [], RuntimeError("x"))],
                             health, today="2026-10-06")
    text = " ".join(notes)
    week_later = bot.check_health([(row("Shopify"), [], None)], health, today="2026-10-20")
    return [("silent zero is reported", "Shopify (had 116" in text),
            ("always-empty source is not", "Zerodha" not in text),
            ("collapse is reported", "Snap 200→12" in text),
            ("errored source is left to the error note", "Meta" not in text),
            ("zero alert stops after a week", not week_later),
            ("board with no locations at all is reported",
             "Hugging Face (6)" in " ".join(bot.check_health(
                 [(row("Hugging Face"), [{"location": ""}] * 6, None)], {}, today="2026-10-06"))),
            ("board with some locations is not",
             not bot.check_health([(row("Tabby"), [{"location": ""}] * 5 + [{"location": "Dubai"}], None)],
                                  {}, today="2026-10-06"))]


def main():
    failed = 0
    for title, loc, desc, want in CASES:
        got = bot.matches({"title": title, "location": loc, "description": desc,
                           "posted": NOW, "id": "x", "url": ""})
        if got != want:
            failed += 1
            print(f"FAIL want={want} got={got}: {title!r} @ {loc!r}")
    extra = boilerplate_cases() + backfill_cases() + health_cases()
    for name, ok in extra:
        if not ok:
            failed += 1
            print(f"FAIL {name}")
    total = len(CASES) + len(extra)
    print(f"{total - failed}/{total} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
