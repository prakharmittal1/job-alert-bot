"""Offline regression cases for matches(). Run: python test_matching.py

Each case is a real title/location shape seen on a board, with the outcome the
owner wants. Add a case whenever a filter change fixes or breaks something.
"""
import json
import sys
from datetime import datetime, timedelta, timezone

import job_alert_bot as bot

NOW = datetime.now(timezone.utc).isoformat()
# a date inside every freshness window (fixtures used to hard-code December 2026)
RECENT = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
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
 ("Staff Software Engineer, Frontend", "Toronto, Canada", FE, True),  # staff is in band (2026-10-24)
 ("Principal Frontend Engineer", "Toronto, Canada", FE, False),
 ("Senior Full-Stack Engineer, Internal Applications", "Toronto", FE, True),  # intern != internal
 ("Software Engineer Intern", "Berlin", FE, False),
 ("Frontend Developer (Co-op)", "Waterloo, Ontario", FE, False),
 ("Full Stack Software Engineer, Associate", "Berlin", FE, False),  # owner: no associate
 ("Engineering Manager, Web", "Berlin", FE, False),
 ("Sr Software Engineer II - Ads Manager (Front End)", "Canada - Remote (ON, AB, BC, or NS Only)", FE, True),
 ("Software Engineer - Frontend & Backend", "Munich, Germany", FE, True),
 ("Senior Backend Engineer", "Munich, Germany", FE, False),
 ("Backend Developer (TypeScript)", "Stockholm", FE, False),
 ("Software Development Engineer - Frontend Infrastructure", "Sweden, Stockholm", FE, True),
 ("Design Systems Engineer", "Stockholm", FE, True),
 ("Senior Software Engineer", "Remote Germany", "Mozilla shaped the internet over the last 25 years. React + TypeScript.", True),
 ("Senior Software Engineer", "Remote - Canada", BE, False),        # generic title, backend description
 ("Senior Software Engineer", "Remote - Canada", "", False),        # no description, generic title -> out
 ("Senior Frontend Engineer", "Remote - Canada", "", True),         # no description, frontend title -> keep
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
 ("Senior Frontend Engineer", "Bratislava, Slovakia", FE, False),
 ("Senior Frontend Engineer", "Remote - USA or Canada", FE, True),
 ("Senior Frontend Engineer", "Berlin", "Applicants must be authorized to work in the U.S. without sponsorship.", False),
 ("Senior Frontend Engineer", "Toronto", "We do not sponsor visas. React.", False),  # owner 2027-01-02: not sponsor-friendly = out, permit or not
 ("Senior Frontend Engineer", "Bengaluru", "We do not sponsor visas. React.", True),  # India ignores sponsorship
 ("Senior Frontend Engineer", "Berlin", "Export ... without sponsorship for an export license. React.", True),
 ("Senior Frontend Engineer", "Berlin", "React. We sponsor visas but can't guarantee sponsorship for every role.", True),
 ("Senior Frontend Engineer", "Berlin", "React. 10+ years of professional frontend experience.", False),
 ("Senior Frontend Engineer", "Berlin", "React. Clay spent 18 years at Google engineering things. 5 years experience.", True),
 ("Frontend-Entwickler (m/w/d)", "Berlin", FE, False),            # German title => German job
 ("Développeur Front-End Senior", "Paris, France", FE, False),   # French title => French job
 ("Senior Next.js Engineer", "Helsinki, Finland", FE, True),
 ("Product Engineer", "Remote - Europe", FE, True),
 ("Graduate Software Engineer", "Berlin", FE, False),
 ("Senior Web Developer, Marketing Site", "Toronto", FE, True),
 ("Product Marketing Manager", "Toronto", FE, False),
 ("Web Support Engineer", "Toronto", FE, False),
 ("Senior Software Engineer I", "Toronto, Canada", FE, True),       # senior band level 1
 ("Senior Eng/Engineer, Global Front End Planning SG Satellite", "Bengaluru", FE, False),
 ("Senior Engineer, GPU Front-End Integration", "Bengaluru", FE, False),
 ("Frontend Engineer 🚨 Urgent Hiring Immediate Joiner", "Bengaluru", FE, False),
 ("Software Developer (React) - Up to £200,000 + Bonus", "Berlin", FE, False),
 ("Product Designer - Design Systems", "Toronto", FE, False),
 ("Senior Frontend Engineer", "Sydney, New South Wales, Australia", FE, True),
 # lower-case "react" is the verb (Confluent's template), not the library
 ("Senior Software Engineer", "Remote - Canada", "Data streaming so companies can react faster. Java, Kafka.", False),
 ("Senior Software Engineer", "Remote - Canada", "Our UI is built in React and GraphQL.", True),
 # working WITH frontend teams is not frontend work (Google Cloud Dataform)
 ("Senior Software Engineer", "Berlin", "Build Go services and partner with front-end teams.", False),
 # "sde" must be a whole word: Zalando's "...Verkaufsfläche - Dresden" got in
 ("Abteilungsleiter (all genders) Verkaufsfläche - Dresden", "Dresden, Germany", "", False),
 ("SDE II, Shopping Experience", "Bengaluru, India", FE, True),
 # Meta's full-stack product role, whose page summary is too short to judge
 ("Software Engineer, Product", "Toronto", "Build products used by billions.", True),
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
 ("Backend Engineer, Java - Web 3 Wallet", "Bengaluru", FE, False),
 ("Senior Fullstack Engineer (Java + React.js)", "Bengaluru, India", FE, True),
 # Next.js (not just React) counts as the frontend half of a language title
 ("Java Developer (Next.js)", "Pune, India", FE, True),
 # .NET / C# roles are out, even with React
 (".Net/React Full Stack Developer", "Pune, India", FE, False),
 ("Full Stack Engineer", "Toronto", "C#, .NET Core and Azure behind a React UI. 5+ years of experience.", False),
 ("Senior Frontend Engineer", "Toronto", "React UI talking to .NET services written in C#.", True),
 # Angular / Vue with no React-family framework mentioned are out
 ("Angular Developer", "Bengaluru, India", FE, False),
 ("Senior Frontend Engineer (Vue.js)", "Stockholm", FE, False),
 ("Senior Frontend Engineer", "Stockholm", "Our stack: Vue 3, Nuxt and TypeScript.", False),
 ("Senior Frontend Engineer", "Stockholm", "Experience with React or Angular. TypeScript.", True),
 ("Senior React Native Engineer", "Toronto", FE, False),           # mobile-only (2026-10-24)
 ("Senior Software Engineer, iOS", "Toronto", FE, False),
 ("Senior Engineer, Web & Mobile", "Toronto", FE, True),
 # broad developer titles stay; generic ones still need matching skills
 ("Web Developer", "Toronto", "", True),
 ("Software Developer", "Toronto", "Build features in React and TypeScript.", True),
 ("Software Developer", "Toronto", "Java, Spring Boot, Hibernate, Kafka, microservices.", False),
 ("Applications Developer", "Pune, India", "React, TypeScript and Node.js.", True),
 # English / Hindi only: other languages required => out
 ("Software Engineer, Agent (German speaking)", "Berlin", FE, False),
 ("Account Executive, SMB, German-speaking", "Berlin", FE, False),
 ("Senior Frontend Engineer (m/w/d)", "Berlin", FE, True),           # legal marker only
 ("Senior Frontend Engineer", "Montreal, Canada", "React and TypeScript. Fluent in both English and French (required), written and spoken.", False),
 ("Senior Frontend Engineer", "Montreal, Canada", "React and TypeScript. French is a plus.", True),
 ("Senior Frontend Engineer", "Bengaluru", "React. Business-level Japanese (N2) and English.", False),
 ("Senior Frontend Engineer", "Bengaluru, India", "React. Must speak Kannada with local merchants.", False),
 ("Senior Frontend Engineer", "Bengaluru, India", "React. Hindi and English speakers welcome.", True),
 ("Senior Frontend Engineer", "Berlin", "Wir suchen eine erfahrene Person für unser Team. Du arbeitest mit React und TypeScript an der Oberfläche unserer Plattform und bist für die Qualität des Codes verantwortlich. Wir bieten dir ein tolles Team, flexible Arbeitszeiten und die Möglichkeit, mit uns zu wachsen. Bei uns kannst du Verantwortung übernehmen und deine Ideen einbringen, die von der ganzen Firma gehört werden.", False),
 ("Senior Software Engineer", "Toronto", "React UI. Export controls apply to nationals of sanctioned regions (Cuba, Iran, Ukrainian regions); see requirements.", True),
 ("Senior Software Engineer", "Berlin", "React frontend for the integration with German governmental health services.", True),
 ("Développeur(-euse) de logiciels III / Software Developer III", "Montreal, Quebec, Canada", FE, True),
 ("Full Stack Engineer (all genders)", "Munich, Germany", "React and TypeScript. Fluency in German or English.", True),
 # a frontend title stays even when the post describes the Java backend
 ("Senior Frontend Engineer", "Munich", "React UI over Java, Spring Boot, Kafka and microservices.", True),
 # roles reserved for UAE / Gulf nationals => out; Emiratisation boilerplate stays
 ("Senior Frontend Engineer (UAEN only)", "Dubai, UAE", FE, False),
 ("UAEN Specialist UI Design (Graduate Trainee)", "Dubai, UAE", FE, False),
 ("Senior Frontend Developer (UAE National)", "Abu Dhabi, UAE", FE, False),
 ("Frontend Engineer - Emiratisation", "Dubai, UAE", FE, False),
 ("Senior Frontend Engineer", "Dubai, UAE", "React and TypeScript. This position is open to UAE Nationals only.", False),
 ("Senior Frontend Engineer", "Emirates Group Headquarters, Dubai, United Arab Emirates", FE, True),
 ("Senior Frontend Engineer", "Sharjah", FE, True),
 # frontend named only as a team to work with, or as hardware, isn't evidence
 ("Senior Software Engineer, Trading Service", "Bengaluru", "Build low-latency order services in Go. Collaborate cross-functionally with product managers, front end, qa and infra engineers to get things done.", False),
 ("Senior Software Engineer", "Bengaluru", "Embedded C/C++ firmware on ARM Cortex-M; driver development for analog and digital sensor front-ends; Zephyr RTOS.", False),
 ("Senior Software Engineer", "Toronto", "Design, build, and operate backend services. Build new services primarily in TypeScript (Node.js) and Go. 6+ years of backend engineering experience; contribute to backend standards.", False),
 ("Senior Software Engineer", "Toronto", "Backend services in Node and TypeScript, backend APIs and backend jobs, plus the React web app that customers use.", True),
 ("Senior Software Engineer", "Toronto", "Work with designers and backend engineers to build React and TypeScript features.", True),
 # --- 2026-10-24 brief ---
 # eligible: India, Canada, Germany, Sweden, Finland + remote open to them
 ("Senior Frontend Engineer", "Stockholm, Sweden", FE, True),
 ("Senior Frontend Engineer", "Helsinki", FE, True),
 ("Senior Frontend Engineer", "Germany, Munich", FE, True),
 ("Senior Frontend Engineer", "London, UK", FE, True),
 ("Senior Frontend Engineer", "Dublin, Ireland", FE, True),
 ("Senior Frontend Engineer", "Amsterdam", FE, True),
 ("Senior Frontend Engineer", "Remote - Europe", FE, True),
 ("Senior Frontend Engineer", "London, EMEA", FE, True),
 ("Senior Frontend Engineer", "Remote - North America", FE, True),
 ("Senior Frontend Engineer", "London; Berlin", FE, True),
 ("Senior Frontend Engineer", "Remote - UK", FE, True),
 # eastern Europe, the Baltics, Greece, Malta, Cyprus, Iceland are out (owner, 2026-10-25)
 ("Senior Frontend Engineer", "Warsaw, Poland", FE, False),
 ("Senior Frontend Engineer", "Prague, Czechia", FE, False),
 ("Senior Frontend Engineer", "Bucharest, Romania", FE, False),
 ("Senior Frontend Engineer", "Tallinn, Estonia", FE, False),
 ("Senior Frontend Engineer", "Athens, Greece", FE, False),
 ("Senior Frontend Engineer", "Warsaw, Poland; Berlin, Germany", FE, True),   # Berlin wins
 ("Senior Frontend Engineer", "Remote - EMEA", FE, True),
 ("Senior Frontend Engineer", "Vienna, Austria", FE, True),
 ("Senior Frontend Engineer", "London, ON, CA +2 more", FE, True),      # Ontario (SuccessFactors)
 ("Senior Frontend Engineer", "Riyadh, Saudi Arabia", FE, False),
 # AI words never qualify: the brief's "AI, Copilot, Prompt, SQL" posting
 ("Senior Software Engineer", "Bengaluru, India", "We are an AI-first team. You will use Copilot daily, write prompts for our LLM agents, and query data with SQL. Strong prompt engineering and SQL skills required. You will build AI workflows, evaluate model outputs, and tune prompts with our data team. 5+ years of experience in software development.", False),
 ("AI Trainer - React", "Remote", FE, False),
 ("Prompt Engineer", "Toronto", FE, False),
 ("SQL Developer", "Pune, India", FE, False),
 ("Software Engineer II - M365 Copilot", "Hyderabad, India", FE, True),      # builds Copilot
 # a JavaScript in a list of alternative languages is not the stack
 ("Software Engineer III", "Bengaluru, India", "Minimum qualifications: Bachelor's degree. 5 years of experience with one or more general purpose programming languages including but not limited to: Java, C/C++, C#, Objective C, Python, JavaScript, or Go. Experience with distributed systems, storage and large-scale infrastructure. You will design and build backend services that run across our data centers and keep them reliable at scale.", False),
 # React only as a nice-to-have is not a required skill
 ("Senior Software Engineer", "Toronto", "Responsibilities: build high-throughput Go and Kafka services for payments, own their reliability and on-call, and design APIs used by other teams, working closely with product and data science on pricing and risk. Requirements: 5+ years building backend systems in Go or Java; PostgreSQL. Nice to have: React, TypeScript.", False),
 ("Senior Full Stack Engineer", "Berlin", "Responsibilities: own features end to end. Requirements: 5+ years with React and TypeScript, Node.js and PostgreSQL. Nice to have: GraphQL.", True),
 # a full-stack title that describes frontend work without naming a framework (Freshworks)
 ("Staff Engineer - Full Stack", "Chennai, India", "Architect end-to-end systems, balancing distributed backend infrastructure with highly responsive, scalable frontend applications. Build backend microservices and REST APIs paired with intuitive, modular frontend application layers. Write code optimized for browser rendering efficiency. Strong understanding of frontend engineering paradigms, including component lifecycles and state management. 8+ years of experience.", True),
 # ...but a generic title still needs the stack named
 ("Senior Software Engineer", "Toronto", "Build backend microservices and REST APIs used by our frontend applications and web applications. Optimise browser rendering and component reuse with the UI team. Own reliability and on-call for these services, design their APIs, and mentor engineers. 5+ years of experience.", False),
 ("Senior GraphQL Engineer", "Toronto", "Build our GraphQL federation layer in TypeScript and Node.js.", True),
 # citizenship / clearance
 ("Senior Frontend Engineer", "Berlin", "React and TypeScript. Must be a German citizen.", False),
 ("Senior Frontend Engineer", "Ottawa, Canada", "React and TypeScript. Must be able to obtain Secret clearance.", False),
 ("Senior Frontend Engineer", "Munich", "React and TypeScript. Willingness to undergo a security vetting (Sicherheitsüberprüfung).", False),
 ("Senior Frontend Engineer", "Munich", "React and TypeScript. No security clearance required.", True),
 ("Senior Frontend Engineer (TS/SCI)", "Remote", FE, False),
 ("Senior Frontend Engineer", "Waterloo, ON, Canada", "React and TypeScript. Experience navigating compliance frameworks such as FedRAMP High, IL5, or ITAR.", True),
 # German / Swedish / Finnish fluency
 ("Senior Frontend Engineer", "Berlin", "React and TypeScript. Fluent German (C1) required.", False),
 ("Senior Frontend Engineer", "Berlin", "React and TypeScript. German is a plus.", True),
 ("Senior Frontend Engineer", "Stockholm", "React and TypeScript. Fluent Swedish, spoken and written.", False),
 ("Senior Frontend Engineer", "Berlin", "React and TypeScript. Sehr gute Deutschkenntnisse.", False),
 ("Ohjelmistokehittäjä, frontend", "Helsinki", FE, False),
 ("Systemutvecklare React", "Stockholm", FE, False),
 # seniority: unlevelled title with a junior ask; 8+ passes, 10+ does not
 ("Frontend Engineer", "Berlin", "React and TypeScript. 1+ years of experience.", False),
 ("Staff Frontend Engineer", "Berlin", "React and TypeScript. 8+ years of experience.", True),
 ("Engineering Manager, Frontend", "Berlin", FE, False),
 ("Software Engineer Manager - Billing & Payments", "Toronto", FE, False),
 ("Manager, Software Engineering - Web", "Toronto", FE, False),
 # data / ML research, SRE
 ("Research Engineer", "Toronto", FE, False),
 ("Senior Site Reliability Engineer", "Toronto", FE, False),
 ("Senior Data Engineer", "Bengaluru", FE, False),
 # Broadcom-style generic titles are judged by the description
 ("Staff Software Engineer", "IND-Hyderabad 115 IT Park Area", "This position is responsible for understanding UX designs and converting them into UI using modern frameworks. Skills required: React, Angular, Java full-stack.", True),
 ("Senior Engineer", "IND-Bangalore Electronic City - S1", "C++ firmware for storage controllers. Linux kernel drivers.", False),
 ("Mechanical Product Engineer", "India, Pune", "", False),
]


