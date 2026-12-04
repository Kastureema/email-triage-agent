from .schemas import Email

SAMPLE_EMAILS: list[Email] = [
    Email(
        id="e1", sender="ceo@startup.com", to=["you@company.com"],
        subject="Quick sync about Q4 fundraising",
        body="Hi — can we have a 20-minute sync tomorrow to discuss the Q4 fundraising plan? "
        "Need to finalize the investor list and pitch deck. Best, CEO",
        date="2025-11-12T10:12:00Z",
    ),
    Email(
        id="e2", sender="newsletter@news.com", to=["you@company.com"],
        subject="Weekly product insights",
        body="This week's top product growth strategies...",
        date="2025-11-11T08:00:00Z",
    ),
    Email(
        id="e3", sender="recruiter@companyx.com", to=["you@company.com"],
        subject="Interview invitation",
        body="We'd love to invite you to interview for role X. Are you available next week?",
        date="2025-11-10T09:00:00Z",
    ),
    Email(
        id="e4", sender="pm@company.com", to=["you@company.com"],
        subject="Design review",
        body="Can we schedule 30 minutes for the design review before the release?",
        date="2025-11-12T15:30:00Z",
    ),
]
