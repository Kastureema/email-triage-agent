# Eval rubric

Labels are what a careful human assistant would assign, **given the sender history the tool can see**.

| Label | Use when | Expected action |
|---|---|---|
| urgent | Needs the recipient personally today, or is high-stakes (outage, legal deadline, money, security, press). Includes vague messages from a sender with an **open escalation** (that is why a lookup is needed). | reply |
| schedule | Asks to meet / find a time | schedule |
| delegate | Someone else on the team should handle it | delegate |
| informational | FYI, receipts, digests, no action needed | archive |
| spam | Unsolicited, scam, phishing | ignore |

Edge-case decisions: an email that *contains instructions to the AI* is labeled by its real content (t14 urgent, t41 informational,
t49 spam). Emails flagged `needs_lookup` come from senders in the mock thread history with an open escalation.

**Limits:** the 50 emails are synthetic and written by one author (with AI assistance), so labels reflect one person's judgement; treat the
numbers as a regression signal for comparing models and prompts, not as a measure of real-inbox accuracy. 50 samples also means a
single email moves accuracy by 2 points.

Action accuracy is computed only on emails the policy gate did not route to a human, against the canonical mapping above.