def boilerplate_cases():
    """Google prints "across the full-stack" and "beyond web search" in every
    SWE post; those two words must not carry a generic backend role."""
    template = "Take on problems across the full-stack. We go well beyond web search. "
    jobs = [{"title": f"Software Engineer III, Team {i}", "description": template + "Distributed C++.",
             "location": "Berlin, Germany", "posted": NOW, "id": str(i), "url": ""} for i in range(12)]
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
    job = {"title": "Senior Frontend Engineer", "location": "Toronto, Canada", "description": FE,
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


def pay_tier_cases():
    """India roles only at companies in the 50 LPA+ tier list; elsewhere any tier."""
    job = lambda loc: {"title": "Senior Frontend Engineer", "location": loc, "description": FE,
                       "posted": NOW, "id": "x", "url": ""}
    return [("India role at a top-tier company kept", bot.matches(job("Bengaluru, India"), pay_tier="top")),
            ("India role at a bank GCC dropped", not bot.matches(job("Bengaluru, India"), pay_tier="low")),
            ("India role at an unrated company dropped", not bot.matches(job("Pune, India"), pay_tier="")),
            ("Canada role at a bank kept", bot.matches(job("Toronto, Canada"), pay_tier="low")),
            ("India + Berlin role at a mid company filed under Germany",
             bot.matches(j := job("Bengaluru, India; Berlin, Germany"), pay_tier="mid") and j["region"] == "germany")]


AI_PRODUCT = ("We're building AI-native workflows for finance teams. You'll own LLM-powered product features "
              "end to end: agentic workflows with tool calling, RAG over customer documents, streaming chat "
              "interfaces and evals for quality. Our product is built with TypeScript, React and Node.js, "
              "and you will ship user-facing features weekly with design and product. 5+ years of experience.")
ML_RESEARCH = ("Train large models: pretraining and distributed training on GPU clusters with PyTorch and CUDA. "
               "Optimize inference kernels and quantization. PhD in machine learning with publications at "
               "NeurIPS or ICML. Work on LLM agents and RAG research. 5+ years of experience.")


def intel_cases():
    """Owner brief of 2027-01-01: AI-product roles qualify, ML research is out,
    India 40 LPA floor, >=50% composite score, geo-tier ranking, dedup, health."""
    j = lambda title, loc, desc=FE, **kw: {"title": title, "location": loc, "description": desc,
                                           "posted": NOW, "id": "x", "url": "https://x/jobs/1", **kw}
    top = {"company": "Acme", "tier": "global", "pay_tier": "top"}
    high = {"company": "Acme", "tier": "global", "pay_tier": "high"}
    low = {"company": "Acme", "tier": "5-eu", "pay_tier": "low"}

    def score(job, row):
        bot.reject_reason(job, pay_tier=row["pay_tier"])
        return bot.score_breakdown(job, row)

    fe_india = j("Senior Frontend Engineer", "Bengaluru, India")
    generic_de = j("Senior Software Engineer", "Leipzig, Germany", "You will build our customer portal. "
                   "Requirements: React. 5+ years of experience building web software for our clients. " * 3)
    remote_fe = j("Senior Frontend Engineer", "Remote")
    items = [{"company": c, "title": "t", "location": loc, "url": "", "region": r, "fit": f, "age": 1,
              "geo_tier": bot.geo_tier(r), "referral": ref}
             for c, loc, r, f, ref in [("A", "Remote", "remote", 95, False), ("B", "Berlin", "germany", 90, True),
                                       ("C", "Pune", "india", 60, False), ("D", "Toronto", "canada", 70, False)]]
    health = {}
    err = RuntimeError("500 Server Error")
    bot.check_health([({"company": "Zed"}, [], err)], health, today="2027-01-01")
    bot.check_health([({"company": "Yo"}, [], None)], health, today="2027-01-01")
    bot.check_health([({"company": "Yo"}, [], None)], health, today="2027-01-02")
    reason = lambda job, pay: bot.reject_reason(job, pay_tier=pay) or "match"
    return [
        ("AI product engineer (LLM/agents/RAG + TS product) qualifies",
         bot.matches(j("Senior AI Product Engineer", "Toronto, Canada", AI_PRODUCT), pay_tier="high")),
        ("founding engineer at an AI startup qualifies",
         bot.matches(j("Founding Engineer", "Amsterdam, Netherlands", AI_PRODUCT), pay_tier="high")),
        ("generic title with AI product work + React qualifies",
         bot.matches(j("Senior Software Engineer", "Bengaluru, India", AI_PRODUCT), pay_tier="top")),
        ("ML research / training role is out",
         reason(j("Applied AI Engineer", "Toronto, Canada", ML_RESEARCH), "top") == "ML research / model training / MLOps role"),
        ("India: stated 25-30 LPA dropped even at a top company",
         "below ₹40 LPA" in reason(j("Senior Frontend Engineer", "Pune, India", FE + " CTC: ₹25-30 LPA."), "top")),
        ("India: stated 45-60 LPA kept at an unrated employer",
         bot.matches(j("Senior Frontend Engineer", "Pune, India", FE + " Salary ₹45 - 60 LPA."), pay_tier="")),
        ("India: insurance 'lakh' is not pay",
         bot.india_pay_lakhs("Health insurance cover of ₹10 lakhs for your family.") is None),
        ("India pay parse: INR absolute range", bot.india_pay_lakhs("INR 50,00,000 - 70,00,000 per annum") == (50, 70)),
        ("India pay parse: crore", bot.india_pay_lakhs("Up to 1.2 Cr fixed") == (120, 120)),
        ("India pay parse: years are not lakhs", bot.india_pay_lakhs("5-8 years of experience") is None),
        ("years: parenthetical after 'years' (Harvey)", bot.years_required("8+ years (post-BS/MS) of frontend-focused software engineering experience") == {8}),
        ("pay target: CAD 196-270k meets the CAD 150k target (full pay points)",
         score({"title": "Senior Frontend Engineer", "location": "Toronto", "description": FE + " Compensation CAD $196,800 - $270,600"}, high)["parts"]["pay_upside"] == 15),
        ("pay target: stated EUR 70-85k in Berlin is flagged below target",
         "Below target pay" in bot.job_flags({"location": "Berlin", "description": FE + " Salary €70,000 - €85,000"}, "germany")),
        ("pay target: India 45-50 LPA flagged below the 60 LPA target, 60-75 not",
         "Below target pay" in bot.job_flags({"description": "CTC ₹45-50 LPA"}, "india")
         and "Below target pay" not in bot.job_flags({"description": "CTC ₹60-75 LPA"}, "india")),
        ("Canada: work permit scores full feasibility without a sponsorship line",
         score({"title": "Senior Frontend Engineer", "location": "Toronto", "description": FE}, high)["parts"]["feasibility"] == 5),
        ("JSON-LD: HTML-escaped type attribute (Generac)",
         bot._jsonld_from_html('<script type="application/ld&#x2B;json">{"@type":"JobPosting","title":"X"}</script>').get("title") == "X"),
        ("JSON-LD: address given as a list (Gartner), repeats dropped",
         bot._jsonld_location({"jobLocation": [{"address": [{"addressLocality": "Barcelona", "addressRegion": "Barcelona", "addressCountry": "Spain"}]}]}) == "Barcelona, Spain"),
        ("sitemap id: leading number of a slugged URL (Gartner)",
         bot._sitemap_id_title("https://jobs.gartner.com/jobs/job/108775-software-engineer-applied-ai-python/", "/jobs/job/")
         == ("108775", "Software Engineer Applied Ai Python")),
        ("sitemap id: Paradox /<slug>/job/R-97901 keeps the Workday req id (Nike)",
         bot._sitemap_id_title("https://careers.nike.com/senior-software-engineer/job/R-97901", "/job/")[0] == "R-97901"),
        ("comp: 'CAD $196,800 - $270,600' is CAD", bot.comp_info({"description": "Compensation CAD $196,800 - $270,600"}, "canada")["text"] == "CAD 196,800–270,600"),
        ("India: mid-pay Staff kept, Senior dropped",
         bot.matches(j("Staff Frontend Engineer", "Noida, India"), pay_tier="mid")
         and not bot.matches(j("Senior Frontend Engineer", "Noida, India"), pay_tier="mid")),
        ("India undisclosed salary at a high-pay company: Comp Unlisted – Verify",
         bot.comp_info(fe_india, "india")["text"] == "Comp Unlisted – Verify"),
        ("foreign-currency salary held against the floor",
         round(bot.comp_info({"salary": {"min": 60000, "max": 80000, "currency": "USD"}}, "india")["lakhs"][1]) == 68),
        ("score: P1 senior frontend at a high-pay company clears 50", score(fe_india, high)["total"] >= 60),
        ("score: generic low-pay agency-ish Germany role falls below 50",
         bot.below_cutoff(score(generic_de, low))),
        ("score: P3 remote needs an exceptional score", bot.below_cutoff(score(remote_fe, high))),
        ("score: parts sum to the total", sum(score(fe_india, top)["parts"].values()) == score(fe_india, top)["total"]),
        ("ranking: geo tier, then referral, then score",
         [m["company"] for m in bot.ranked_matches(items)] == ["D", "C", "B", "A"]),
        ("geo priority of CSV rows", [bot.row_geo_priority({"region": r}) for r in
                                      ("India/EU", "Canada", "UAE", "EU/APAC", "US", "APAC")] == [1, 1, 2, 2, 3, 3]),
        ("flags: sponsorship + relocation", bot.job_flags({"description": "We offer visa sponsorship and "
                                                           "relocation support.", "location": "Berlin"}, "germany")
         == ["Visa sponsorship", "Relocation"]),
        ("dedup: fingerprint ignores ids and case",
         bot.job_fingerprint("Acme Inc", "Senior Frontend Engineer", "Berlin, Germany; Remote")
         == bot.job_fingerprint("ACME INC", "Senior  Frontend Engineer", "berlin, germany")),
        ("dedup: canonical URL drops query and trailing slash",
         bot.canonical_url("https://Jobs.X.com/a/123/?utm=1#top") == "url:jobs.x.com/a/123"),
        ("health: error recorded with status and error count",
         health["Zed"]["status"] == "error" and health["Zed"]["http_error_count"] == 1),
        ("health: consecutive zero runs counted",
         health["Yo"]["consecutive_zero_runs"] == 2 and health["Yo"]["status"] == "zero"),
        ("language: 'with German' in the title is out",
         bot.needs_other_language("Senior Full Stack Engineer with German (f/m/x)", "")),
    ]


def apply_kit_cases():
    """Local apply kit: markdown render, duplicate-application block, queue order."""
    import apply_kit as ak
    import tempfile
    from pathlib import Path
    saved = ak.TRACKER
    ak.TRACKER = Path(tempfile.mkdtemp()) / "tracker.json"
    try:
        base = {"company": "Acme", "title": "Senior Frontend Engineer", "location": "Berlin, Germany",
                "url": "https://x", "fit": 70, "geo_tier": 2, "posted": NOW}
        t = {}
        ak.merge(t, [dict(base, uid="a1"), dict(base, uid="b2", location="Berlin, Germany"),
                     dict(base, uid="c3", fit=40), dict(base, uid="d4", geo_tier=1, fit=55)], "test")
        ak.save_tracker(t)
        ak.main(["status", "a1", "Applied"])
        try:
            ak.main(["status", "b2", "Applied"])
            blocked = False
        except SystemExit as e:
            blocked = "Blocked" in str(e)
        t = ak.load_tracker()
        added_after = {}
        ak.merge(added_after, [], "x")
        t2 = dict(t)
        ak.merge(t2, [dict(base, uid="e5")], "later")
        order = [j["uid"] for j in sorted(t.values(), key=ak.sort_key)]
        page = ak.md_to_html("# Jane Doe\nDelhi · x@y.z\n## Experience\n### Co — Eng\n- Built **fast** UI\n")
    finally:
        ak.TRACKER = saved
    return [("sub-50 match never queued", "c3" not in t),
            ("second application to the same role blocked", blocked and t["b2"]["status"] == "New"),
            ("a repost of an applied role folds into it on sync (stays Applied, no new entry)",
             "e5" not in t2 and t2["a1"]["status"] == "Applied"),
            ("queue: P1 before P2", order[0] == "d4"),
            ("resume markdown renders headings, contact line and bullets",
             "<h1>Jane Doe</h1>" in page and 'class="contact"' in page and "<li>Built <b>fast</b> UI</li>" in page)]


def workday_facet_cases():
    """NVIDIA nests its country facet under locationMainGroup; pick the eligible ids."""
    facets = [{"facetParameter": "jobFamilyGroup", "values": [{"id": "a", "descriptor": "Engineering"}]},
              {"facetParameter": "locationMainGroup", "values": [
                  {"facetParameter": "locationHierarchy1", "values": [
                      {"id": "in", "descriptor": "India"}, {"id": "us", "descriptor": "United States"},
                      {"id": "de", "descriptor": "Germany"}]}]}]
    got = bot._workday_country_facet(facets)
    cities = [{"facetParameter": "locationMainGroup", "values": [
        {"facetParameter": "locations", "values": [
            {"id": "sg", "descriptor": "Singapore"}, {"id": "hk", "descriptor": "Hong Kong"},
            {"id": "pune", "descriptor": "Pune, India"}, {"id": "dub", "descriptor": "Dublin, Ireland"},
            {"id": "arl", "descriptor": "Arlington, Virginia"}]}]}]
    city_got = bot._workday_country_facet(cities)
    return [("nested country facet found", got == {"locationHierarchy1": ["in", "de"]}),
            ("city-level facet keeps every target city (Mastercard)",
             city_got == {"locations": ["sg", "hk", "pune", "dub"]}),
            ("no country facet -> {}", bot._workday_country_facet(facets[:1]) == {})]


def portal_cases():
    """Government-portal postings: staffing / IT-services employers are skipped,
    real employers kept; the digest shows the employer, not the portal."""
    keep = {"employer": "Vizzlo", "via": "Germany's federal job portal"}
    row = {"company": "Germany job portal (Bundesagentur für Arbeit)", "tier": "9-gov-portal", "pay_tier": ""}
    job = {"title": "Senior Frontend Engineer", "location": "Leipzig, Germany", "description": FE,
           "posted": NOW, "id": "x", "url": "", **keep}
    rec = bot._match_record(row, dict(job, region="germany"))
    return [("recruiter skipped", bot.portal_skip({"employer": "Qlose Recruitment & Consulting AB", "via": "x"})),
            ("IT services skipped", bot.portal_skip({"employer": "Infosys Technologies (Sweden) AB", "via": "x"})),
            ("blank employer skipped", bot.portal_skip({"employer": "", "via": "x"})),
            ("real employer kept", not bot.portal_skip(keep)),
            ("digest names the employer", rec["company"] == "Vizzlo"),
            ("step-up says why it's open to you", rec["step_up"].startswith("Germany's federal job portal")),
            ("below-cutoff roles kept in the export, apart from jobs", _export_below(rec))]


def _export_below(rec):
    import tempfile, json
    from pathlib import Path
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "m.json"
        bot.write_export([], {}, path=path, below=[rec])
        data = json.loads(path.read_text())
    return data["jobs"] == [] and [j["company"] for j in data["below_cutoff"]] == ["Vizzlo"]


def workday_sitemap_cases():
    """Workday's siteMap.xml URLs carry place, title and req id; the req id
    must match the API's bulletFields so seen_jobs keys don't change."""
    xml = ('<urlset><url><loc>https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/'
           'India-Bengaluru/Senior-Frontend-Engineer---Omniverse_JR2030662</loc></url>'
           '<url><loc>https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/'
           '2-Locations/Staff-Software-Engineer_JR2031000</loc></url></urlset>')
    class R:
        text = xml
    real = bot._request
    bot._request = lambda *a, **k: R()
    try:
        jobs = bot._workday_sitemap("nvidia.wd5.myworkdayjobs.com", "NVIDIAExternalCareerSite")
    finally:
        bot._request = real
    return [("sitemap: two postings", len(jobs) == 2),
            ("sitemap: req id kept", jobs[0]["id"] == "JR2030662"),
            ("sitemap: title from slug", jobs[0]["title"] == "Senior Frontend Engineer Omniverse"),
            ("sitemap: place from slug", jobs[0]["location"] == "India, Bengaluru"),
            ("sitemap: multi-site flagged for details", jobs[1]["location"] == "2 Locations"),
            ("sitemap: job page url", jobs[0]["url"].endswith("/en-US/NVIDIAExternalCareerSite/job/India-Bengaluru/Senior-Frontend-Engineer---Omniverse_JR2030662"))]


def reason_cases():
    """The digest's rejection reasons name the rule that fired."""
    j = lambda t, loc, d: {"title": t, "location": loc, "description": d, "posted": NOW, "id": "x", "url": ""}
    r = bot.reject_reason
    return [("location reason", r(j("Senior Frontend Engineer", "Warsaw, Poland", FE)).startswith("location")),
            ("smart-gate reason", "required or core skill" in r(j("Senior Software Engineer", "Toronto", BE + " " * 300))),
            ("match has no reason", r(j("Senior Frontend Engineer", "Toronto", FE)) is None)]


def catchup_cases():
    """A board back from an outage is judged over the whole gap since its last
    good read, capped; a silent 0 counts from its last nonzero day."""
    rows = [{"company": c} for c in ("Fine", "TD Bank", "Spotify", "Ancient", "New", "NoHealth")]
    health = {"Fine": {"ok_at": "2026-12-15"},
              "TD Bank": {"ok_at": "2026-12-07"},
              "Spotify": {"ok_at": "2026-12-16", "zero_since": "2026-12-09", "nonzero_at": "2026-12-08"},
              "Ancient": {"ok_at": "2026-08-01"},
              "New": {"ok_at": "2026-12-01"}}
    known = {"Fine", "TD Bank", "Spotify", "Ancient", "NoHealth"}
    w = bot.catchup_windows(rows, known, health, today="2026-12-16")
    job = {"title": "Senior Frontend Engineer", "posted": None}
    old = (bot.datetime.now(bot.timezone.utc) - bot.timedelta(days=8)).isoformat()
    bot._DETAIL.max_age = 10
    try:
        wide_cutoff = (bot.datetime.now(bot.timezone.utc) - bot._cutoff()).days
        wide_details = bot._worth_details("Senior Frontend Engineer", old)
        not_backfill = not bot._backfilling()
    finally:
        bot._DETAIL.max_age = None
    normal_cutoff = (bot.datetime.now(bot.timezone.utc) - bot._cutoff()).days
    results = [({"company": "TD Bank", "ats": "workday"}, [], None), ({"company": "Spotify"}, [], RuntimeError("x"))]
    note = bot.catchup_note(results, w)
    # a non-Workday board still listing 0 is not "back" (Atlassian, 2026-12-21)
    still_zero = bot.catchup_note([({"company": "Atlassian", "ats": "custom"}, [], None)], {"Atlassian": 6})
    return [("catch-up: board read yesterday gets none", "Fine" not in w),
            ("catch-up: Workday board blocked 9 days reads 10", w.get("TD Bank") == 10),
            ("catch-up: silent zero counts from last nonzero day", w.get("Spotify") == 9),
            ("catch-up: capped", w.get("Ancient") == bot.CATCHUP_MAX_DAYS),
            ("catch-up: unknown (first check) board left to backfill", "New" not in w),
            ("catch-up: no health record, no window", "NoHealth" not in w),
            ("catch-up: newest-first paging goes back with it", wide_cutoff >= 11 and normal_cutoff <= 6),
            ("catch-up: detail calls cover the gap", wide_details and not_backfill),
            ("catch-up: 8-day-old role passes a 10-day window",
             bot.is_fresh({"posted": old}, 10) and not bot.is_fresh({"posted": old})),
            ("catch-up: chronic block shows its age", bot._days_down("TD Bank", health, today="2026-12-16") == " (blocked 9 days)"
             and bot._days_down("Fine", health, today="2026-12-16") == ""),
            ("catch-up: note names only boards that came back",
             len(note) == 1 and "TD Bank (10 days)" in note[0] and "Spotify" not in note[0]),
            ("catch-up: a board still at 0 isn't named as back", still_zero == [])]


def workday_lane_cases():
    """The Workday lane: referral boards first, least recently fetched next,
    boards past the deadline deferred (not errors), a pause after a streak
    of 429s, and the deferral note in the email."""
    import requests
    rows = [{"company": c, "ats": "workday"} for c in ("Old", "Fresh", "NVIDIA", "Never", "Late")]
    health = {"Old": {"ok_at": "2026-11-01"}, "Fresh": {"ok_at": "2026-12-03"},
              "Late": {"ok_at": "2026-12-04"}}
    order = [r["company"] for _, r in bot._workday_priority(list(enumerate(rows)), health)]
    clock, calls, sleeps = [0.0], [], []

    def fake_fetch(r, first, catchup=None):
        calls.append(r["company"])
        clock[0] += 100
        resp = requests.Response()
        resp.status_code, resp.url = 429, "https://x.wd1.myworkdayjobs.com/s/siteMap.xml"
        return r, [], requests.HTTPError("429", response=resp)

    saved = bot._fetch_row, bot.time.time, bot.time.sleep
    bot._fetch_row, bot.time.time = fake_fetch, lambda: clock[0]
    bot.time.sleep = lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s))
    try:
        results = [None] * len(rows)
        items = bot._workday_priority(list(enumerate(rows)), health)
        bot._workday_lane(items, set(), results, deadline=250)
    finally:
        bot._fetch_row, bot.time.time, bot.time.sleep = saved
    deferred = [r["company"] for r, _, e in results if isinstance(e, bot.WorkdayDeferred)]
    notes = bot.error_notes(results)
    return [("lane: referral first, then never/oldest", order[:3] == ["NVIDIA", "Never", "Old"]),
            ("lane: freshest last", order[-1] == "Late"),
            ("lane: runs until the deadline", calls == ["NVIDIA", "Never", "Old"]),
            ("lane: pause after 3 refusals, capped at deadline", sleeps and clock[0] <= 300),
            ("lane: rest deferred", sorted(deferred) == ["Fresh", "Late"]),
            ("lane: one deferral note", sum("not reached" in n for n in notes) == 1
             and not any("Couldn't check Fresh" in n for n in notes))]


