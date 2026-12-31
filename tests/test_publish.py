"""GitHub publication uses HTTP fixtures, never live credentials or repositories."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from agentforge.github_publish import publish, PublishError
from agentforge.main import create_app

TOKEN = "github_pat_" + "f" * 60
RID = "12345678-1234-1234-1234-123456789abc"
BRANCH = "agentforge-" + RID
REPO = "Demo/portfolio"
BASE = "/repos/" + REPO
PARENT, TREE, NEW_TREE, COMMIT = ["a"*40, "b"*40, "c"*40, "d"*40]


def fixture(*, private=True, existing=False, nonstarter=False, collision=False, fail_ref=False, fail_auth=False):
    calls=[]
    def handler(request):
        assert request.url.host == "api.github.com"
        assert request.headers["Authorization"] == "Bearer " + TOKEN
        path=request.url.path
        method=request.method
        body=json.loads(request.content) if request.content else None
        calls.append((method,path,body))
        if fail_auth:
            return httpx.Response(401,json={"message":"do not leak "+TOKEN})
        if path == BASE and method=="GET":
            return httpx.Response(200,json={"full_name":REPO,"private":private,"default_branch":"main"})
        if path == BASE+"/git/ref/heads/"+BRANCH and method=="GET":
            return httpx.Response(200 if existing else 404,json={"object":{"sha":COMMIT}})
        if path == BASE+"/git/ref/heads/main" and method=="GET":
            return httpx.Response(200,json={"object":{"sha":PARENT}})
        if path == BASE+"/git/commits/"+PARENT and method=="GET":
            return httpx.Response(200,json={"tree":{"sha":TREE}})
        if path == BASE+"/git/trees/"+TREE and method=="GET":
            path_name="src" if nonstarter else "LICENSE" if collision else "README.md"
            return httpx.Response(200,json={"tree":[{"path":path_name,"type":"tree" if nonstarter else "blob","mode":"040000" if nonstarter else "100644"}],"truncated":False})
        if path==BASE+"/git/trees" and method=="POST":
            return httpx.Response(201,json={"sha":NEW_TREE})
        if path==BASE+"/git/commits" and method=="POST":
            return httpx.Response(201,json={"sha":COMMIT})
        if path==BASE+"/git/refs" and method=="POST":
            return httpx.Response(422 if fail_ref else 201,json={"ref":"refs/heads/"+BRANCH,"object":{"sha":COMMIT}})
        raise AssertionError((method,path))
    return httpx.MockTransport(handler),calls


class PublishClientTests(unittest.TestCase):
    source_run={"id":RID,"files":{"README.md":"# Sample","main.py":"print('hello')"}}

    def test_success_one_commit_new_branch(self):
        transport,calls=fixture()
        result=publish(self.source_run,REPO,TOKEN,transport=transport)
        self.assertEqual(result["commit"],COMMIT)
        self.assertEqual(result["branch"],BRANCH)
        writes=[(p,b) for m,p,b in calls if m=="POST"]
        self.assertEqual([p for p,_ in writes],[BASE+"/git/trees",BASE+"/git/commits",BASE+"/git/refs"])
        self.assertEqual(writes[0][1]["base_tree"],TREE)
        self.assertEqual({e["path"]:e["content"] for e in writes[0][1]["tree"]},self.source_run["files"])
        self.assertEqual(writes[1][1]["parents"],[PARENT])
        self.assertEqual(writes[2][1],{"ref":"refs/heads/"+BRANCH,"sha":COMMIT})
        self.assertTrue(all(m in ("GET","POST") for m,_,_ in calls))
        self.assertNotIn(TOKEN,json.dumps(result))

    def test_invalid_inputs_and_credentials_never_contact_github(self):
        transport,calls=fixture()
        for r,t,files in [("https://evil.example",TOKEN,self.source_run["files"]), (REPO,"bad",self.source_run["files"]),
                          (REPO,TOKEN,{"main.py":"x='"+TOKEN+"'"}), (REPO,TOKEN,{"key.pem":"text"})]:
            with self.assertRaises(PublishError):
                publish(dict(self.source_run,files=files),r,t,transport=transport)
        self.assertEqual(calls,[])

    def test_public_explicit_permission(self):
        transport,calls=fixture(private=False)
        with self.assertRaisesRegex(PublishError,"public"):
            publish(self.source_run,REPO,TOKEN,transport=transport)
        self.assertEqual(len(calls),1)
        result=publish(self.source_run,REPO,TOKEN,allow_public=True,transport=transport)
        self.assertFalse(result["private"])

    def test_existing_branch_and_existing_code_never_written(self):
        for flags in ({"existing":True},{"nonstarter":True}):
            transport,calls=fixture(**flags)
            with self.assertRaises(PublishError):
                publish(self.source_run,REPO,TOKEN,transport=transport)
            self.assertTrue(all(m=="GET" for m,_,_ in calls))

    def test_existing_license_preserved(self):
        transport,calls=fixture(collision=True)
        with self.assertRaisesRegex(PublishError,"license"):
            publish(dict(self.source_run,files={"LICENSE":"replacement"}),REPO,TOKEN,transport=transport)
        self.assertTrue(all(m=="GET" for m,_,_ in calls))

    def test_errors_redacted_and_no_force_push(self):
        transport,calls=fixture(fail_auth=True)
        with self.assertRaises(PublishError) as error:
            publish(self.source_run,REPO,TOKEN,transport=transport)
        self.assertNotIn(TOKEN,str(error.exception))
        self.assertEqual(error.exception.status,403)
        transport,calls=fixture(fail_ref=True)
        with self.assertRaisesRegex(PublishError,"new branch"):
            publish(self.source_run,REPO,TOKEN,transport=transport)
        self.assertTrue(all(m in ("GET","POST") for m,_,_ in calls))


class PublishEndpointTests(unittest.TestCase):
    def test_auth_approval_confirmation_and_audit(self):
        with tempfile.TemporaryDirectory() as td, TestClient(create_app(Path(td)/"test.db")) as client:
            body={"repository":REPO,"confirmed":True}
            headers={"X-AgentForge-GitHub-Token":TOKEN}
            self.assertEqual(client.post("/api/runs/"+RID+"/publish",json=body,headers=headers).status_code,401)
            client.post("/api/auth/register",json={"name":"Test User","email":"test@example.com","password":"Password123!"})
            client.post("/api/auth/login",json={"email":"test@example.com","password":"Password123!"})
            rid=client.post("/api/runs",json={"title":"Portfolio","prompt":"Create a simple Python CLI","template":"cli"}).json()["id"]
            path="/api/runs/"+rid+"/publish"
            with patch("agentforge.main.publish") as remote:
                self.assertEqual(client.post(path,json=body,headers=headers).status_code,409)
                remote.assert_not_called()
                self.assertEqual(client.post("/api/runs/"+rid+"/decision",json={"decision":"approved"}).status_code,200)
                self.assertEqual(client.post(path,json=dict(body,confirmed=False),headers=headers).status_code,422)
                remote.assert_not_called()
                branch="agentforge-"+rid
                remote.return_value={"repository":REPO,"branch":branch,"base_branch":"main","commit":COMMIT,
                                     "url":"https://github.com/"+REPO+"/tree/"+branch,"private":True,"file_count":4}
                res=client.post(path,json=body,headers=headers)
                self.assertEqual(res.status_code,200,res.text)
                self.assertEqual(res.json()["branch"],branch)
                self.assertEqual(client.get("/api/runs/"+rid).json()["publications"][0]["commit"],COMMIT)
                self.assertNotIn(TOKEN,client.get("/api/runs/"+rid).text)
                self.assertEqual(client.post(path,json=body,headers=headers).status_code,409)
                remote.assert_called_once()
                client.post("/api/auth/logout")
                client.post("/api/auth/register",json={"name":"Other User","email":"other@example.com","password":"Password123!"})
                client.post("/api/auth/login",json={"email":"other@example.com","password":"Password123!"})
                self.assertEqual(client.post(path,json=body,headers=headers).status_code,404)
                remote.assert_called_once()
