# Publish the AgentForge AI application itself to GitHub

To publish a generated project from AgentForge's dashboard instead, see [direct publishing](GITHUB_PUBLISH.md).

After validating the live AI workflow, create an empty GitHub repository called `agentforge-ai`. Open PowerShell in the folder containing this README and run:

```powershell
git init
git add .
git status
git commit -m "Build local AI engineering workflow with structured agent handoffs"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/agentforge-ai.git
git push -u origin main
```

Replace YOUR_USERNAME with your GitHub username. Authenticate using GitHub's official sign-in. Never put credentials in commands, source or screenshots. Ensure `data/`, `.venv/`, model weights and credentials are not staged. The optional Windows credential store lives outside the project. GitHub login is separate from repository access; it does not provide repository-write permissions.

## Portfolio description

**AgentForge AI — Local-first AI software engineering platform**

Developed a FastAPI and SQLite application with local user accounts, isolated per-user workspaces, five role-specific Ollama calls, typed structured handoffs, custom code generation, syntax checks, heuristic security inspection, bounded repair and a server-enforced approval gate. Implemented configurable OAuth, explicit provider linking and an opt-in isolated Docker test runner, with live provider/runner validation pending. Built a responsive dashboard, telemetry and integration tests.

## Interview questions

- Why reuse one model rather than load five models in GPU memory?
- How are handoffs structured and validated?
- How is model advice distinguished from objective syntax/security evidence?
- What triggers repair, and why is the loop bounded?
- How do you prevent a candidate that worsens objective checks from silently replacing source?
- Why is review mode read-only?
- Why does approval gate ZIP export rather than certify the code?
- How do you handle unavailable models and incomplete structured responses?
- When would Redis/PostgreSQL and durable workers be justified?

Do not describe untested inference, a complete security audit, arbitrary code sandboxing or production hosting as verified features.