def workday_penalty_cases():
    """A Workday 429 silences the Workday key for WORKDAY_PENALTY before the
    retry (Cloudflare keeps refusing while requests keep coming)."""
    import requests
    codes, sleeps, clock = [429, 200], [], [1000.0]
    def fake(method, url, **kw):
        r = requests.Response(); r.status_code = codes.pop(0); r.url = url
        return r
    saved = (bot._send, bot.time.time, bot.time.sleep, dict(bot._HOST_NEXT), dict(bot._HOST_GAP))
    bot._send, bot.time.time = fake, lambda: clock[0]
    bot.time.sleep = lambda x: (sleeps.append(x), clock.__setitem__(0, clock[0] + x))
    try:
        r = bot._request("GET", "https://visa.wd5.myworkdayjobs.com/visa/siteMap.xml")
    finally:
        (bot._send, bot.time.time, bot.time.sleep) = saved[:3]
        bot._HOST_NEXT.clear(); bot._HOST_NEXT.update(saved[3])
        bot._HOST_GAP.clear(); bot._HOST_GAP.update(saved[4])
    return [("penalty: retried after 429", r.status_code == 200),
            ("penalty: waited >= 90 s before retry", max(sleeps or [0]) >= 90)]


def workday_challenge_cases():
    """A Cloudflare challenge (429 + cf-mitigated: challenge) fails at once:
    one request, no retry or penalty wait, reported as a bot check."""
    import requests
    calls, sleeps = [], []
    def fake(method, url, **kw):
        calls.append(url)
        r = requests.Response(); r.status_code = 429; r.url = url
        r.headers["cf-mitigated"] = "challenge"
        return r
    saved = (bot._send, bot.time.sleep, dict(bot._HOST_NEXT), dict(bot._HOST_GAP))
    bot._send = fake
    bot.time.sleep = lambda x: sleeps.append(x)
    err = None
    try:
        bot._request("GET", "https://broadcom.wd1.myworkdayjobs.com/External_Career/siteMap.xml")
    except requests.HTTPError as e:
        err = e
    finally:
        bot._send, bot.time.sleep = saved[:2]
        bot._HOST_NEXT.clear(); bot._HOST_NEXT.update(saved[2])
        bot._HOST_GAP.clear(); bot._HOST_GAP.update(saved[3])
    notes = bot.error_notes([({"company": "Broadcom"}, [], err)])
    return [("challenge: one request only", len(calls) == 1),
            ("challenge: no penalty wait", not any(x >= 90 for x in sleeps)),
            ("challenge: not counted as rate limit", err is not None and not bot._workday_rate_limited(err)),
            ("challenge: own email note", any("bot check" in n and "Broadcom" in n for n in notes))]


