# AgentForge AI v0.5.0

**Private, local-first AI software engineering workspaces.** AgentForge combines five role-specific Ollama calls, deterministic syntax/heuristic analysis, bounded repair, optional Docker unit testing, and mandatory validation before human-approved ZIP export.

## Start on Windows

1. Extract the ZIP to a **new** folder, then open the inner `agentforge-ai` folder containing this README.
2. Double-click `start_agentforge.bat`, or run:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn agentforge.main:app --host 127.0.0.1 --port 8002 --no-access-log
```

3. Open **http://127.0.0.1:8002**. Select **Create an account**, enter your email and a new AgentForge password (at least 12 characters), then sign in. Existing users should sign in with their original method.
4. Ensure Ollama is running. The already-downloaded `qwen2.5-coder:7b` model can be reused. No new model download needed.
5. Create a workspace and select Ollama • multi-agent AI or Offline • deterministic.

Port 8002 is unchanged from v0.4. Stop v0.4 before starting v0.5. To preserve existing accounts and owned runs, copy the old `data` folder into the fresh release before its first launch. See the upgrade instructions below. Never overwrite a new database containing workspaces.

## What's new in v0.5

- Publish a human-approved workspace directly to a **new GitHub branch** of a repository initialized with a README.
- Source review confirmation and a separate fine-grained, repository-scoped access token. The GitHub sign-in OAuth client is unchanged.
- Public repository publishing requires a separate explicit checkbox. No tokens are saved in the DB, files or project source.
- Publish history records repository, branch and commit; a branch link opens GitHub for manual review and pull request.
- Existing default branches and code repositories are not modified. This release does not automatically create repositories, open pull requests or merge changes.

See [direct GitHub publishing](docs/GITHUB_PUBLISH.md) for the setup and upgrade steps.

## Account features from v0.4

- Explicit account linking: sign in through the original provider, open Account settings, and connect another configured provider using the same verified email. Linking preserves the original user ID and run history.
- Local registration returns to the sign-in screen, with no session until login.
- Account settings for the display name, connected providers, and adding/changing an AgentForge password.
- Optional Windows DPAPI persistence for OAuth client settings, outside the repository. Run `save_oauth.bat` from the terminal that already has both client pairs, then start via `start_agentforge.bat`. No provider access tokens are saved.
- Clearer account collision and linking errors.

## Existing engineering features

- Professional sign-in, email/password registration, salted password hashing, expiring opaque session cookies, logout, user initials and private per-user workspace history.
- Configurable real Google and GitHub OAuth sign-in with state and PKCE. Provider buttons are disabled until credentials are configured. No fake OAuth.
- Optional TLS SMTP email verification and password reset with one-time expiring tokens. No email delivery is claimed before configuration.
- Server-side approval gate blocking syntax errors, high-risk static findings and requested tests that did not pass.
- Operator-enabled, per-run opt-in Docker standard-library unittest runner with no host bind mounts/network, unprivileged execution and resource/time limits.
- Stricter bounded repair and before/after evidence; an unchanged syntax failure is no longer considered an acceptable candidate.
- Model discovery, role-specific advisory outputs, actual model token/duration telemetry, searchable workspaces, code browsing, export and Swagger.

**Read [Authentication and testing setup](docs/AUTH_AND_TESTING.md) for Google, GitHub, SMTP, Docker and migration instructions.**

## Workflow

```mermaid
flowchart TD
  A[Signed-in user] --> B[Private workspace]
  B --> C[Planner]
  C --> D[Developer]
  D --> E[Tester: syntax and optional Docker tests]
  E --> F[Security: static and model advice]
  F --> Q{Material finding requiring repair?}
  Q -->|Yes, AI build only| G[One repair attempt]
  G --> H{Candidate improves mandatory evidence?}
  H -->|Yes| I[Final reinspection]
  H -->|No| J[Keep original]
  Q -->|No| K[Reviewer]
  I --> K
  J --> K
  K --> L{Mandatory validation}
  L -->|Blocked| M[Reject / create corrected run]
  L -->|Satisfied| N[Human decision]
  N -->|Approve| O[Source + evidence ZIP]
