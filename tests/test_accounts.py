"""Account linking with simulated provider responses; no external accounts required."""
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse, parse_qs

from fastapi.testclient import TestClient
from agentforge.main import create_app
from agentforge.auth import COOKIE, digest

class AccountTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"test.db"
        self.env=patch.dict(os.environ,{f"AGENTFORGE_{p}_{k}":"fixture" for p in ("GOOGLE","GITHUB") for k in ("CLIENT_ID","CLIENT_SECRET")})
        self.env.start()
        self.client=TestClient(create_app(self.path))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None,None,None)
        self.env.stop()
        self.tmp.cleanup()

    def start(self,provider,link=False):
        if link:
            response=self.client.post(f"/api/auth/oauth/{provider}/link")
            self.assertEqual(response.status_code,200,response.text)
            url=response.json()["authorization_url"]
        else:
            response=self.client.get(f"/api/auth/oauth/{provider}/start",follow_redirects=False)
            self.assertEqual(response.status_code,302,response.text)
            url=response.headers["location"]
        return parse_qs(urlparse(url).query)["state"][0]

    def callback(self,provider,state,email="same@example.com",subject=None):
        with patch("agentforge.auth.exchange_identity",return_value=(subject or provider+"-123",email,"Original User")):
            return self.client.get(f"/api/auth/oauth/{provider}/callback",params={"code":"fixture","state":state},follow_redirects=False).headers["location"]

    def google_login(self):
        self.assertEqual(self.callback("google",self.start("google")),"/")
        return self.client.get("/api/auth/me").json()["user"]

    def test_same_email_requires_explicit_link_and_preserves_run(self):
        owner=self.google_login()
        run=self.client.post("/api/runs",json={"title":"Sample","prompt":"Create a small CLI","template":"cli"}).json()["id"]
        self.client.post("/api/auth/logout")
        self.assertEqual(self.callback("github",self.start("github")),"/?auth_error=existing_account")
        self.assertEqual(self.client.get("/api/auth/me").status_code,401)
        self.google_login()
        state=self.start("github",True)
        self.assertEqual(self.callback("github",state),"/?linked=github")
        account=self.client.get("/api/auth/me").json()["user"]
        self.assertEqual(account["id"],owner["id"])
        self.assertEqual(account["linked_providers"],["github","google"])
        self.assertEqual(self.callback("github",state),"/?auth_error=oauth")
        self.client.post("/api/auth/logout")
        self.assertEqual(self.callback("github",self.start("github")),"/")
        self.assertEqual(self.client.get("/api/auth/me").json()["user"]["id"],owner["id"])
        self.assertEqual(self.client.get("/api/runs/"+run).status_code,200)

    def test_wrong_email_does_not_link(self):
        self.google_login()
        self.assertEqual(self.callback("github",self.start("github",True),email="other@example.com"),"/?auth_error=email_mismatch&settings=1")
        self.assertEqual(self.client.get("/api/auth/me").json()["user"]["linked_providers"],["google"])

    def test_link_needs_recent_session(self):
        self.google_login()
        token=self.client.cookies.get(COOKIE)
        with self.client.app.state.store.connect() as conn:
            conn.execute("UPDATE sessions SET expires=? WHERE token_hash=?",(int(time.time())+86400,digest(token)))
        self.assertEqual(self.client.post("/api/auth/oauth/github/link").status_code,403)
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.post("/api/auth/oauth/github/link").status_code,401)

    def test_link_bound_to_session(self):
        self.google_login()
        state=self.start("github",True)
        # Revoke old session and issue another cookie without replacing the state cookie.
        token=self.client.cookies.get(COOKIE)
        auth=self.client.app.state.auth
        uid=self.client.get("/api/auth/me").json()["user"]["id"]
        with self.client.app.state.store.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=?",(digest(token),))
        self.client.cookies.set(COOKIE,auth.issue_session(uid),domain="testserver.local",path="/")
        self.assertEqual(self.callback("github",state),"/?auth_error=link_session_expired&settings=1")
        self.assertEqual(self.client.get("/api/auth/me").json()["user"]["linked_providers"],["google"])

    def test_register_redirect_to_login_and_add_password(self):
        r=self.client.post("/api/auth/register",json={"name":"Local User","email":"local@example.com","password":"LocalPassword123!"})
        self.assertEqual(r.status_code,201)
        self.assertNotIn("user",r.json())
        self.assertEqual(self.client.get("/api/auth/me").status_code,401)
        owner=self.google_login()
        self.assertFalse(owner["has_password"])
        self.assertEqual(self.client.patch("/api/auth/profile",json={"name":"New Name"}).json()["user"]["name"],"New Name")
        self.assertEqual(self.client.post("/api/auth/password",json={"password":"AddedPassword123!"}).status_code,200)
        self.client.post("/api/auth/logout")
        r=self.client.post("/api/auth/login",json={"email":owner["email"],"password":"AddedPassword123!"})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()["user"]["id"],owner["id"])
        self.assertEqual(self.client.post("/api/auth/password",json={"password":"ChangedPassword123!","current_password":"wrong"}).status_code,401)

    def test_legacy_migration_preserves_user(self):
        # Re-create legacy state by removing the new identity table and inserting old data.
        with self.client.app.state.store.connect() as conn:
            conn.execute("DROP TABLE identities")
            conn.execute("INSERT INTO users(id,email,name,provider,provider_subject,verified,created_at) VALUES(?,?,?,?,?,1,?)",("legacy-id","same@example.com","Legacy User","google","google-123",int(time.time())))
        with TestClient(create_app(self.path)) as migrated:
            original=self.client
            self.client=migrated
            try:
                self.assertEqual(self.google_login()["id"],"legacy-id")
                self.assertEqual(self.callback("github",self.start("github",True)),"/?linked=github")
                self.assertEqual(self.client.get("/api/auth/me").json()["user"]["linked_providers"],["github","google"])
            finally:self.client=original