def curl_message_cases():
    """curl_cffi errors read as plain words in the email footer."""
    import job_alert_bot as bot
    out = []
    for raw, want in [
        ("Failed to perform, curl: (28) Operation timed out after 25001 milliseconds with ", "Operation timed out after 25001 milliseconds"),
        ("Failed to perform, curl: (6) Could not resolve host: x.icims.com. See https://curl.se/libcurl/c/libcurl-errors.html first for more details.", "Could not resolve host: x.icims.com"),
        ("", "connection failed"),
    ]:
        got = bot._curl_message(Exception(raw))
        out.append((f"curl message {want[:30]!r} (got {got!r})", got == want))
    return out


def fingerprint_cases():
    """Bot checks (owner, 2027-01-02): Workday/Rippling go out with a browser
    fingerprint; any other host that challenges plain requests is asked once
    more that way and remembered; a curl_cffi 4xx still raises requests.HTTPError."""
    import requests, types
    plain, fp = [], []
    class FakeResp:
        def __init__(self, code, url, hdr=None):
            self.status_code, self.url, self.headers = code, url, hdr or {}
    def plain_req(method, url, **kw):
        plain.append(url)
        r = requests.Response(); r.status_code = 403; r.url = url
        r.headers["cf-mitigated"] = "challenge"
        return r
    def fp_req(method, url, **kw):
        fp.append((url, kw.get("impersonate")))
        return FakeResp(404 if "missing" in url else 200, url)
    fake = types.SimpleNamespace(request=fp_req, exceptions=types.SimpleNamespace(
        Timeout=TimeoutError, RequestException=OSError))
    saved = (bot._cffi, bot.requests.request, bot.time.sleep, set(bot._FP_LEARNED),
             dict(bot._HOST_NEXT), dict(bot._HOST_GAP))
    bot._cffi, bot.requests.request, bot.time.sleep = fake, plain_req, lambda x: None
    err = None
    try:
        wd = bot._request("GET", "https://visa.wd5.myworkdayjobs.com/visa/siteMap.xml")
        other = bot._request("GET", "https://jobs.example.org/api/list")
        again = bot._request("GET", "https://jobs.example.org/api/next")
        try:
            bot._request("GET", "https://ats.rippling.com/api/v2/board/missing/jobs")
        except requests.HTTPError as e:
            err = e
        bot._cffi = None
        no_lib = bot._fingerprinted("https://visa.wd5.myworkdayjobs.com/x")
    finally:
        (bot._cffi, bot.requests.request, bot.time.sleep) = saved[:3]
        bot._FP_LEARNED.clear(); bot._FP_LEARNED.update(saved[3])
        bot._HOST_NEXT.clear(); bot._HOST_NEXT.update(saved[4])
        bot._HOST_GAP.clear(); bot._HOST_GAP.update(saved[5])
    return [("fingerprint: Workday never tries plain requests", wd.status_code == 200
             and not any("myworkdayjobs" in u for u in plain)),
            ("fingerprint: impersonates a browser", fp[0][1] == bot.IMPERSONATE),
            ("fingerprint: challenged host retried once", other.status_code == 200
             and plain.count("https://jobs.example.org/api/list") == 1),
            ("fingerprint: learned host skips plain next time", again.status_code == 200
             and "https://jobs.example.org/api/next" not in plain),
            ("fingerprint: curl_cffi 4xx raises requests.HTTPError",
             err is not None and err.response.status_code == 404),
            ("fingerprint: off without curl_cffi", no_lib is False)]


