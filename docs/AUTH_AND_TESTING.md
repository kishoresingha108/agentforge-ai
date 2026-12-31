# AgentForge v0.5: authentication and validation setup

## 1. Local email and password

Start on http://127.0.0.1:8002 and choose **Create an account**. Enter your name, email, and a new AgentForge password (12–128 characters). This is an AgentForge password, **not the password of your Google/Gmail or GitHub account**.

Local email/password works without Google or GitHub configuration. Passwords use salted scrypt with N=32768, r=8, p=3 and opaque expiring session cookies; the database stores session-token digests. Users can access only their own workspace runs and exports. Registration is local and redirects to the login form, without creating a session. The email is marked unverified until optional SMTP verification or explicit linking to a verified provider succeeds.

The app is intentionally localhost-only. Do not expose the server to the internet. It has not undergone a production security review, and local OS users with access to the database can access stored source.

## 2. Google sign-in

Create your own Google Cloud OAuth client for a web application. Configure the consent screen, add your test account if required, and register this exact authorized redirect URI:

```
http://127.0.0.1:8002/api/auth/oauth/google/callback
```

Set these variables in the **same PowerShell terminal** used to start AgentForge. Replace the placeholders privately; never put secrets in the repository.

```powershell
$env:AGENTFORGE_BASE_URL = "http://127.0.0.1:8002"
$env:AGENTFORGE_GOOGLE_CLIENT_ID = "YOUR_CLIENT_ID"
$env:AGENTFORGE_GOOGLE_CLIENT_SECRET = "YOUR_CLIENT_SECRET"
```

Restart the server. The Google button becomes enabled. The flow uses an authorization code, state, PKCE and verified userinfo. Gmail accounts sign in through Google; AgentForge never sees your Gmail password.

Official guide: https://developers.google.com/identity/protocols/oauth2/web-server

## 3. GitHub sign-in

Create an OAuth app in GitHub Developer Settings. Use homepage `http://127.0.0.1:8002` and callback:

```
http://127.0.0.1:8002/api/auth/oauth/github/callback
```

```powershell
$env:AGENTFORGE_GITHUB_CLIENT_ID = "YOUR_CLIENT_ID"
$env:AGENTFORGE_GITHUB_CLIENT_SECRET = "YOUR_CLIENT_SECRET"
```

Restart the server from this terminal. GitHub sign-in requests profile and verified email access, not repository write access. OAuth access tokens are used for sign-in only and are not saved. No automatic account linking occurs if a local account already exists with the same email; sign in with its original method, then use Account settings to explicitly connect the other provider. Live provider setup must be verified by the operator.

Official guide: https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps

## 4. Optional verification and password reset

Configure an SMTP relay you are authorized to use, with TLS (STARTTLS on port 587 or TLS on 465). Its provider-specific credentials must be private. If using a Gmail relay, follow Google's account/app-password rules; never enter your normal Gmail password into AgentForge.

```powershell
$env:AGENTFORGE_SMTP_HOST = "smtp.example.com"
$env:AGENTFORGE_SMTP_PORT = "587"
$env:AGENTFORGE_SMTP_FROM = "your-sender@example.com"
$env:AGENTFORGE_SMTP_USER = "your-sender@example.com"
$env:AGENTFORGE_SMTP_PASSWORD = "YOUR_SMTP_CREDENTIAL"
```

Restart. Click **Verify email** in the account area or **Forgot password** on sign-in. A one-time link expires after 30 minutes. Password resets revoke existing sessions. The links point to the local installation, so open them on the same computer. Without SMTP the actions are unavailable; local registration still works and the email remains unverified.

## 5. Optional Docker runtime tests

The default mode is static inspection: no user or model code runs on the host. For actual unit tests, install Docker Desktop with Linux containers, start it, and explicitly pull the trusted Python image yourself:

```powershell
docker version
docker pull python:3.12-slim
$env:AGENTFORGE_ENABLE_DOCKER_TESTS = "1"
```

