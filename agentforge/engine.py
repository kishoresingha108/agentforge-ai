"""Five-stage workflow with static evidence and explicit opt-in Docker testing."""
from __future__ import annotations

import ast
import json
import threading
import re
from pathlib import PurePosixPath
from .sandbox import run_tests as execute_tests
from .llm import (OllamaClient, PlannerResult, DeveloperResult, InspectionResult, ReviewerResult, source_snapshot)

STAGES = ("planner", "developer", "tester", "security", "reviewer")
MAX_FILES = 30
MAX_FILE_BYTES = 40_000
MAX_TOTAL_BYTES = 250_000
MODEL_LOCK = threading.Lock()


def validate_files(files: dict[str, str]) -> dict[str, str]:
    if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
        raise ValueError(f"Submit 1–{MAX_FILES} text files.")
    clean = {}
    total = 0
    for name, content in files.items():
        if not isinstance(name, str) or not isinstance(content, str):
            raise ValueError("Files must map relative paths to text.")
        parts = name.split("/")
        if (len(name) > 180 or not re.fullmatch(r"[A-Za-z0-9_.\-/]+", name)
                or any(part in ("", ".", "..") or part.endswith(".") or (part.startswith(".") and part != ".gitignore") for part in parts)
                or any(re.fullmatch(r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part, re.I) for part in parts)
                or any(part.startswith("-") for part in parts) or ".git" in parts or "\\" in name
                or name.casefold() in {p.casefold() for p in clean}):
            raise ValueError(f"Unsafe or duplicate path: {name!r}")
        if any(name.casefold().startswith(p.casefold() + "/") or p.casefold().startswith(name.casefold() + "/") for p in clean):
            raise ValueError("A file cannot also be a directory.")
        if any(ord(c) == 0 for c in content):
            raise ValueError("Binary files are not supported.")
        size = len(content.encode("utf-8"))
        total += size
        if size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
            raise ValueError("Workspace exceeds the text size limit.")
        clean[name] = content
    return clean


def slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "item"
    return "project_" + slug if slug[0].isdigit() else slug


def plan(run):
    if run["mode"] == "review":
        return ["Inventory submitted source files", "Preserve the original source without auto-fixes",
                "Validate Python and JSON syntax", "Scan for common risky Python patterns",
                "Produce a review report for human approval"]
    return ["Translate requirements into a minimal Python project scope",
            f"Build the {run['template'].upper()} starter and supporting files",
            "Create example unit tests and usage documentation",
            "Validate syntax and scan for common risky patterns",
            "Package reviewed source after human approval"]


def starter(run):
    """Offline, transparent template-based generator. Not an LLM."""
    title, prompt = run["title"], run["prompt"]
    resource = slugify(title)
    common = {
        "README.md": f"# {title}\n\n## Requested scope\n\n{prompt}\n\n"
                     "## Implementation\n\nThis is a generated starter, not a complete custom implementation. "
                     "Extend the scaffold to satisfy the requested requirements.\n",
        ".gitignore": "__pycache__/\n.venv/\n.env\n*.db\n",
    }
    if run["template"] == "api":
        common.update({
            "main.py": f'''"""Minimal FastAPI service."""
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title={title!r})
records = {{}}


class Record(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)


@app.get("/health")
def health():
    return {{"status": "ok"}}


@app.get("/api/{resource}")
def list_records():
    return list(records.values())


@app.post("/api/{resource}", status_code=201)
def create_record(record: Record):
    next_id = max(records, default=0) + 1
    item = {{"id": next_id, **record.model_dump()}}
    records[next_id] = item
    return item


@app.get("/api/{resource}/{{record_id}}")
def get_record(record_id: int):
    if record_id not in records:
        raise HTTPException(status_code=404, detail="Not found")
    return records[record_id]
''',
            "test_main.py": f'''import unittest
from fastapi.testclient import TestClient
from main import app


class APITest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_health(self):
        self.assertEqual(self.client.get("/health").json(), {{"status": "ok"}})

    def test_create(self):
        response = self.client.post("/api/{resource}", json={{"name": "Example"}})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["name"], "Example")


if __name__ == "__main__":
    unittest.main()
''',
            "requirements.txt": "fastapi>=0.115,<1\nuvicorn>=0.30,<1\nhttpx>=0.27,<1\n",
        })
        common["README.md"] += "\n## Run\n\n```bash\npip install -r requirements.txt\nuvicorn main:app --reload\npython -m unittest -v\n```\n\nOpen http://127.0.0.1:8000/docs. Data is in memory and resets on restart.\n"
    else:
        common.update({
            "main.py": f'''"""A small task-oriented command line starter."""
import argparse


def format_task(text: str) -> str:
    return text.strip().replace("\\n", " ")


def main():
    parser = argparse.ArgumentParser(description={title!r})
    parser.add_argument("task", help="Text to normalize")
    arguments = parser.parse_args()
    print(format_task(arguments.task))


if __name__ == "__main__":
    main()
''',
            "test_main.py": '''import unittest
from main import format_task


class FormatTaskTest(unittest.TestCase):
    def test_trim(self):
        self.assertEqual(format_task("  example  "), "example")

    def test_newline(self):
        self.assertEqual(format_task("a\\nb"), "a b")


if __name__ == "__main__":
    unittest.main()
''',
        })
        common["README.md"] += '\n## Run\n\n```bash\npython main.py "example task"\npython -m unittest -v\n```\n'
    return validate_files(common)