def fingerprint_profile_cases():
    """A profile that is challenged (Chrome on Rippling from CI) falls back to
    the next one, and the host remembers the one that worked."""
    import types
    tried = []
    class R:
        def __init__(self, code, hdr): self.status_code, self.headers, self.url = code, hdr, "u"
    def req(method, url, impersonate=None, **kw):
        tried.append(impersonate)
        return R(403, {"cf-mitigated": "challenge"}) if impersonate.startswith("chrome") else R(200, {})
    fake = types.SimpleNamespace(request=req, exceptions=types.SimpleNamespace(Timeout=TimeoutError, RequestException=OSError))
    saved = (bot._cffi, dict(bot._FP_PROFILE))
    bot._cffi = fake
    try:
        r1 = bot._send("GET", "https://ats.rippling.com/api/v2/board/x/jobs")
        first = list(tried); tried.clear()
        r2 = bot._send("GET", "https://ats.rippling.com/api/v2/board/y/jobs")
    finally:
        bot._cffi = saved[0]; bot._FP_PROFILE.clear(); bot._FP_PROFILE.update(saved[1])
    return [("profile: falls back past a challenged Chrome", r1.status_code == 200 and first == ["chrome", "safari"]),
            ("profile: remembers what worked for the host", r2.status_code == 200 and tried == ["safari"])]


