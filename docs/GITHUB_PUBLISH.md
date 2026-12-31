# Direct GitHub publishing — AgentForge v0.5

## Upgrade without losing accounts

1. Stop the v0.4 server with Ctrl+C. Extract the v0.5 ZIP into a fresh directory.
2. Before starting the new installation, copy the entire old inner `agentforge-ai/data` folder into the new inner `agentforge-ai` folder. Keep the original as your backup. If the destination already contains data, do not overwrite it.
3. Open PowerShell in the new inner `agentforge-ai` directory (the same one as requirements.txt). Run `.\start_agentforge.bat`. If you saved OAuth configuration in v0.4, the same Windows user can reuse it. If OAuth credentials are only in the old terminal, keep it open and run the launcher from that same terminal, or explicitly save them with `.\save_oauth.bat`.
4. Open http://127.0.0.1:8002; sign in with an already linked Google/GitHub account. No OAuth app change is needed.

## Create the target repository

Go to https://github.com/new. Choose your GitHub account as owner. Enter a new repository name such as `expense-tracker-cli`. For the first test select **Private** and initialize the repository by adding a README. Optional GitHub-generated .gitignore and LICENSE are supported, although an existing LICENSE will not be replaced.

Use a new repository with only these initialization files. AgentForge intentionally refuses to publish into a repository that already has other code or workflow files.

## Create a short-lived token

Go to https://github.com/settings/personal-access-tokens/new and create a fine-grained personal access token:
- Token name: AgentForge Publish
- Expiration: 7 days or shorter if available
- Resource owner: the same owner as the target repository
- Repository access: Only select repositories, choose only your new target
- Repository permissions: Contents — Read and write (Metadata read is normally included automatically)

Do not grant Workflows, Administration, or other unnecessary permissions. Copy the token and paste it only into the running local AgentForge's Publish to GitHub dialog. Never send it in chat, paste it into a terminal command, put it in code or commit it.

GitHub token docs: https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens

## Publish your workspace

1. Open an approved workspace in Run history (or launch a new one, inspect the actual files and test them, and approve only when satisfied).
2. Scroll to Approved workspace, click **Publish to GitHub**.
3. Enter the repository as `your-username/expense-tracker-cli` (not the full URL).
4. Paste the fine-grained token in the password input. Expand the source list and review file contents for confidential code and credentials. Confirm the disclosure checkbox. Keep public publishing unchecked unless you deliberately want public visibility.
5. Click **Create GitHub branch**. A successful result is recorded under GitHub publications with its commit identifier. Click **Open branch**.
6. Review the files and changes in GitHub. Create and merge a pull request manually only after reviewing. You can make your repository public later after checking source and secrets. No automatic merge or repository-visibility change occurs.

The branch contains only the approved source files at their workspace-relative paths, plus existing starter files that are not replaced. Existing README/.gitignore can be replaced on the new branch. No prompts, agent telemetry, approval notes, SQLite data or token are uploaded as separate metadata; a generated README can itself contain the original requirements, so review every file. AgentForge does not execute uploaded code; however, any configured external repository automation or webhooks may respond to branch creation.

## Behavior and limits

The localhost backend uses one transient token in the Authorization header only with GitHub's HTTPS API, disables redirects and proxy environment inheritance, verifies repository identity and visibility, validates approved source and checks common credential patterns before sending. A Git tree is created from the default branch tree, committed with the default branch's commit as parent, and referenced by a deterministic per-workspace branch. No existing ref is overwritten. No access token is stored in the browser's persistent storage, database, or project files. This is not a guarantee against leakage on a compromised local machine. Secret detection is heuristic; review is required.

The API is limited to new initialized repositories for this version. It does not create repos or PRs, update the default branch, delete branches, store tokens, request workflow permissions, run a git subprocess or force push. A failed API call can leave unattached Git objects or a successfully created branch if the connection failed before the response. Check the repository for the branch before retrying. An existing generated branch is never overwritten. Review exhausted limits, branch rules and token permissions if GitHub denies the request.

See official Git data APIs:
- https://docs.github.com/en/rest/git/trees
- https://docs.github.com/en/rest/git/commits
- https://docs.github.com/en/rest/git/refs

The integration is tested with simulated GitHub responses; live publishing needs one successful private-repository test on your machine.
