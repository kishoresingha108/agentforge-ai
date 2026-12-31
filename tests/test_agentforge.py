"""Integration and isolated engine tests (no paid API or network required)."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from agentforge.engine import starter, validate_files
from agentforge.llm import source_snapshot
from agentforge.main import create_app


class FakeResponse:
    def __init__(self, value): self.value=value
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def read(self,n): return json.dumps(self.value).encode()


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "test.db"
        self.client = TestClient(create_app(self.path))
        self.client.__enter__()
        response=self.client.post("/api/auth/register",json={"name":"Kishore Test","email":"test@example.com","password":"ExamplePass123!"})
        self.assertEqual(response.status_code,201,response.text)
        self.assertEqual(self.client.get("/api/auth/me").status_code,401)
        self.assertEqual(self.client.post("/api/auth/login",json={"email":"test@example.com","password":"ExamplePass123!"}).status_code,200)

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def create(self, **values):
        payload = {"title": "Inventory API", "prompt": "Create a minimal inventory service", **values}
        res = self.client.post("/api/runs", json=payload)
        self.assertEqual(res.status_code, 202, res.text)
        rid = res.json()["id"]
        run = self.client.get("/api/runs/" + rid).json()
        return rid, run

    def test_health_and_dashboard(self):
        self.assertEqual(self.client.get("/api/health").json()["execution"], "opt_in_docker")
        self.assertIn("AgentForge AI", self.client.get("/").text)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)

    def test_build_and_export_gate(self):
        rid, run = self.create()
        self.assertEqual(run["status"], "awaiting_approval", run["events"])
        self.assertEqual(run["provider"], "offline")
        self.assertIn("main.py", run["files"])
        self.assertIn("test_main.py", run["files"])
        self.assertIn("inventory_api", run["files"]["main.py"])
        self.assertEqual(len(run["report"]["findings"]), 0)
        self.assertTrue(all(c["status"] == "passed" for c in run["report"]["checks"]))
        self.assertEqual([e["stage"] for e in run["events"] if e["status"] == "completed"],
                         ["planner", "developer", "tester", "security", "reviewer"])
        self.assertEqual(self.client.get(f"/api/runs/{rid}/export").status_code, 409)
        self.assertEqual(self.client.post(f"/api/runs/{rid}/decision", json={"decision":"approved","note":"Reviewed"}).status_code, 200)
        self.assertEqual(self.client.post(f"/api/runs/{rid}/decision", json={"decision":"rejected"}).status_code, 409)
        response = self.client.get(f"/api/runs/{rid}/export")
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertIn("source/main.py", archive.namelist())
            metadata=json.loads(archive.read("agentforge-report.json"))
            self.assertEqual(metadata["approval_note"], "Reviewed")
            self.assertEqual(metadata["status"], "approved")

    def test_review_flags_code_preserves_source(self):
        files={"main.py":'import os\npassword = "example-value"\nos.system("echo hello")\n', "broken.py":"def broken(\n", "config.json":"{"}
        rid, run=self.create(mode="review", provider="offline", files=files)
        self.assertEqual(run["files"], files)
        self.assertEqual(run["provider"], "offline")
        self.assertEqual(run["report"]["recommendation"], "changes_requested")
        self.assertEqual(sum(c["status"]=="failed" for c in run["report"]["checks"]),2)
        self.assertEqual({f["rule"] for f in run["report"]["findings"]},{"hardcoded-secret","risky-call"})
        self.assertEqual(self.client.post(f"/api/runs/{rid}/decision",json={"decision":"rejected"}).status_code,200)
        self.assertEqual(self.client.get(f"/api/runs/{rid}/export").status_code,409)

    def test_invalid_inputs(self):
        for path in ["../outside.py","/absolute.py","C:/path.py","a\\b.py",".git/config",".github/workflows/run.yml","NUL.py",".env","folder//a.py"]:
            with self.subTest(path=path):
                response=self.client.post("/api/runs",json={"title":"Review","prompt":"Inspect this", "mode":"review","files":{path:"x=1"}})
                self.assertEqual(response.status_code,422,response.text)
        self.assertEqual(self.client.get("/api/runs/not-found").status_code,404)
        self.assertEqual(self.client.post("/api/runs",json={"title":"Review","prompt":"Inspect this","mode":"review","files":{}}).status_code,422)

    def test_contextual_python_syntax(self):
        _,run=self.create(mode="review",files={"main.py":"return 2"})
        self.assertEqual(run["report"]["checks"][0]["status"],"failed")

    def test_cross_origin_mutation_rejected(self):
        response=self.client.post("/api/runs",headers={"Origin":"https://other.example"},json={"title":"Review","prompt":"Inspect this"})
        self.assertEqual(response.status_code,403)

    def test_untrusted_host(self):
        self.assertEqual(self.client.get("/api/health", headers={"Host":"untrusted.example"}).status_code,400)

    def test_persistence(self):
        rid, _=self.create(template="cli")
        new=TestClient(create_app(self.path))
        with new:
            self.assertEqual(new.post("/api/auth/login",json={"email":"test@example.com","password":"ExamplePass123!"}).status_code,200)
            self.assertEqual(new.get("/api/runs/"+rid).json()["status"],"awaiting_approval")
            self.assertEqual(new.get("/api/runs").json()[0]["id"],rid)

    def fake_model(self, *, broken=False, worsening=False, review_issue=False):
        calls = []
        inspection = {"summary":"Reviewed source", "issues":[], "requires_changes":False, "suggestions":[]}
        def response(request, timeout):
            import json
            body=json.loads(request.data)
            role=body["messages"][0]["content"].split("AgentForge's ")[1].split(" agent.")[0]
            ctx=json.loads(body["messages"][1]["content"])
            calls.append((role,ctx,body))
            payload = dict(inspection)
            if role=="planner":
                payload={"plan":["Implement small service","Inspect tests"],"acceptance_criteria":["Working minimal API"]}
            elif role=="developer" and ctx["mode"]=="build":
                payload={"summary":"Generated source","files":[{"path":"main.py","content":"def broken(\n" if broken else "print('hello')"},
                         {"path":"README.md","content":"# Hello"},{"path":"test_main.py","content":"def test_example(): pass"}]}
            elif role=="repair":
                payload={"summary":"Repaired code","files":[{"path":"main.py","content":"import os\nos.system('echo x')" if worsening else "def fixed(): return 1"},
                         {"path":"README.md","content":"# Hello"},{"path":"test_main.py","content":"def test_example(): pass"}]}
            elif role=="reviewer":
                payload={"summary":"Final advisory assessment","next_steps":["Run tests manually"],"requires_changes":False}
            elif role=="tester" and review_issue:
                payload={**inspection,"requires_changes":True,"issues":["Missing coverage"]}
            return FakeResponse({"message":{"content":json.dumps(payload)}, "prompt_eval_count":12,"eval_count":42,"eval_duration":2_000_000_000})
        return calls,response

    def test_ollama_five_roles_stub(self):
        calls, responder=self.fake_model()
        with patch("agentforge.llm.urlopen",side_effect=responder):
            rid, run=self.create(provider="ollama")
        self.assertEqual(run["status"],"awaiting_approval",run["events"])
        self.assertEqual([r for r,_,_ in calls],["planner","developer","tester","security","reviewer"])
        self.assertEqual(calls[1][1]["plan"],["Implement small service","Inspect tests"])
        self.assertIn("main.py",calls[2][1]["files"])
        self.assertEqual(run["report"]["usage"],{"input_tokens":60,"output_tokens":210})
        self.assertEqual(run["report"]["model_calls"][0]["tokens_per_second"],21)
        self.assertEqual(run["report"]["recommendation"],"manual_review")
        self.assertFalse(run["report"]["repair"]["attempted"])
        self.assertEqual(self.client.get(f"/api/runs/{rid}/export").status_code,409)

    def test_ollama_repair_and_reinspect(self):
        calls,responder=self.fake_model(broken=True)
        with patch("agentforge.llm.urlopen",side_effect=responder):
            _,run=self.create(provider="ollama")
        self.assertEqual(run["status"],"awaiting_approval",run["events"])
        self.assertEqual([r for r,_,_ in calls],["planner","developer","tester","security","repair","tester","security","reviewer"])
        self.assertEqual(run["report"]["repair"]["before"]["syntax_failed"],1)
        self.assertEqual(run["report"]["repair"]["after"]["syntax_failed"],0)
        self.assertTrue(run["report"]["repair"]["accepted"])
        self.assertIn("fixed",run["files"]["main.py"])
        self.assertEqual(run["report"]["repair"]["changed_files"],["main.py"])

    def test_ollama_rejects_worsening_repair(self):
        calls,responder=self.fake_model(broken=True,worsening=True)
        with patch("agentforge.llm.urlopen",side_effect=responder):
            _,run=self.create(provider="ollama")
        self.assertEqual(run["status"],"awaiting_approval",run["events"])
        self.assertFalse(run["report"]["repair"]["accepted"])
        self.assertIn("broken",run["files"]["main.py"])
        self.assertEqual(run["report"]["recommendation"],"changes_requested")

    def test_repair_that_leaves_syntax_failure_is_rejected(self):
        calls,responder=self.fake_model(broken=True)
        def response(req,timeout):
            output=responder(req,timeout)
            if calls[-1][0]=="repair":
                val=output.value
                payload=json.loads(val["message"]["content"])
                payload["files"][0]["content"]="def still_broken("
                val["message"]["content"]=json.dumps(payload)
            return output
        with patch("agentforge.llm.urlopen",side_effect=response):
            rid,run=self.create(provider="ollama")
        self.assertFalse(run["report"]["repair"]["accepted"])
        self.assertEqual(self.client.post("/api/runs/"+rid+"/decision",json={"decision":"approved"}).status_code,409)

    def test_ollama_review_preserves_source(self):
        calls,responder=self.fake_model(review_issue=True)
        files={"main.py":"print('unchanged')"}
        with patch("agentforge.llm.urlopen",side_effect=responder):
            _,run=self.create(provider="ollama",mode="review",files=files)
        self.assertEqual(run["status"],"awaiting_approval",run["events"])
        self.assertEqual(run["files"],files)
        self.assertEqual(len(calls),5)
        self.assertFalse(run["report"]["repair"]["attempted"])
        self.assertEqual(run["report"]["recommendation"],"changes_requested")

    def test_ollama_failure_stub(self):
        with patch("agentforge.llm.urlopen",side_effect=ConnectionError("offline")):
            _,run=self.create(provider="ollama")
        self.assertEqual(run["status"],"failed")
        self.assertIn("Planner model call failed",run["events"][-1]["message"])

    def test_invalid_model_output_fails(self):
        with patch("agentforge.llm.urlopen",return_value=FakeResponse({"message":{"content":"{}"}})):
            _,run=self.create(provider="ollama")
        self.assertEqual(run["status"],"failed")

    def test_model_inventory(self):
        with patch("agentforge.llm.urlopen",return_value=FakeResponse({"models":[{"name":"qwen2.5-coder:7b","size":4700000000}]})):
            data=self.client.get("/api/models").json()
        self.assertTrue(data["online"])
        self.assertEqual(data["models"][0]["name"],"qwen2.5-coder:7b")

    def test_snapshot_limits_and_explicit_omissions(self):
        snap=source_snapshot({"main.py":"x"*6000,"README.md":"y"*6000},max_chars=5000)
        self.assertLessEqual(sum(map(len,snap["files"].values())),5000)
        self.assertEqual(len(snap["omitted_or_truncated"]),2)

    def test_cloud_model_rejected(self):
        response=self.client.post("/api/runs",json={"title":"Review","prompt":"Inspect this","provider":"ollama","model":"example:cloud"})
        self.assertEqual(response.status_code,422)

    def test_signed_out_cannot_access_workspaces(self):
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.get("/api/runs").status_code,401)
        self.assertEqual(self.client.post("/api/runs",json={"title":"Test","prompt":"Create a thing"}).status_code,401)
        self.assertEqual(self.client.post("/api/auth/login",json={"email":"test@example.com","password":"wrong"}).status_code,401)
        self.assertEqual(self.client.post("/api/auth/login",json={"email":"test@example.com","password":"ExamplePass123!"}).status_code,200)
        self.assertIn("HttpOnly",self.client.post("/api/auth/login",json={"email":"test@example.com","password":"ExamplePass123!"}).headers["set-cookie"])

    def test_workspace_owner_isolation(self):
        rid,_=self.create()
        with TestClient(create_app(self.path)) as other:
            self.assertEqual(other.post("/api/auth/register",json={"name":"Other User","email":"other@example.com","password":"OtherPass123!"}).status_code,201)
            self.assertEqual(other.post("/api/auth/login",json={"email":"other@example.com","password":"OtherPass123!"}).status_code,200)
            self.assertEqual(other.get("/api/runs").json(),[])
            self.assertEqual(other.get("/api/runs/"+rid).status_code,404)
            self.assertEqual(other.post("/api/runs/"+rid+"/decision",json={"decision":"approved"}).status_code,404)
            self.assertEqual(other.get("/api/runs/"+rid+"/export").status_code,404)

    def test_syntax_and_security_block_approval(self):
        for source in ("def broken(", "import os\nos.system('echo hi')"):
            rid,run=self.create(mode="review",files={"main.py":source})
            self.assertTrue(run["report"]["mandatory_failures"])
            self.assertEqual(self.client.post("/api/runs/"+rid+"/decision",json={"decision":"approved"}).status_code,409)
            self.assertEqual(self.client.get("/api/runs/"+rid+"/export").status_code,409)
            self.assertEqual(self.client.post("/api/runs/"+rid+"/decision",json={"decision":"rejected"}).status_code,200)

    def test_opt_in_runtime_must_pass(self):
        with patch("agentforge.main.sandbox_status",return_value={"available":True}),patch("agentforge.engine.execute_tests",return_value={"status":"failed","tests":1,"failures":1,"errors":0,"skipped":0}):
            rid,run=self.create(template="cli",run_tests=True)
        self.assertEqual(run["report"]["runtime"]["status"],"failed")
        self.assertEqual(self.client.post("/api/runs/"+rid+"/decision",json={"decision":"approved"}).status_code,409)
        with patch("agentforge.main.sandbox_status",return_value={"available":True}),patch("agentforge.engine.execute_tests",return_value={"status":"passed","tests":2,"failures":0,"errors":0,"skipped":0}):
            rid,run=self.create(template="cli",run_tests=True)
        self.assertEqual(run["report"]["runtime"]["status"],"passed")
        self.assertEqual(self.client.post("/api/runs/"+rid+"/decision",json={"decision":"approved"}).status_code,200)

    def test_no_docker_does_not_execute_on_host(self):
        with patch("agentforge.main.sandbox_status",return_value={"available":False}):
            self.assertEqual(self.client.post("/api/runs",json={"title":"Test","prompt":"Build a small CLI","run_tests":True}).status_code,422)

    def test_oauth_disabled_without_credentials(self):
        import os
        with patch.dict(os.environ,{"AGENTFORGE_GOOGLE_CLIENT_ID":"","AGENTFORGE_GOOGLE_CLIENT_SECRET":""}):
            self.assertFalse(self.client.get("/api/auth/config").json()["google"])
            self.assertEqual(self.client.get("/api/auth/oauth/google/start",follow_redirects=False).status_code,503)

    def test_oauth_state_and_verified_identity(self):
        import os
        from urllib.parse import urlparse,parse_qs
        with patch.dict(os.environ,{"AGENTFORGE_GOOGLE_CLIENT_ID":"test-id","AGENTFORGE_GOOGLE_CLIENT_SECRET":"test-secret"}):
            self.client.post("/api/auth/logout")
            r=self.client.get("/api/auth/oauth/google/start",follow_redirects=False)
            self.assertEqual(r.status_code,302)
            state=parse_qs(urlparse(r.headers["location"]).query)["state"][0]
            self.assertIn("code_challenge",r.headers["location"])
            with patch("agentforge.auth.exchange_identity",return_value=("subject-1","oauth@example.com","OAuth User")) as exchange:
                self.assertEqual(self.client.get("/api/auth/oauth/google/callback",params={"code":"fake","state":"wrong"},follow_redirects=False).headers["location"],"/?auth_error=oauth")
                self.assertFalse(exchange.called)
                r=self.client.get("/api/auth/oauth/google/start",follow_redirects=False)
                state=parse_qs(urlparse(r.headers["location"]).query)["state"][0]
                self.assertEqual(self.client.get("/api/auth/oauth/google/callback",params={"code":"fake","state":state},follow_redirects=False).headers["location"],"/")
                self.assertTrue(exchange.called)
                self.assertTrue(self.client.get("/api/auth/me").json()["user"]["verified"])
                self.assertEqual(self.client.get("/api/auth/oauth/google/callback",params={"code":"fake","state":state},follow_redirects=False).headers["location"],"/?auth_error=oauth")

    def test_email_tokens_one_time_and_reset_revokes_sessions(self):
        auth=self.client.app.state.auth
        user=auth.user_by_email("test@example.com")
        verify=auth.issue_token(user["id"],"verify")
        self.assertEqual(self.client.post("/api/auth/verify",json={"token":verify}).status_code,200)
        self.assertTrue(self.client.get("/api/auth/me").json()["user"]["verified"])
        self.assertEqual(self.client.post("/api/auth/verify",json={"token":verify}).status_code,400)
        reset=auth.issue_token(user["id"],"reset")
        self.assertEqual(self.client.post("/api/auth/reset",json={"token":reset,"password":"NewPassword123!"}).status_code,200)
        self.assertEqual(self.client.get("/api/auth/me").status_code,401)
        self.assertEqual(self.client.post("/api/auth/login",json={"email":"test@example.com","password":"ExamplePass123!"}).status_code,401)
        self.assertEqual(self.client.post("/api/auth/login",json={"email":"test@example.com","password":"NewPassword123!"}).status_code,200)

    def test_limits_and_duplicate_paths(self):
        for f in [{"a.py":"x"*40001},{"a.py":"x","A.py":"y"},{"a":"x","a/b":"y"},{"a.py":"x\0y"}]:
            with self.assertRaises(ValueError): validate_files(f)

    def test_generated_cli_real_unit_tests(self):
        # Execute only the known, trusted deterministic template in this test,
        # not arbitrary files submitted by users or produced by an LLM.
        import subprocess, sys
        files=starter({"title":"Task formatter","prompt":"Normalize tasks","template":"cli"})
        with tempfile.TemporaryDirectory() as directory:
            for name,source in files.items(): (Path(directory)/name).write_text(source,encoding="utf-8")
            result=subprocess.run([sys.executable,"-m","unittest","-v"],cwd=directory,capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_generated_api_real_unit_tests(self):
        import subprocess, sys
        files=starter({"title":"Inventory API","prompt":"Minimal sample","template":"api"})
        with tempfile.TemporaryDirectory() as directory:
            for name,source in files.items(): (Path(directory)/name).write_text(source,encoding="utf-8")
            result=subprocess.run([sys.executable,"-m","unittest","-v"],cwd=directory,capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)


if __name__=="__main__":
    unittest.main()