def workday_maintenance_cases():
    """Workday's "currently unavailable" page is reported as maintenance, not
    as a JSON error."""
    import types
    page = types.SimpleNamespace(status_code=200, url="u", headers={"content-type": "text/html"},
                                 text="<html><title>Workday is currently unavailable.</title></html>")
    saved = (bot._send, bot.time.sleep, dict(bot._HOST_NEXT))
    bot._send, bot.time.sleep = (lambda method, url, **kw: page), (lambda x: None)
    err = None
    try:
        bot._request("GET", "https://sprinklr.wd1.myworkdayjobs.com/careers/siteMap.xml")
    except Exception as e:
        err = e
    finally:
        bot._send, bot.time.sleep = saved[:2]; bot._HOST_NEXT.clear(); bot._HOST_NEXT.update(saved[2])
    notes = bot.error_notes([({"company": "Broadcom"}, [], err), ({"company": "Visa"}, [], err)])
    return [("workday maintenance: named as such", isinstance(err, bot.WorkdayMaintenance) and "wd1" in str(err)),
            ("workday maintenance: one grouped note", len(notes) == 1 and "Broadcom, Visa" in notes[0])]


def icims_linkedin_cases():
    """Offline iCIMS boards (Booking, AMD…) are searched on LinkedIn by name,
    like Workday boards behind the bot check; they drop out once back."""
    import requests
    rows = [{"company": "Booking.com", "ats": "jibe", "confidence": "ok"},
            {"company": "AMD", "ats": "jibe", "confidence": "ok"},
            {"company": "GitHub", "ats": "jibe", "confidence": "broken"}]
    health = {}
    bot.mark_workday_blocked([(rows[0], [], requests.ConnectionError("dns")),
                              (rows[1], [{"id": 1}], None)], health)
    saved = set(bot.WORKDAY_BLOCKED)
    try:
        blocked = set(bot.load_workday_blocked(rows, health))
    finally:
        bot.WORKDAY_BLOCKED.clear(); bot.WORKDAY_BLOCKED.update(saved)
    return [("icims: down board marked", health["Booking.com"].get("icims_down") is True),
            ("icims: working board not marked", health["AMD"].get("icims_down") is False),
            ("icims: down board gets a LinkedIn search", blocked == {bot._norm_company("Booking.com")})]


def greenhouse_search_cases():
    """Greenhouse search: reads listed boards except those the CSV covers,
    keeps searched titles in target places, describes them, names the employer."""
    import tempfile, types
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    boards = {"acmeco": [{"id": 1, "title": "Senior Frontend Engineer", "location": {"name": "Toronto, ON, Canada"},
                          "absolute_url": "https://job-boards.greenhouse.io/acmeco/jobs/1", "first_published": now,
                          "company_name": "AcmeCo"},
                         {"id": 2, "title": "Account Executive", "location": {"name": "Toronto"}, "first_published": now},
                         {"id": 3, "title": "Senior Frontend Engineer", "location": {"name": "Austin, TX, USA"},
                          "first_published": now}],
              "stripe": [{"id": 9, "title": "Senior Frontend Engineer", "location": {"name": "Dublin"}, "first_published": now}]}
    calls = []
    def fake(method, url, **kw):
        calls.append(url)
        tok = url.split("/boards/")[1].split("/")[0]
        if url.endswith("/jobs"):
            data = {"jobs": boards.get(tok, [])}
        else:
            data = {"content": "&lt;p&gt;React and TypeScript&lt;/p&gt;"}
        return types.SimpleNamespace(json=lambda: data, status_code=200)
    f = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False); f.write("acmeco\nstripe\n"); f.close()
    saved = (bot._request, bot.GREENHOUSE_BOARDS_FILE, bot._gh_direct_tokens)
    bot._request, bot.GREENHOUSE_BOARDS_FILE = fake, bot.Path(f.name)
    bot._gh_direct_tokens = lambda: {"stripe"}
    try:
        jobs = bot.fetch_greenhouse_search()
    finally:
        bot._request, bot.GREENHOUSE_BOARDS_FILE, bot._gh_direct_tokens = saved
    return [("gh search: one candidate (title + target place)", [j["id"] for j in jobs] == ["acmeco:1"]),
            ("gh search: employer from company_name", jobs and jobs[0]["employer"] == "AcmeCo"),
            ("gh search: described", jobs and "React" in jobs[0]["description"]),
            ("gh search: skips boards read directly", not any("/boards/stripe/" in u for u in calls))]


def source_fix_cases():
    """Board-address fixes of 2026-12-14: hyphenated Workday tenants and
    eBay's Phenom locations."""
    ebay = {"title": "Lead Full Stack Engineer", "location": "", "multi_location": [],
            "cityStateCountry": "", "standardised_multi_location": [
                {"standardisedMapQueryLocation": "Toronto,Ontario,Canada", "standardisedCity": "Toronto"}]}
    loc = bot._phenom_location(ebay)
    return [("workday tenant: hyphen -> underscore", bot._workday_tenant("osv-rubicon.wd5.myworkdayjobs.com") == "osv_rubicon"),
            ("workday tenant: plain unchanged", bot._workday_tenant("td.wd3.myworkdayjobs.com") == "td"),
            ("phenom: standardised location read", loc == "Toronto, Ontario, Canada"),
            ("phenom: standardised location is eligible", bool(bot.eligible_regions(loc))),
            ("phenom: object multi_location read as a place", bot._phenom_location(
                {"multi_location": [{"country": "Canada", "cityStateCountry": "Toronto, Ontario, Canada",
                                     "locationName": "Toronto, Canada"}], "cityStateCountry": ""})
                == "Toronto, Ontario, Canada"),
            ("phenom: usual fields still read", bot._phenom_location(
                {"multi_location": ["Bengaluru, Karnataka, India"], "cityStateCountry": "Bengaluru, Karnataka, India"})
                == "Bengaluru, Karnataka, India")]