def inspect_syntax(files):
    checks = []
    parsed = {}
    for name, contents in files.items():
        try:
            if name.endswith(".py"):
                tree = ast.parse(contents, filename=name)
                compile(tree, name, "exec")  # Validate contextual syntax; never execute the code object.
                parsed[name] = tree
            elif name.endswith(".json"):
                json.loads(contents)
            else:
                continue
            checks.append({"file": name, "status": "passed", "message": "Syntax validated successfully"})
        except (SyntaxError, ValueError) as exc:
            checks.append({"file": name, "status": "failed", "message": str(exc)[:200]})
    return checks, parsed


def security_scan(files, trees):
    findings = []
    def add(file, line, severity, rule, message):
        findings.append({"file": file, "line": line, "severity": severity, "rule": rule, "message": message})
    for name, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                label = func.id if isinstance(func, ast.Name) else (
                    func.value.id + "." + func.attr if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else "")
                if label in {"eval", "exec", "os.system", "pickle.loads", "pickle.load", "subprocess.Popen", "subprocess.call", "subprocess.run"}:
                    add(name, node.lineno, "high", "risky-call", f"Review potentially unsafe call: {label}")
                if any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True for k in node.keywords):
                    add(name, node.lineno, "high", "shell-true", "Command invocation enables shell=True")
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) and len(node.value.value) >= 8:
                    for target in targets:
                        if isinstance(target, ast.Name) and re.search(r"password|api_key|secret|access_token", target.id, re.I):
                            add(name, node.lineno, "high", "hardcoded-secret", "Possible hard-coded credential; use a secret store or environment variable")
    for name, contents in files.items():
        if "BEGIN PRIVATE KEY" in contents or "BEGIN RSA PRIVATE KEY" in contents:
            add(name, 1, "high", "private-key", "Possible embedded private key")
    return findings[:100]


def files_from_model(result):
    files = {}
    for item in result.files:
        if item.path in files:
            raise ValueError("Model generated duplicate paths")
        files[item.path] = item.content
    return validate_files(files)


def evidence(files):
    checks, trees = inspect_syntax(files)
    return checks, security_scan(files, trees)


def counts(checks, findings):
    return {"syntax_failed": sum(c["status"] == "failed" for c in checks),
            "security_flags": len(findings)}


def update_evidence(report, files):
    report["checks"], report["findings"] = evidence(files)
    report["test_files"] = [name for name in files if PurePosixPath(name).name.startswith("test_") and name.endswith(".py")]


def mandatory_failures(run):
    report=run.get("report") or {}
    failures=[]
    if not any(c.get("status")=="passed" for c in report.get("checks",[])):
        failures.append("no supported syntax checks passed")
    if any(c.get("status")=="failed" for c in report.get("checks",[])):
        failures.append("syntax errors remain")
    if any(f.get("severity")=="high" for f in report.get("findings",[])):
        failures.append("high-risk static findings remain")
    if run.get("test_requested") and report.get("runtime",{}).get("status")!="passed":
        failures.append("requested unit tests did not pass")
    return failures