Start AgentForge from that same terminal:

```powershell
.\.venv\Scripts\python.exe -m uvicorn agentforge.main:app --host 127.0.0.1 --port 8002
```

Open **New run**, select the Python CLI starter and check **Run unit tests in isolated Docker container**. This is opt-in for every workspace. Test code and source are passed as text to a fresh unprivileged container; no host directories or secrets are mounted, networking is disabled, filesystem root is read-only, and CPU, memory, process and time limits apply. The container is removed afterward. The image is not pulled automatically.

The bundled runner supports standard-library Python `unittest`, not packages like FastAPI requiring additional dependencies. It does not install generated requirements or run generated shell commands. Tests must actually be discovered and non-skipped tests must pass; zero tests is a failure. Docker is an isolation layer, not a guarantee against malicious code; use a dedicated development machine and only run source you trust. Do not mount the Docker socket into the web app container.

Official Docker networking reference: https://docs.docker.com/engine/network/drivers/none/

## 6. Mandatory approval gate

Approval is denied on the server if:
- no supported syntax checks passed;
- a supported file has a syntax failure;
- high-risk static findings remain;
- opt-in runtime checks were requested but did not pass.

Model advisory findings are shown separately for the human to assess. A repair candidate must improve existing syntax/security evidence, not worsen checks, and fix failed runtime tests when they were executed; otherwise the original remains. MAX one repair attempt. Static-mode approval does not imply runtime correctness. Do not claim runtime tests passed if the runner wasn't enabled.

## 7. Upgrading from v0.2

Use a separate extraction folder and keep old runs/ZIPs. The old version has no user ownership, so v0.3 deliberately does not automatically claim unowned runs for a new account. Old databases can be backed up, but unowned runs are invisible to newly registered users. Use the old version to view/export those legacy runs. Do not overwrite either database.


## 8. Upgrade from v0.3/v0.4 and link Google with GitHub

1. Stop the old server (Ctrl+C). Keep the terminal open if it holds your OAuth environment variables.
2. Extract v0.5 into a new folder. Before starting it, copy the entire `data` folder from the old inner `agentforge-ai` folder to the new inner `agentforge-ai` folder. Keep the original as your backup. If the destination already has a database, do not overwrite it; back up both and choose a fresh installation folder.
3. In the same PowerShell terminal, navigate to the new inner folder. Run `.\save_oauth.bat` if you have previously set OAuth variables in that terminal. It saves complete configured pairs, encrypted with Windows DPAPI under `%LOCALAPPDATA%\AgentForge\oauth.json`; existing complete stored pairs are retained when environment values are absent. No credential values are printed. The same Windows user and machine are required to decrypt the stored configuration. DPAPI is not protection against programs running as that user.
4. Run `.\start_agentforge.bat`. The launcher reads saved pairs when no environment pair is present; environment pairs take priority. It uses PowerShell with a process-scoped execution policy override for the bundled local scripts.
5. Open http://127.0.0.1:8002 and sign in using the original Google (or email/password) method for the account whose history you want to preserve.
6. Open **Account settings** in the sidebar. Click **Connect GitHub** (or **Connect Google** for the reverse case), confirm and authorize the provider using the matching verified email. GitHub uses its verified primary email; Google uses verified userinfo.
7. Both provider cards should show Connected. Sign out and sign in with the newly linked provider. The same workspace history should appear.

Account linking intentionally requires a session issued within the past 15 minutes, explicit consent, one-time state, PKCE, and matching verified provider email. It is not an automatic merge of different existing accounts. The migration retains legacy user IDs; old sessions remain compatible. If you see an existing-account message, use the original sign-in method first, rather than creating another account.

The OAuth callback URLs and port are unchanged. No new Google Cloud or GitHub OAuth app is required when current credentials are valid. The launcher disables Uvicorn access logs to avoid logging OAuth callback codes. Do not put client secrets or your provider password in screenshots, source files, Git commits or chat. GitHub sign-in does not grant repository write permissions.