def blocked_source_cases():
    """Fixes of 2026-12-16 for sources that were failing: Shopify's rmx-data
    JSON, sitemap boards keyed by requisition id (Criteo, Loblaw) behind a
    sitemap index, classic iCIMS, UltiPro, and a dead Greenhouse board."""
    import requests

    class R:
        def __init__(self, text="", js=None):
            self.text, self._js = text, js
        def json(self):
            return self._js

    shop = ('<script type="application/json" id="brochure-analytics">{"dux":{}}</script>'
            '<script type="application/json" id="rmx-data">{"h":{"x":{"props":{"roles":['
            '{"id":"9f16","title":"Senior Frontend Developer","location":"Remote - Americas",'
            '"locations":["Remote - Americas","Remote - Europe"],"href":"/careers/senior-frontend_9f16",'
            '"description":"Build <b>React</b> apps"},{"id":"9f16","title":"dup","href":"/careers/x"},'
            '{"slug":"product","label":"Build the product"}]}}}}</script>')
    index = '<sitemapindex><sitemap><loc>https://c.example/sitemap-abc-en.xml</loc></sitemap></sitemapindex>'
    child = ('<urlset><url><loc>https://c.example/senior-software-engineer-react/job/R2000719901</loc>'
             f'<lastmod>{RECENT}T10:00:00+00:00</lastmod></url>'
             '<url><loc>https://c.example/meat-clerk-part-time-day/job/R2000700000</loc>'
             f'<lastmod>{RECENT}T10:00:00+00:00</lastmod></url>'
             '<url><loc>https://c.example/senior-frontend-engineer/job/R2000600000</loc>'
             '<lastmod>2025-01-01T00:00:00+00:00</lastmod></url></urlset>')
    page = ('<script type="application/ld+json">{"@type":"JobPosting","title":"Senior Software Engineer, React",'
            '"datePosted":"2026-12-14","description":"<p>React</p>","jobLocation":{"address":'
            '{"addressLocality":"Toronto","addressRegion":"ON","addressCountry":"CA"}}}</script>')
    icims = ('<li class="iCIMS_JobCardItem"><span class="sr-only field-label">Location</span>\n<span >\nCA-ON-Ottawa</span>'
             '<a href="https://careers-x.icims.com/jobs/35590/senior-frontend-developer/job?in_iframe=1" class="iCIMS_Anchor">'
             '<h3 >\nSenior Frontend Developer</h3></a></li> Page 1 of 1')
    ulti = {"totalCount": 1, "opportunities": [{"Id": "3a8e", "Title": "Senior Front End Developer",
            "RequisitionNumber": "DEV001", "PostedDate": "2026-12-15T00:00:00Z", "BriefDescription": "React",
            "Locations": [{"Address": {"City": "Guelph", "State": {"Code": "ON"}, "Country": {"Name": "Canada"}}}]}]}
    calls = []

    def fake(method, url, **kw):
        calls.append(url)
        if "shopify.com" in url:
            return R(shop)
        if url.endswith("/sitemap.xml"):
            return R(index)
        if "sitemap-abc" in url:
            return R(child)
        if "/job/R2000719901" in url:
            return R(page)
        if "icims.com/jobs/search" in url:
            return R(icims)
        if "icims.com/jobs/35590" in url:
            return R(page)
        if "ultipro" in url:
            return R(js=ulti)
        if "eu.greenhouse" in url:
            raise requests.ConnectionError("Failed to resolve")
        resp = requests.Response()
        resp.status_code, resp.url = 404, url
        raise requests.HTTPError("404", response=resp)

    saved = bot._request
    bot._request = fake
    try:
        shopify = bot.fetch_shopify()
        sm = bot.fetch_sitemap_jobs("https://c.example/sitemap.xml /job/")
        ic = bot.fetch_icims("careers-x.icims.com")
        ul = bot.fetch_ultipro("COO5000COOP/1633-guid")
        try:
            bot.fetch_greenhouse("gone")
            gh = ""
        except Exception as e:
            gh = str(e)
    finally:
        bot._request = saved
    by = {j["id"]: j for j in sm}
    fe = by.get("R2000719901", {})
    return [("shopify: roles read from rmx-data JSON, deduped", len(shopify) == 1
             and shopify[0]["url"].endswith("/careers/senior-frontend_9f16")
             and "Remote - Europe" in shopify[0]["location"]),
            ("sitemap: index followed, req id kept as job id", set(by) == {"R2000719901", "R2000700000", "R2000600000"}),
            ("sitemap: title guessed from the slug before /job/", by["R2000700000"]["title"] == "Meat Clerk Part Time Day"),
            ("sitemap: JSON-LD fills title, place, date", fe.get("title") == "Senior Software Engineer, React"
             and "Toronto" in fe.get("location", "") and fe.get("posted") == "2026-12-14"),
            ("sitemap: stale lastmod gets no page call", not any("R2000600000" in u for u in calls)),
            ("sitemap: non-candidate title gets no page call", not any("R2000700000" in u for u in calls)),
            ("sitemap: criteo-style /r21002/<slug>/ id",
             bot._sitemap_id_title("https://careers.criteo.com/en/jobs/r21002/finance-operations-associate/", "/en/jobs/")
             == ("R21002", "Finance Operations Associate")),
            ("sitemap: framer-style slug id unchanged",
             bot._sitemap_id_title("https://www.framer.com/careers/staff-product-engineer", "/careers/")
             == ("staff-product-engineer", "Staff Product Engineer")),
            ("icims: card read, details from JSON-LD", len(ic) == 1 and ic[0]["id"] == "35590"
             and ic[0]["posted"] == "2026-12-14" and "Toronto" in ic[0]["location"]),
            ("ultipro: opportunity read", len(ul) == 1 and ul[0]["id"] == "DEV001"
             and ul[0]["location"].startswith("Guelph, ON, Canada") and "opportunityId=3a8e" in ul[0]["url"]),
            ("greenhouse: dead board says not found, not a DNS error", "not found (404)" in gh)]


def india_feed_cases():
    """2026-12-16 India feeds: MakeMyTrip, Urban Company, ShareChat, Myntra
    (Spire2Grow), Juspay — shapes as the live APIs returned them."""
    class R:
        def __init__(self, js):
            self._js = js
            self.text = json.dumps(js)
        def json(self):
            return self._js
    mmt = {"allJobs": [{"job_id": "a68e", "job_title": "Senior Software Engineer I (Frontend)",
                        "location": ["Bangalore, Karnataka, India (Bangalore_MMT)"], "location_country": "India",
                        "post_on_careers_page": 1, "job_created_timestamp": "08-10-2025 16:17:50",
                        "experience_from": "4", "experience_to": "7"},
                       {"job_id": "zz", "job_title": "Hidden", "location": [], "post_on_careers_page": 0}]}
    mmt_d = {"data": {"job_decription": "&lt;p&gt;React and TypeScript&lt;/p&gt;"}}
    uc = {"jobs": [{"job_id": "6d41", "job_title": "Senior Frontend Engineer", "location_city": "Gurgaon",
                    "location": "Gurgaon, Haryana, India", "job_description": "<p>React</p>"}]}
    sc = {"data": {"careersList": [{"title": "Engineering", "data": [
        {"requisitionId": 2520, "requisitionTitle": "SDE III - Frontend", "officeLocationNames": ["Bangalore"],
         "yrsOfExpMin": 5, "yrsOfExpMax": 8, "createdDate": 1797320080932, "employmentType": "full_time"},
        {"requisitionId": 2516, "requisitionTitle": "Promo Editor", "officeLocationNames": ["India"],
         "employmentType": "contract"}]}]}}
    sp = {"total": 1, "entities": [{"id": "r_8164", "displayId": "959429501", "jobTitle": "Senior Software Engineer - UI",
          "requiredExperienceInMonths": {"from": 48, "to": 84},
          "jobLocation": [{"fqLocationName": "Bangalore, Karnataka, India"}],
          "jobPosting": {"startDate": 1797407929000}, "jobDescription": "<b>React</b>"}]}
    js = {"allJobs": [{"job_id": "DEV-FE02", "job_title": "Software Development Engineer Frontend",
                       "job_location": "Mumbai", "is_global": False, "opening_status": True, "job_type": "Full-Time",
                       "experience_year": 3, "job_description_career": "React"},
                      {"job_id": "DEV-FE01", "job_title": "Software Development Engineer Frontend",
                       "job_location": "Bangalore", "opening_status": False},
                      {"job_id": "DEV-FE09", "job_title": "Software Development Engineer Frontend",
                       "job_location": "Bangalore", "opening_status": True, "job_type": "Intern"}]}
    seen = []

    def fake(method, url, **kw):
        seen.append((method, url, kw.get("headers", {}).get("workspaceId")))
        if "makemytrip.com/api/jobs" in url:
            return R(mmt)
        if "jobDetails" in url:
            return R(mmt_d)
        if "getAllJobs" in url:
            return R(uc)
        if "careersList" in url:
            return R(sc)
        if "spire2grow" in url:
            return R(sp)
        if "juspay" in url:
            return R(js)
        raise AssertionError(url)

    saved = bot._request
    bot._request = fake
    bot._DETAIL.max_age = bot.BACKFILL_DAYS        # a first check: every open role
    try:
        m, u, c = bot.fetch_makemytrip(), bot.fetch_urbancompany(), bot.fetch_sharechat()
        y, j = bot.fetch_spire2grow("MYNTRA-93as3 jobs.myntra.com"), bot.fetch_juspay()
    finally:
        bot._request = saved
        bot._DETAIL.max_age = None
    return [("makemytrip: careers-page roles only, date parsed, details read",
             len(m) == 1 and m[0]["url"].endswith("/opportunity/a68e/senior-software-engineer-i-frontend")
             and bot._parse_date(m[0]["posted"]).year == 2025 and "React" in m[0]["description"]
             and m[0]["location"].startswith("Bangalore, Karnataka, India")),
            ("makemytrip: experience range reaches the description", "4-7 years" in m[0]["description"]),
            ("urbancompany: list read with its description", u[0]["url"].endswith("jobDetail?id=6d41")
             and bot.eligible_regions(u[0]["location"], u[0]["title"]) == {"india"}),
            ("sharechat: mynexthire link carries the requisition id",
             '"reqId":2520' in bot.base64.b64decode(c[0]["url"].split("p=")[1]).decode()),
            ("sharechat: contract role marked, so ROLE_EXCLUDE drops it", c[1]["title"].endswith("(Contract)")
             and bot._role_excluded(c[1]["title"])),
            ("spire2grow: workspace header sent, job page by displayId",
             any(w == "MYNTRA-93as3" for _, _, w in seen) and y[0]["url"] == "https://jobs.myntra.com/jobs/959429501"
             and "4-7 years" in y[0]["description"]),
            ("region: US Bristol/Dublin are not the UK/Ireland",
             not bot.eligible_regions("Bristol, CT, USA; New York, NY, USA")
             and not bot.eligible_regions("Bristol, Connecticut, United States of America")
             and not bot.eligible_regions("Dublin, OH, USA")),
            ("region: real Bristol/Dublin and IN/DE/CA codes kept",
             bot.eligible_regions("Bristol, UK") == {"europe"} and bot.eligible_regions("Dublin, Ireland") == {"europe"}
             and bot.eligible_regions("Bengaluru, KA, IN") == {"india"} and bot.eligible_regions("Berlin, DE") == {"germany"}
             and bot.region_for("Toronto, ON, CA") == "canada"),
            ("manager abbreviation 'Mgr' is a people-manager title",
             bot._role_excluded("Mgr, Software Engineering") and not bot._role_excluded("Senior Product Software Engineer I")),
            ("juspay: closed roles dropped, interns marked, city gets India",
             [x["id"] for x in j] == ["DEV-FE02", "DEV-FE09"] and j[0]["location"] == "Mumbai, India"
             and bot._role_excluded(j[1]["title"]))]