def runtime_evidence(files,checks,findings,requested):
    if not requested:
        return {"status":"not_requested","message":"Runtime execution was not requested; syntax and advisory inspection only."}
    if any(c["status"]=="failed" for c in checks) or findings:
        return {"status":"blocked","message":"Resolve syntax errors and static security findings before executing tests."}
    return execute_tests(files)


def model_evidence(report):
    return {"checks": report["checks"][:20], "findings": report["findings"][:10],
            "test_files": report["test_files"], "runtime": {k:v for k,v in report.get("runtime",{}).items() if k!="log"}, "runtime_log_excerpt": report.get("runtime",{}).get("log","")[-2500:] }


def run_workflow(store, run_id):
    run = store.get(run_id)
    if not run:
        return
    if run["provider"] == "ollama":
        store.event(run_id, "workspace", "queued", "Waiting for the local model worker (one AI run at a time).")
        with MODEL_LOCK:
            execute_workflow(store, run)
    else:
        execute_workflow(store, run)


def execute_workflow(store, run):
    run_id = run["id"]
    use_model = run["provider"] == "ollama"
    review = run["mode"] == "review"
    test_requested = bool(run.get("test_requested"))
    report = {"plan": [], "checks": [], "findings": [], "summary": "", "usage": {},
              "agent_outputs": {}, "model_calls": [], "repair": {"attempted": False},
              "runtime": {"status":"pending" if test_requested else "not_requested"},
              "limitations": ["Syntax and heuristic checks are not a full audit. Optional runtime testing uses an explicitly enabled Docker runner; never executes directly on host.",
                              "No finding is not proof of security; manually review all artifacts."]}
    if use_model:
        report["limitations"].append("Model assessments are advisory and may be wrong. Large source sets are excerpted for model context; deterministic scans cover all submitted supported files.")
    stage = "workspace"
    try:
        store.update(run_id, status="running")
        client = OllamaClient(run["model"]) if use_model else None
        req = {"title": run["title"], "requirements": run["prompt"][:4000],
               "starter_type": run["template"], "mode": run["mode"]}
        if len(run["prompt"]) > 4000 and use_model:
            report["limitations"].append("Model requirements were truncated to 4,000 characters; full request is retained in the workspace.")

        def call(role, instruction, ctx, contract, tokens):
            store.event(run_id, role, "running", f"Calling local model: {run['model']}")
            result, telemetry = client.ask(role, instruction, ctx, contract, tokens)
            report["model_calls"].append(telemetry)
            for key in ("input_tokens", "output_tokens"):
                known = [c[key] for c in report["model_calls"] if isinstance(c.get(key), int)]
                report["usage"][key] = sum(known) if known else None
            store.update(run_id, report=report)
            return result

        stage = "planner"
        store.event(run_id, stage, "running", "Defining the task and deliverables.")
        if use_model:
            planned = call(stage, "Create a feasible concise implementation or review plan with testable acceptance criteria. Do not invent unspecified requirements.",
                           req, PlannerResult, 600)
            report["plan"] = planned.plan
            report["acceptance_criteria"] = planned.acceptance_criteria
        else:
            report["plan"] = plan(run)
        store.update(run_id, report=report)
        store.event(run_id, stage, "completed", f"Plan created with {len(report['plan'])} steps.")

        stage = "developer"
        store.event(run_id, stage, "running", "Preparing workspace source files.")
        if review:
            files = validate_files(run["files"])
            description = "Preserved submitted code without changes."
            if use_model:
                inventory = call(stage, "Summarize the submitted source and how it relates to the requirements. Identify missing components. Never modify the source.",
                                 {**req, **source_snapshot(files)}, InspectionResult, 650)
                report["agent_outputs"][stage] = inventory.model_dump()
        elif use_model:
            generated = call(stage, "Implement a small original Python project from this plan. Include README.md and at least one Python unit-test file. "
                             "Use relative paths and at most 8 compact files (target under 7000 total characters). Unit tests must use unittest.TestCase with test_ methods, separate decorator lines, and valid Python syntax. Test a fresh initial run, bad input, and expected output. No shell or destructive code. "
                             "Return all files in the array and a short summary; no placeholder implementations where feasible.",
                             {**req, "plan": report["plan"], "acceptance_criteria": report["acceptance_criteria"]},
                             DeveloperResult, 3400)
            files = files_from_model(generated)
            report["agent_outputs"][stage] = {"summary": generated.summary}
            description = "Generated source with a dedicated local model call."
        else:
            files = starter(run)
            description = "Created a template-based offline starter."
        store.update(run_id, files=files, report=report)
        store.event(run_id, stage, "completed", f"{description} {len(files)} files available.")

        def inspect(prechecked_runtime=None):
            nonlocal stage
            stage = "tester"
            store.event(run_id, stage, "running", "Parsing supported source files; no code execution.")
            update_evidence(report, files)
            report["runtime"] = prechecked_runtime if prechecked_runtime is not None else runtime_evidence(files, report["checks"], report["findings"], test_requested)
            store.update(run_id, report=report)
            if test_requested:
                store.event(run_id, stage, "running", "Runtime validation: " + report["runtime"].get("status","unknown"))
            if use_model:
                assessment = call(stage, "Inspect source for logic bugs, requirements mismatches and gaps in test coverage. "
                                  "Suggest specific tests and mark requires_changes only for material problems. Do not claim tests were executed unless runtime evidence says they ran.",
                                  {**req, "acceptance_criteria": report["acceptance_criteria"], **source_snapshot(files),
                                   "syntax_checks": report["checks"][:20], "unit_test_files": report["test_files"], "runtime": model_evidence(report).get("runtime"), "runtime_log": report["runtime"].get("log","")[-2500:]},
                                  InspectionResult, 900)
                report["agent_outputs"][stage] = assessment.model_dump()
            failed = counts(report["checks"], report["findings"])["syntax_failed"]
            store.update(run_id, report=report)
            store.event(run_id, stage, "warning" if failed or report["runtime"].get("status") in {"failed","blocked","unavailable"} or report["agent_outputs"].get(stage, {}).get("requires_changes") else "completed",
                        f"{len(report['checks'])} syntax checks, {failed} failures. Runtime: {report['runtime']['status']}.")

            stage = "security"
            store.event(run_id, stage, "running", "Inspecting Python AST and common credential patterns.")
            if use_model:
                assessment = call(stage, "Review code for concrete security and privacy weaknesses. Report evidence and safe mitigations; "
                                  "mark requires_changes only for material concerns. Make no guarantee of security.",
                                  {**req, **source_snapshot(files), "static_findings": report["findings"][:10]},
                                  InspectionResult, 850)
                report["agent_outputs"][stage] = assessment.model_dump()
            store.update(run_id, report=report)
            store.event(run_id, stage, "warning" if report["findings"] or report["agent_outputs"].get(stage, {}).get("requires_changes") else "completed",
                        f"{len(report['findings'])} potential issues flagged by heuristic scan; model advice is separate.")

        inspect()
        needs_repair = bool(report["findings"] or any(c["status"] == "failed" for c in report["checks"])
                            or report["runtime"].get("status")=="failed" or any(report["agent_outputs"].get(s, {}).get("requires_changes") for s in ("tester", "security")))
        if use_model and not review and needs_repair:
            stage = "repair"
            before = counts(report["checks"], report["findings"])
            original = files.copy()
            original_runtime = report["runtime"].copy()
            report["repair"] = {"attempted": True, "before": before,
                                "initial_tester": report["agent_outputs"].get("tester"),
                                "initial_security": report["agent_outputs"].get("security"),"initial_runtime":original_runtime}
            store.update(run_id, report=report)
            store.event(run_id, stage, "running", "A material issue triggered the one allowed repair pass.")
            try:
                repaired = call(stage, "Fix concrete defects in the existing starter using the inspection evidence. Return the FULL project files, not a patch. "
                                "Retain existing features, file names and tests unless a change is necessary. Keep the project compact.",
                                {**req, **source_snapshot(files), "evidence": model_evidence(report),
                                 "tester": report["agent_outputs"].get("tester"), "security": report["agent_outputs"].get("security")},
                                DeveloperResult, 3400)
                candidate = files_from_model(repaired)
                candidate_checks, candidate_findings = evidence(candidate)
                after = counts(candidate_checks, candidate_findings)
                candidate_runtime = runtime_evidence(candidate,candidate_checks,candidate_findings,test_requested)
                objective_before = sum(before.values()) > 0
                improved_static = any(after[k] < before[k] for k in before)
                runtime_regressed = original_runtime.get("status")=="passed" and candidate_runtime.get("status")!="passed"
                runtime_not_fixed = original_runtime.get("status")=="failed" and candidate_runtime.get("status")!="passed"
                test_count_regressed = original_runtime.get("tests",0) > candidate_runtime.get("tests",0) and candidate_runtime.get("status")=="passed"
                unchanged = candidate == original
                if (any(after[k] > before[k] for k in before) or not set(original).issubset(candidate)
                    or (objective_before and not improved_static) or runtime_regressed or runtime_not_fixed or test_count_regressed or unchanged):
                    report["repair"].update({"accepted": False, "reason": "Candidate did not resolve mandatory evidence, regressed tests, removed files, or made no changes; original retained.", "candidate": after, "candidate_runtime": candidate_runtime})
                else:
                    files = candidate
                    changes = sorted(k for k in files if files[k] != original.get(k))
                    report["repair"].update({"accepted": True, "changed_files": changes, "after": after, "summary": repaired.summary,
                                             "candidate_runtime": candidate_runtime})
                    store.update(run_id, files=files, report=report)
                store.update(run_id, report=report)
                store.event(run_id, stage, "completed" if report["repair"]["accepted"] else "warning",
                            "Repair candidate adopted; inspecting final files again." if report["repair"]["accepted"] else report["repair"]["reason"])
                if report["repair"]["accepted"]:
                    inspect(candidate_runtime)
            except Exception as exc:
                # A failed repair must never silently claim success.
                report["repair"].update({"accepted": False, "reason": f"Repair did not finish: {type(exc).__name__}. Original files retained."})
                files = original
                report["agent_outputs"]["tester"] = report["repair"]["initial_tester"]
                report["agent_outputs"]["security"] = report["repair"]["initial_security"]
                update_evidence(report, files)
                report["runtime"] = original_runtime
                store.update(run_id, files=files, report=report)
                store.event(run_id, "repair", "warning", report["repair"]["reason"])
                # If final reinspection itself failed, retain original evidence and require review.
                report["repair"]["requires_review"] = True

        stage = "reviewer"
        store.event(run_id, stage, "running", "Consolidating evidence and limitations.")
        if use_model:
            reviewed = call(stage, "Summarize whether source meets criteria, considering objective checks and advisory reviewer results. "
                            "List important remaining steps. Human approval is always mandatory. Do not certify the project or claim tests ran unless runtime evidence confirms it.",
                            {**req, "acceptance_criteria": report["acceptance_criteria"], **source_snapshot(files, 6500),
                             "evidence": model_evidence(report), "tester": report["agent_outputs"].get("tester"),
                             "security": report["agent_outputs"].get("security"), "repair": {k:v for k,v in report["repair"].items() if not k.startswith("initial_") and k!="candidate_runtime"}},
                            ReviewerResult, 900)
            report["agent_outputs"][stage] = reviewed.model_dump()
        failed = counts(report["checks"], report["findings"])["syntax_failed"]
        report["summary"] = (f"{len(files)} files · {len(report['checks']) - failed}/{len(report['checks'])} syntax checks passed · "
                             f"{len(report['findings'])} security flags. Inspect the code and findings before approval.")
        advisory = any(v.get("requires_changes") for v in report["agent_outputs"].values())
        report["mandatory_failures"] = mandatory_failures({"report":report,"test_requested":test_requested})
        report["recommendation"] = "changes_requested" if report["mandatory_failures"] or advisory or report["repair"].get("requires_review") else "manual_review"
        store.update(run_id, report=report)
        store.event(run_id, stage, "completed", report["summary"])
        store.update(run_id, status="awaiting_approval")
        store.event(run_id, "approval", "pending", "Human approval required before export.")
    except Exception as exc:
        store.event(run_id, stage, "failed", f"{type(exc).__name__}: {str(exc)[:250]}")
        store.update(run_id, status="failed", report=report)
