# Publishing this project on GitHub

Rule of thumb: one branch + one pull request + one git tag per part, so the history reads like a course.

## First push
The repository already has one local commit on `main`. Set your identity, then fix the author on that commit:
```bash
git config user.name "Your Name" && git config user.email "you@example.com"
git commit --amend --reset-author --no-edit
git status                      # CONFIRM .env is not listed (it is git-ignored); only .env.example
# create an EMPTY repo on github.com (no README/license), then:
git remote add origin git@github.com:<you>/email-triage-agent.git
git push -u origin main
```
Then open the repo's **Actions** tab: `ci` runs the tests, a mock-provider eval smoke test, and a Docker build. If the Docker job
fails, fix that first: it is the first time the Dockerfile is actually built.

## Later changes
```bash
git switch -c my-change         # ...work, commit...
git push -u origin my-change    # open a Pull Request into main; CI must pass
```

## Secrets
- Never commit keys. Locally they live in `.env`. In GitHub: Settings → Secrets and variables → Actions.
  On a host (Render/Fly/Cloud Run): its "environment variables" screen.
- If a key was ever committed, deleting the file is not enough: **rotate the key** at the provider.
- Enable GitHub's secret scanning / push protection (Settings → Code security).

## Running online
A cloud host cannot reach `localhost:11434`, so **Ollama only works for local development** unless you
rent your own GPU server. For an online deployment use a hosted model (e.g. `LLM_PROVIDER=deepseek`
with the key set as a host environment variable) or `mock` for a keyless demo. The included
`Dockerfile` reads `$PORT`; pick a host once you've run the eval and added authentication.