def format_tier_linkedin_cases():
    """2026-12-16: star instead of REFERRAL/network, no AI boost / Step up
    lines, the "lead" pay tier, and the LinkedIn search filters."""
    m = {"company": "NVIDIA", "title": "Senior Frontend Engineer", "url": "https://x", "fit": 90,
         "age": 1, "region": "india", "referral": True, "referral_via": None, "network": False,
         "locations": ["Bengaluru, India"], "count": 1, "step_up": "Top pay",
         "why": {"skills": ["React"], "ai": ["MCP"], "level": "Senior", "years": 5, "years_ok": True}}
    n = dict(m, company="Google", referral=False, network=True)
    plain = dict(m, company="Stripe", referral=False, network=False)
    text = bot.render_text([m, n, plain])
    page, _ = bot.render_html([m, n, plain], 10)
    lead_job = lambda t: {"title": t, "location": "Bengaluru, India", "id": "1", "url": "",
                          "posted": NOW, "description": "Required: React, TypeScript. 6+ years."}
    tiers = {"examplebankindia": "lead", "walmartglobaltech": "high"}
    keep = lambda emp, title, loc="Bengaluru, Karnataka, India": bot._linkedin_keep(
        {"title": title, "location": loc, "employer": emp, "via": "x", "id": "1", "url": ""}, tiers)
    return [("email: star for referral and network, no words", "⭐ NVIDIA" in text and "⭐ Google" in text
             and "REFERRAL" not in text and "★" not in text and "\n3. Stripe" in text),
            ("email: no AI boost or Step up lines", "AI boost" not in text and "Step up" not in text
             and "AI boost" not in page and "Step up" not in page),
            ("lead tier: India Lead/VP title passes", bot.matches(lead_job("Lead Software Engineer - React"), pay_tier="lead")),
            ("lead tier: India Senior title held back", not bot.matches(lead_job("Senior Software Engineer - React"), pay_tier="lead")),
            ("lead tier: outside India any level", bot.matches(dict(lead_job("Senior Frontend Engineer"), location="London, UK"), pay_tier="lead")),
            ("linkedin: unknown Indian employer dropped", not keep("Some Startup Pvt", "Senior Frontend Engineer")),
            ("linkedin: India employer rated high kept", keep("Walmart Global Tech India", "Senior Frontend Engineer")),
            ("linkedin: lead-tier employer needs a Lead title in India", keep("Example Bank India", "Vice President - Frontend Engineer")
             and not keep("Example Bank India", "Senior Frontend Engineer")),
            ("linkedin: a company whose board we read is a duplicate", not keep("Goldman Sachs", "Vice President - Frontend Engineer")),
            ("linkedin: staffing firm dropped", not keep("ABC Staffing Solutions", "Senior React Developer", "Toronto, Ontario, Canada")),
            ("linkedin: unknown employer abroad kept", keep("Small Product Co", "Senior React Developer", "Toronto, Ontario, Canada")),
            ("linkedin: US role dropped", not keep("Small Product Co", "Senior React Developer", "Austin, TX")),
            ("portal dup: a broken board isn't 'read directly'",
             not bot._read_directly({"ats": "custom", "confidence": "broken", "notes": "bot wall"})
             and bot._read_directly({"ats": "custom", "confidence": "broken", "notes": "Folded into Broadcom - covered by the Broadcom row"})
             and bot._read_directly({"ats": "greenhouse", "confidence": "ok", "notes": ""}))]


def workday_blocked_cases():
    """Owner, 2026-12-22: a Workday board refused by the bot check is read
    through LinkedIn's search until it answers again."""
    rows = [{"company": "Broadcom", "ats": "workday"}, {"company": "Salesforce", "ats": "workday"},
            {"company": "Stripe", "ats": "greenhouse"}]
    health = {"Broadcom": {"workday_blocked": True}, "Salesforce": {"workday_blocked": False},
              "Stripe": {"workday_blocked": True}}
    blocked = set(bot.load_workday_blocked(rows, health))

    class Resp:
        status_code, headers, url = 429, {"cf-mitigated": "challenge"}, "https://broadcom.wd1.myworkdayjobs.com/x"

    class Err(Exception):
        response = Resp()
    h2 = {}
    bot.mark_workday_blocked([(rows[0], [], Err()), (rows[1], [], None),
                              ({"company": "Visa", "ats": "workday"}, [], bot.WorkdayDeferred("x"))], h2)
    out = [("blocked: only Workday rows flagged on the last run", blocked == {"broadcom"}),
           ("blocked: employer prefix matches", bot._blocked_employer("Broadcom Inc.")),
           ("blocked: other employers aren't", not bot._blocked_employer("Salesforce")),
           ("blocked: a bot-checked board is marked, a read one cleared, a deferred one untouched",
            h2.get("Broadcom", {}).get("workday_blocked") is True
            and h2.get("Salesforce", {}).get("workday_blocked") is False and "Visa" not in h2),
           ("blocked: title key ignores punctuation and case",
            bot._title_key("Broadcom Inc.", "Senior Software Engineer - UI")
            == bot._title_key("broadcom inc", "Senior Software Engineer, UI"))]
    bot.WORKDAY_BLOCKED.clear()
    return out


def main():
    failed = 0
    for title, loc, desc, want in CASES:
        got = bot.matches({"title": title, "location": loc, "description": desc,
                           "posted": NOW, "id": "x", "url": ""})
        if got != want:
            failed += 1
            print(f"FAIL want={want} got={got}: {title!r} @ {loc!r}")
    extra = boilerplate_cases() + backfill_cases() + health_cases() + pay_tier_cases() + reason_cases() + workday_facet_cases() + portal_cases() + workday_sitemap_cases() + catchup_cases() + workday_lane_cases() + workday_penalty_cases() + workday_challenge_cases() + fingerprint_cases() + curl_message_cases() + fingerprint_profile_cases() + workday_maintenance_cases() + icims_linkedin_cases() + greenhouse_search_cases() + source_fix_cases() + blocked_source_cases() + india_feed_cases() + format_tier_linkedin_cases() + workday_blocked_cases() + intel_cases() + apply_kit_cases()
    for name, ok in extra:
        if not ok:
            failed += 1
            print(f"FAIL {name}")
    total = len(CASES) + len(extra)
    print(f"{total - failed}/{total} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
