# AgentForge AI v0.5.0 verification

**42/42 automated tests passed** on Python 3.12 on 31 December 2026 (47.150 seconds; not a benchmark).
Seven new publishing tests use HTTP fixtures and simulated GitHub responses, without real access tokens or external writes. They verify one commit and a new reference only; exact approved source sent to the Git tree; explicit public visibility consent; unsafe/token-containing source rejection; repository/ref conflict checks and license preservation; upstream error redaction; mandatory approval, confirmation, ownership, duplicate-publish rejection and local publication history.

The 35 regression tests cover prior accounts, same-email provider linking, migration, session and password behavior, workspace ownership, workflow generation/review, model handoffs and telemetry (simulated Ollama), repair, syntax/heuristic security checks, mandatory gates, export and simulated Docker checks. The trusted CLI and API template tests also ran successfully.

Additional checks:
- Live local Uvicorn v0.5 smoke: dashboard served, registration and sign-in, CLI workspace completion, approval, unapproved publish refusal and missing-token refusal; no network request was sent to GitHub.
- JavaScript syntax and Python compilation passed. 109 literal JavaScript element references match unique HTML IDs.
- No credentials or SQLite data included in the release; no arbitrary generated/uploaded code executed on the host.
- Non-blocking Starlette TestClient deprecation warning remains.

Not verified here: real GitHub writes, live browser interaction, Windows launcher and DPAPI, real OAuth/SMTP, live Docker tests, actual Ollama inference or remote CI. Prior user-reported v0.4 live OAuth linking worked. Verify v0.5 on an initialized private test repository before publishing publicly. Static checks do not guarantee functional or secret-free code.