```

AI mode uses one selected local model sequentially, with structured role-specific handoffs and at most one repair attempt. It is not five independent models or a guarantee of working generated software. Offline mode generates transparent templates. Model assessments may be wrong; deterministic evidence is displayed separately.

Review mode preserves submitted source. Docker test execution is **off by default**, and must be enabled by the operator and requested per run. The standard-library Docker runner never installs arbitrary project dependencies. Without Docker, static checks work and the report clearly identifies that runtime execution was not requested. Analysis and validation do not certify the code.

## First AI test

- Title: Expense Tracker CLI
- Mode: Generate a starter project
- Starter type: Python CLI tool
- Provider: Ollama • multi-agent AI
- Model: qwen2.5-coder:7b
- Requirements: Build a small standard-library Python CLI expense tracker with add, list and total commands, JSON array persistence on first launch, friendly invalid-input handling, README and unittest.TestCase tests for first add, list, total, negative and non-numeric input.

If Docker is configured, opt in to actual tests. Inspect the logs and mandatory gate before approval. A failed syntax check or requested runtime test must block approval. If blocked, reject and create another run with the detected problems in the requirements.

## Architecture and API

FastAPI, SQLite, browser JavaScript/CSS, typed Pydantic model contracts, local Ollama HTTP API. SQLite stores users, hashed tokens, private run history and event reports. A single in-process lock serializes model workflows. The frontend polls for updates. See Swagger at /docs.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | /api/auth/config | Configured identity/email capabilities |
| POST | /api/auth/register /login /logout | Local accounts and sessions |
| GET | /api/auth/me | Signed-in account |
| GET | /api/auth/oauth/{provider}/start | Real configured OAuth flow |
| POST | /api/auth/oauth/{provider}/link | Begin explicit account linking from a recent session |
| PATCH | /api/auth/profile | Edit display name |
| POST | /api/auth/password | Add or change local sign-in password |
| POST | /api/auth/verify/send /verify /forgot /reset | Verification and reset (optional SMTP) |
| GET | /api/health | Version and health |
| GET | /api/models | Installed local models (authenticated) |
| GET | /api/sandbox | Isolated runner availability (authenticated) |
| GET / POST | /api/runs | List or queue owned runs |
| GET | /api/runs/{id} | Owned source, report and telemetry |
| POST | /api/runs/{id}/decision | Server-enforced approval gate |
| GET | /api/runs/{id}/export | Approved, validated owned ZIP |
| POST | /api/runs/{id}/publish | Explicit source-only publication to a new GitHub branch |

The account app is deliberately local-only. It is not yet reviewed for production or public Internet deployment. Password/session security does not encrypt the stored source database; protect files with OS permissions and keep `data/` out of Git.

## Automated verification

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

See [test report](docs/TESTING.md) for actual verification and limitations. Agent orchestration tests use model fixtures; Docker/OAuth/SMTP live services need local setup.

Docker Compose can host the app at port 8002, but does not mount the Docker socket or enable the optional runner inside the app container. For optional runtime tests, use the local Windows process and Docker Desktop.

## Repository

- `agentforge/auth.py` — users, session tokens, OAuth and reset/verify flows
- `agentforge/store.py` — SQLite ownership, runs and events
- `agentforge/main.py` — secured REST API and validation gate
- `agentforge/llm.py` — structured model calls
- `agentforge/engine.py` — five-stage workflow and bounded repair
- `agentforge/sandbox.py` — opt-in constrained Docker runner
- `agentforge/static/` — account screens and workspace UI
- `tests/` — backend integration tests; `.github/workflows/checks.yml` — CI configuration

## Roadmap

v0.1: deterministic workflow. v0.2: live LLM roles and telemetry. v0.3: accounts, validation gate and opt-in test execution configuration. v0.4: explicit provider linking, account settings, registration fix and Windows credential persistence. v0.5: approval-gated GitHub branch publishing and audit history. Next: verify live publishing and Docker execution, add patch comparison and improve production deployment readiness.

See [GitHub guide](docs/GITHUB.md). Review the license and avoid committing data, credentials or virtual environments.
