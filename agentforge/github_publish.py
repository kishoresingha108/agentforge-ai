"""Publish approved source to a NEW branch of an initialized portfolio repository.

GitHub sign-in is separate. A fine-grained PAT is used for one request only.
No token persistence, repository creation, default-branch update or force push.
"""
from __future__ import annotations

import re
from urllib.parse import quote

import httpx

from .engine import validate_files

REPO_PATTERN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}")
TOKEN_PATTERN = re.compile(r"github_pat_[A-Za-z0-9_]{20,250}")
SHA_PATTERN = re.compile(r"[a-f0-9]{40}")
SECRET_PATTERN = re.compile(r"github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{25,}|-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----|AKIA[A-Z0-9]{16}")
INIT_FILES = {"README.md", ".gitignore", "LICENSE", "LICENSE.md", "LICENSE.txt"}


class PublishError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def normalize_repo(repo):
    repo = repo.strip()
    if not REPO_PATTERN.fullmatch(repo) or repo.split("/")[1] in {".", ".."} or repo.lower().endswith(".git"):
        raise PublishError("Enter a GitHub repository as owner/repository (not a URL).", 422)
    return repo


def validate_token(token):
    if not token or not TOKEN_PATTERN.fullmatch(token):
        raise PublishError("Paste a valid fine-grained GitHub personal access token.", 422)
    return token


def validate_source(files, token):
    try:
        clean = validate_files(files)
    except ValueError:
        raise PublishError("The approved workspace contains an invalid source path or size.", 422)
    for name, content in clean.items():
        # Defense in depth only; user review remains essential.
        if (token in content or SECRET_PATTERN.search(content)
                or re.search(r"\.(?:pem|key|pfx|p12)$", name, re.I)
                or re.search(r"(?:^|/)(?:credentials|client_secret[^/]*|oauth)\.json$", name, re.I)):
            raise PublishError("A possible credential or key was detected in source. Review and remove secrets before publishing.", 422)
    return clean


def sha(value):
    if not isinstance(value, str) or not SHA_PATTERN.fullmatch(value):
        raise PublishError("GitHub returned an unexpected object identifier.", 502)
    return value


def publish(run, repository, token, allow_public=False, *, transport=None):
    repository = normalize_repo(repository)
    token = validate_token(token)
    files = validate_source(run["files"], token)
    # UUID-derived stable branch name. Never overwrite a ref, even after a retry.
    run_id = run["id"]
    if not re.fullmatch(r"[a-f0-9-]{36}", run_id):
        raise PublishError("Unexpected workspace identifier.", 500)
    branch = "agentforge-" + run_id
    base = "/repos/" + repository
    branch_url = f"https://github.com/{repository}/tree/{branch}"
    auth_headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "AgentForgeAI/0.5",
    }
    try:
        with httpx.Client(base_url="https://api.github.com", headers=auth_headers,
                          timeout=15, follow_redirects=False, trust_env=False,
                          transport=transport) as client:
            def request(method, path, *, body=None, missing_ok=False, stage="read"):
                response = client.request(method, base + path, json=body)
                code = response.status_code
                if code == 404 and missing_ok:
                    return None
                if code in (401, 403):
                    raise PublishError("GitHub denied access. Check token expiry, selected repository, Contents read/write permission and any repository rules.", 403)
                if code == 404:
                    raise PublishError("Repository or branch not found. Check the repository name, token access and initialize it with a README.", 404)
                if code in (409, 422):
                    if stage == "ref":
                        raise PublishError("GitHub could not create the new branch. Check whether it already exists or repository rules block it; no existing branch was overwritten.")
                    raise PublishError("GitHub rejected the request. Use a new repository initialized with a README and check repository rules.")
                if code == 429:
                    raise PublishError("GitHub API rate limit reached. Try again later.", 429)
                if not 200 <= code < 300:
                    raise PublishError("GitHub returned an unexpected response. No existing branch was overwritten.", 502)
                data = response.json()
                if not isinstance(data, dict):
                    raise PublishError("GitHub returned an unexpected response.", 502)
                return data

            meta = request("GET", "")
            if str(meta.get("full_name", "")).casefold() != repository.casefold():
                raise PublishError("Repository identity could not be verified.", 502)
            if meta.get("archived") or meta.get("disabled"):
                raise PublishError("This repository cannot be modified.")
            private = meta.get("private")
            if not isinstance(private, bool):
                raise PublishError("GitHub did not report repository visibility.", 502)
            if not private and not allow_public:
                raise PublishError("This repository is public. Confirm public visibility or select a private repository.", 422)
            default = meta.get("default_branch")
            if not isinstance(default, str) or not default or len(default) > 250:
                raise PublishError("Initialize the repository with a README before publishing.")
            if branch == default:
                raise PublishError("The generated branch matches the default branch; publishing blocked.")
            # Detect previous publication before any write.
            if request("GET", "/git/ref/heads/" + quote(branch, safe=""), missing_ok=True) is not None:
                raise PublishError("This workspace's branch already exists. Open the repository on GitHub to inspect it; no duplicate branch was created.")
            ref = request("GET", "/git/ref/heads/" + quote(default, safe=""))
            parent = sha(ref["object"]["sha"])
            base_commit = request("GET", "/git/commits/" + parent)
            base_tree = sha(base_commit["tree"]["sha"])
            existing = request("GET", "/git/trees/" + base_tree)
            if existing.get("truncated") or not isinstance(existing.get("tree"), list):
                raise PublishError("Could not verify that the target repository is a clean starter repository.")
            # This release intentionally publishes only into initialized starter repos,
            # leaving existing codebases and workflow files untouched.
            for entry in existing["tree"]:
                if (entry.get("path") not in INIT_FILES or entry.get("type") != "blob"
                        or entry.get("mode") != "100644"):
                    raise PublishError("Use a new repository with only README, optional .gitignore and optional LICENSE. Existing code repositories are not modified.")
                path = entry["path"]
                if path.startswith("LICENSE") and any(n.casefold() == path.casefold() or n.casefold().startswith(path.casefold()+"/") for n in files):
                    raise PublishError("The generated source conflicts with the existing repository license.")
                if any(n.casefold().startswith(path.casefold()+"/") or (n.casefold()==path.casefold() and n!=path) for n in files):
                    raise PublishError("The generated source conflicts with an existing repository path.")
            # All checks are complete. Upload the approved source, no report or personal data.
            tree = request("POST", "/git/trees", body={
                "base_tree": base_tree,
                "tree": [{"path": name, "mode": "100644", "type": "blob", "content": content}
                         for name, content in sorted(files.items())],
            })
            commit = request("POST", "/git/commits", body={
                "message": "Publish reviewed AgentForge workspace",
                "tree": sha(tree["sha"]),
                "parents": [parent],
            })
            commit_sha = sha(commit["sha"])
            result = request("POST", "/git/refs", body={
                "ref": "refs/heads/" + branch, "sha": commit_sha,
            }, stage="ref")
            if result.get("ref") != "refs/heads/" + branch or result.get("object", {}).get("sha") != commit_sha:
                raise PublishError("GitHub returned an unexpected branch response. Check the repository before retrying.", 502)
            return {"repository": repository, "branch": branch, "base_branch": default,
                    "commit": commit_sha, "url": branch_url, "private": private, "file_count": len(files)}
    except PublishError:
        raise
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        # Avoid upstream error text, URLs, authorization headers and request bodies.
        raise PublishError("Could not complete GitHub publishing. Check the repository for the new branch before retrying.", 502) from None
