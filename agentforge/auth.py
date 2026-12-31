"""Local accounts, opaque sessions, OAuth authorization-code login, optional SMTP."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import threading
import time
import uuid
from email.message import EmailMessage
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

COOKIE = "agentforge_session_v3"
OAUTH_COOKIE = "agentforge_oauth_v3"
SESSION_SECONDS = 7 * 86400
FRESH_SECONDS = 15 * 60
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    value = hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64*1024**2)
    return salt.hex() + ":" + value.hex()


def verify_password(password: str, encoded: str) -> bool:
    try:
        salt, expected = encoded.split(":")
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=3, maxmem=64*1024**2)
        return hmac.compare_digest(actual.hex(), expected)
    except (ValueError, TypeError):
        return False


def email_value(value: str) -> str:
    value = value.strip().casefold()
    if len(value) > 254 or not EMAIL_RE.fullmatch(value):
        raise HTTPException(422, "Enter a valid email address.")
    return value


def app_base():
    base = os.environ.get("AGENTFORGE_BASE_URL", "http://127.0.0.1:8002").rstrip("/")
    u = urlsplit(base)
    if u.scheme not in {"http","https"} or u.hostname not in {"127.0.0.1","localhost"} or u.path or u.query or u.fragment or u.username:
        raise RuntimeError("AGENTFORGE_BASE_URL must be a localhost origin.")
    return base


def provider_config(provider):
    if provider not in {"google","github"}:
        raise HTTPException(404,"Unknown identity provider")
    prefix = "AGENTFORGE_" + provider.upper()
    client_id = os.environ.get(prefix+"_CLIENT_ID")
    secret = os.environ.get(prefix+"_CLIENT_SECRET")
    if not client_id or not secret:
        raise HTTPException(503, provider.title()+" sign-in has not been configured.")
    return client_id, secret, app_base()+"/api/auth/oauth/"+provider+"/callback"


def configured(provider):
    prefix = "AGENTFORGE_" + provider.upper()
    return bool(os.environ.get(prefix+"_CLIENT_ID") and os.environ.get(prefix+"_CLIENT_SECRET"))


def smtp_enabled():
    return bool(os.environ.get("AGENTFORGE_SMTP_HOST") and os.environ.get("AGENTFORGE_SMTP_FROM"))


def send_email(to, purpose, token):
    # Hash fragment keeps one-time token out of HTTP access logs.
    link = app_base()+"/#"+purpose+"="+token
    message = EmailMessage()
    message["From"] = os.environ["AGENTFORGE_SMTP_FROM"]
    message["To"] = to
    message["Subject"] = "AgentForge — "+("verify your email" if purpose=="verify" else "reset your password")
    message.set_content("Open this one-time link on the computer running AgentForge:\n"+link+
                        "\n\nIf you did not request this, ignore this message.")
    host = os.environ["AGENTFORGE_SMTP_HOST"]
    port = int(os.environ.get("AGENTFORGE_SMTP_PORT","587"))
    context=ssl.create_default_context()
    if port==465:
        server=smtplib.SMTP_SSL(host,port,timeout=15,context=context)
    else:
        server=smtplib.SMTP(host,port,timeout=15)
    with server as conn:
        if port!=465: conn.starttls(context=context)
        username=os.environ.get("AGENTFORGE_SMTP_USER")
        if username: conn.login(username,os.environ.get("AGENTFORGE_SMTP_PASSWORD",""))
        conn.send_message(message)


class OAuthConflict(Exception):
    def __init__(self, code):
        self.code=code
        super().__init__(code)


class AuthStore:
    def __init__(self, store):
        self.store=store
        self.dummy=hash_password(secrets.token_urlsafe(24))
        with store.connect() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
              id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
              password_hash TEXT, provider TEXT, provider_subject TEXT,
              verified INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
              UNIQUE(provider, provider_subject)
            );
            CREATE TABLE IF NOT EXISTS identities (
              provider TEXT NOT NULL, subject TEXT NOT NULL,
              user_id TEXT NOT NULL REFERENCES users(id), linked_at INTEGER NOT NULL,
              PRIMARY KEY(provider,subject), UNIQUE(user_id,provider)
            );
            CREATE TABLE IF NOT EXISTS sessions (
              token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
              expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS auth_tokens (
              token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
              purpose TEXT NOT NULL, expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS oauth_states (
              state_hash TEXT PRIMARY KEY, provider TEXT NOT NULL, verifier TEXT NOT NULL, expires INTEGER NOT NULL
            );
            """)
            # Idempotent migration: preserve legacy user IDs and workspace ownership.
            conn.execute("INSERT OR IGNORE INTO identities(provider,subject,user_id,linked_at) SELECT provider,provider_subject,id,created_at FROM users WHERE provider IN ('google','github') AND provider_subject IS NOT NULL")
            columns={r["name"] for r in conn.execute("PRAGMA table_info(oauth_states)")}
            if "purpose" not in columns:
                conn.execute("ALTER TABLE oauth_states ADD COLUMN purpose TEXT NOT NULL DEFAULT 'login'")
            if "owner_id" not in columns:
                conn.execute("ALTER TABLE oauth_states ADD COLUMN owner_id TEXT")
            if "session_hash" not in columns:
                conn.execute("ALTER TABLE oauth_states ADD COLUMN session_hash TEXT")
        self.attempts={}
        self.lock=threading.Lock()

    def throttle(self, key, limit=8):
        stamp=time.time()
        with self.lock:
            self.attempts={k:v for k,v in self.attempts.items() if v and v[-1]>stamp-600}
            hits=[v for v in self.attempts.get(key,[]) if v>stamp-600]
            if len(hits)>=limit: raise HTTPException(429,"Too many attempts. Try again in 10 minutes.")
            if len(self.attempts)>=5000: raise HTTPException(429,"Too many attempts. Try again later.")
            self.attempts[key]=hits+[stamp]

    def user_by_email(self,email):
        with self.store.connect() as conn:
            return conn.execute("SELECT * FROM users WHERE email=?",(email,)).fetchone()

    def register(self,name,email,password):
        with self.store.connect() as conn:
            try:
                user_id=str(uuid.uuid4())
                conn.execute("INSERT INTO users(id,email,name,password_hash,created_at) VALUES(?,?,?,?,?)",
                             (user_id,email,name,hash_password(password),int(time.time())))
            except sqlite3.IntegrityError:
                raise HTTPException(409,"An account already exists for this email. Sign in instead.")
        return self.user_by_email(email)

    def login(self,email,password):
        user=self.user_by_email(email)
        if not verify_password(password, user["password_hash"] if user and user["password_hash"] else self.dummy) or not user or not user["password_hash"]:
            raise HTTPException(401,"Incorrect email or password.")
        return user

    def oauth_user(self,provider,subject,email,name):
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            user=conn.execute("SELECT u.* FROM identities i JOIN users u ON u.id=i.user_id WHERE i.provider=? AND i.subject=?",(provider,subject)).fetchone()
            if user: return user
            if conn.execute("SELECT 1 FROM users WHERE email=?",(email,)).fetchone():
                raise OAuthConflict("existing_account")
            uid=str(uuid.uuid4())
            now=int(time.time())
            conn.execute("INSERT INTO users(id,email,name,provider,provider_subject,verified,created_at) VALUES(?,?,?,?,?,1,?)",
                         (uid,email,name or email,provider,subject,now))
            conn.execute("INSERT INTO identities VALUES(?,?,?,?)",(provider,subject,uid,now))
            return conn.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone()

    def public(self,user):
        with self.store.connect() as conn:
            linked=[r["provider"] for r in conn.execute("SELECT provider FROM identities WHERE user_id=? ORDER BY provider",(user["id"],))]
        return {"id":user["id"],"name":user["name"],"email":user["email"],"verified":bool(user["verified"]),
                "provider":user["provider"] or "email","linked_providers":linked,"has_password":bool(user["password_hash"])}

    def recent(self,request):
        token=request.cookies.get(COOKIE)
        if not token:return False
        with self.store.connect() as conn:
            row=conn.execute("SELECT expires FROM sessions WHERE token_hash=? AND expires>?",(digest(token),int(time.time()))).fetchone()
        return bool(row and row["expires"]>=int(time.time())+SESSION_SECONDS-FRESH_SECONDS)

    def require_recent(self,request):
        user=self.require(request)
        if not self.recent(request):
            raise HTTPException(403,"For account changes, sign out and sign in again, then retry.")
        return user

    def link_identity(self,uid,provider,subject,email,session_hash):
        # Recheck the exact authenticated session in the same transaction as the link.
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            user=conn.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.user_id=? AND s.expires>?",
                              (session_hash,uid,int(time.time()))).fetchone()
            if not user:raise OAuthConflict("link_session_expired")
            if user["email"]!=email:raise OAuthConflict("email_mismatch")
            identity=conn.execute("SELECT user_id FROM identities WHERE provider=? AND subject=?",(provider,subject)).fetchone()
            if identity:
                if identity["user_id"]!=uid:raise OAuthConflict("identity_in_use")
                return
            if conn.execute("SELECT 1 FROM identities WHERE user_id=? AND provider=?",(uid,provider)).fetchone():
                raise OAuthConflict("provider_already_linked")
            conn.execute("INSERT INTO identities VALUES(?,?,?,?)",(provider,subject,uid,int(time.time())))
            conn.execute("UPDATE users SET verified=1 WHERE id=?",(uid,))

    def change_name(self,uid,name):
        with self.store.connect() as conn:
            conn.execute("UPDATE users SET name=? WHERE id=?",(name,uid))
            return conn.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone()

    def set_password(self,request,new_password,current_password):
        user=self.require_recent(request)
        if user["password_hash"]:
            if not current_password or not verify_password(current_password,user["password_hash"]):
                raise HTTPException(401,"Current password is incorrect.")
        elif not user["verified"]:
            raise HTTPException(403,"Verify your email before adding a password.")
        new_hash=hash_password(new_password)
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current=conn.execute("SELECT password_hash FROM users WHERE id=?",(user["id"],)).fetchone()
            if not current or current["password_hash"]!=user["password_hash"]:
                raise HTTPException(409,"Account changed. Sign in again.")
            conn.execute("UPDATE users SET password_hash=? WHERE id=?",(new_hash,user["id"]))
            conn.execute("DELETE FROM sessions WHERE user_id=?",(user["id"],))
            return conn.execute("SELECT * FROM users WHERE id=?",(user["id"],)).fetchone()

    def issue_session(self,uid):
        token=secrets.token_urlsafe(32)
        now=int(time.time())
        with self.store.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE expires<=?",(now,))
            conn.execute("INSERT INTO sessions VALUES(?,?,?)",(digest(token),uid,now+SESSION_SECONDS))
        return token

    def current(self,request):
        token=request.cookies.get(COOKIE)
        if not token: return None
        with self.store.connect() as conn:
            return conn.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires>?",
                                (digest(token),int(time.time()))).fetchone()

    def require(self,request):
        user=self.current(request)
        if not user: raise HTTPException(401,"Sign in to continue.")
        return user

    def revoke(self,request):
        token=request.cookies.get(COOKIE)
        if token:
            with self.store.connect() as conn: conn.execute("DELETE FROM sessions WHERE token_hash=?",(digest(token),))

    def issue_token(self,uid,purpose):
        token=secrets.token_urlsafe(32)
        now=int(time.time())
        with self.store.connect() as conn:
            conn.execute("DELETE FROM auth_tokens WHERE expires<=? OR (user_id=? AND purpose=?)",(now,uid,purpose))
            conn.execute("INSERT INTO auth_tokens VALUES(?,?,?,?)",(digest(token),uid,purpose,now+1800))
        return token

    def consume(self,token,purpose,password=None):
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row=conn.execute("SELECT user_id FROM auth_tokens WHERE token_hash=? AND purpose=? AND expires>?",
                             (digest(token),purpose,int(time.time()))).fetchone()
            if not row: raise HTTPException(400,"Link is invalid or expired.")
            uid=row["user_id"]
            if purpose=="verify":
                conn.execute("UPDATE users SET verified=1 WHERE id=?",(uid,))
            else:
                conn.execute("UPDATE users SET password_hash=? WHERE id=?",(hash_password(password),uid))
                conn.execute("DELETE FROM sessions WHERE user_id=?",(uid,))
            conn.execute("DELETE FROM auth_tokens WHERE token_hash=?",(digest(token),))

    def state(self,provider,purpose="login",owner_id=None,session_hash=None):
        state=secrets.token_urlsafe(32)
        verifier=secrets.token_urlsafe(48)
        with self.store.connect() as conn:
            conn.execute("DELETE FROM oauth_states WHERE expires<=?",(int(time.time()),))
            conn.execute("INSERT INTO oauth_states(state_hash,provider,verifier,expires,purpose,owner_id,session_hash) VALUES(?,?,?,?,?,?,?)",(digest(state),provider,verifier,int(time.time())+600,purpose,owner_id,session_hash))
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        return state,challenge

    def consume_state(self,state,provider,cookie):
        if not state or not cookie or not hmac.compare_digest(state,cookie):
            raise HTTPException(400,"Invalid sign-in state.")
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row=conn.execute("SELECT verifier,purpose,owner_id,session_hash FROM oauth_states WHERE state_hash=? AND provider=? AND expires>?",
                             (digest(state),provider,int(time.time()))).fetchone()
            if not row: raise HTTPException(400,"Sign-in expired. Try again.")
            conn.execute("DELETE FROM oauth_states WHERE state_hash=?",(digest(state),))
            return dict(row)


class Credentials(BaseModel):
    email:str=Field(max_length=254)
    password:str=Field(min_length=1,max_length=128)


class Registration(Credentials):
    name:str=Field(min_length=2,max_length=80)
    password:str=Field(min_length=12,max_length=128)


class ProfileRequest(BaseModel):
    name:str=Field(min_length=2,max_length=80)


class PasswordRequest(BaseModel):
    password:str=Field(min_length=12,max_length=128)
    current_password:str=Field(default="",max_length=128)


class EmailRequest(BaseModel):
    email:str=Field(max_length=254)


class TokenRequest(BaseModel):
    token:str=Field(min_length=20,max_length=100)


class ResetRequest(TokenRequest):
    password:str=Field(min_length=12,max_length=128)


def cookie(response, key, token, max_age):
    response.set_cookie(key,token,max_age=max_age,httponly=True,samesite="lax",secure=app_base().startswith("https://"),path="/")


def login_response(auth,request,user):
    auth.revoke(request)
    result=JSONResponse({"user":auth.public(user)})
    cookie(result,COOKIE,auth.issue_session(user["id"]),SESSION_SECONDS)
    return result


def exchange_identity(provider,code,verifier):
    client_id,secret,redirect=provider_config(provider)
    token_url="https://oauth2.googleapis.com/token" if provider=="google" else "https://github.com/login/oauth/access_token"
    fields={"client_id":client_id,"client_secret":secret,"code":code,"redirect_uri":redirect,"code_verifier":verifier,"grant_type":"authorization_code"}
    with httpx.Client(timeout=15,follow_redirects=False,trust_env=False) as client:
        result=client.post(token_url,data=fields,headers={"Accept":"application/json"})
        result.raise_for_status()
        token=result.json()["access_token"]
        headers={"Authorization":"Bearer "+token,"Accept":"application/json","User-Agent":"AgentForgeAI"}
        if provider=="google":
            response=client.get("https://openidconnect.googleapis.com/v1/userinfo",headers=headers);response.raise_for_status()
            info=response.json()
            if info.get("email_verified") is not True: raise ValueError("Unverified email")
            return str(info["sub"]),email_value(info["email"]),str(info.get("name") or info["email"])[:80]
        response=client.get("https://api.github.com/user",headers=headers);response.raise_for_status()
        info=response.json()
        response=client.get("https://api.github.com/user/emails",headers=headers);response.raise_for_status()
        email=next((e["email"] for e in response.json() if e.get("primary") is True and e.get("verified") is True),None)
        if not email: raise ValueError("Verified primary email required")
        return str(info["id"]),email_value(email),str(info.get("name") or info.get("login") or email)[:80]


def router_for(auth):
    router=APIRouter(prefix="/api/auth")
    def rate(request,action):
        auth.throttle(action+":"+(request.client.host if request.client else "local"))

    @router.get("/config")
    def config():
        return {"google":configured("google"),"github":configured("github"),"smtp":smtp_enabled()}

    @router.get("/me")
    def me(request:Request):
        return {"user":auth.public(auth.require(request))}

    @router.post("/register")
    def register(request:Request,body:Registration):
        rate(request,"register")
        name=body.name.strip()
        if len(name)<2:raise HTTPException(422,"Enter your name.")
        auth.register(name,email_value(body.email),body.password)
        auth.revoke(request)
        result=JSONResponse({"message":"Account created successfully. Sign in to continue."},status_code=201)
        result.delete_cookie(COOKIE,path="/")
        return result

    @router.post("/login")
    def login(request:Request,body:Credentials):
        rate(request,"login")
        return login_response(auth,request,auth.login(email_value(body.email),body.password))

    @router.post("/logout")
    def logout(request:Request):
        auth.revoke(request)
        result=JSONResponse({"status":"signed_out"})
        result.delete_cookie(COOKIE,path="/")
        return result

    @router.post("/verify/send")
    def verify_send(request:Request):
        rate(request,"verify")
        user=auth.require(request)
        if not smtp_enabled():raise HTTPException(503,"Email delivery is not configured.")
        if not user["verified"]:
            try:send_email(user["email"],"verify",auth.issue_token(user["id"],"verify"))
            except Exception:raise HTTPException(503,"Email delivery failed.")
        return {"message":"If verification is needed, check your email."}

    @router.post("/verify")
    def verify(request:Request,body:TokenRequest):
        rate(request,"tokens")
        auth.consume(body.token,"verify")
        return {"message":"Email verified. Sign in or refresh your account."}

    @router.post("/forgot")
    def forgot(request:Request,body:EmailRequest):
        rate(request,"forgot")
        if not smtp_enabled(): raise HTTPException(503,"Password reset email is not configured.")
        user=auth.user_by_email(email_value(body.email))
        if user and user["password_hash"]:
            try:send_email(user["email"],"reset",auth.issue_token(user["id"],"reset"))
            except Exception:pass
        return {"message":"If an eligible account exists, a reset link will be sent."}

    @router.post("/reset")
    def reset(request:Request,body:ResetRequest):
        rate(request,"tokens")
        auth.consume(body.token,"reset",body.password)
        result=JSONResponse({"message":"Password changed. Sign in again."})
        result.delete_cookie(COOKIE,path="/")
        return result

    @router.patch("/profile")
    def profile(request:Request,body:ProfileRequest):
        user=auth.require(request)
        name=body.name.strip()
        if len(name)<2:raise HTTPException(422,"Enter your name.")
        return {"user":auth.public(auth.change_name(user["id"],name))}

    @router.post("/password")
    def password(request:Request,body:PasswordRequest):
        rate(request,"password")
        user=auth.set_password(request,body.password,body.current_password)
        return login_response(auth,request,user)

    def authorization_url(provider,state,challenge):
        client_id,_,redirect=provider_config(provider)
        authorize="https://accounts.google.com/o/oauth2/v2/auth" if provider=="google" else "https://github.com/login/oauth/authorize"
        params={"client_id":client_id,"redirect_uri":redirect,"state":state,"response_type":"code","code_challenge":challenge,
                "code_challenge_method":"S256","scope":"openid email profile" if provider=="google" else "read:user user:email"}
        if provider=="google":params["prompt"]="select_account"
        return authorize+"?"+urlencode(params)

    @router.get("/oauth/{provider}/start")
    def oauth_start(provider:str,request:Request):
        rate(request,"oauth")
        provider_config(provider)
        state,challenge=auth.state(provider)
        result=RedirectResponse(authorization_url(provider,state,challenge),status_code=302)
        cookie(result,OAUTH_COOKIE,state,600)
        return result

    @router.post("/oauth/{provider}/link")
    def oauth_link(provider:str,request:Request):
        rate(request,"link")
        user=auth.require_recent(request)
        provider_config(provider)
        if provider in auth.public(user)["linked_providers"]:
            raise HTTPException(409,"This provider is already linked.")
        state,challenge=auth.state(provider,"link",user["id"],digest(request.cookies[COOKIE]))
        result=JSONResponse({"authorization_url":authorization_url(provider,state,challenge)})
        cookie(result,OAUTH_COOKIE,state,600)
        return result

    @router.get("/oauth/{provider}/callback")
    def oauth_callback(provider:str,request:Request,code:str="",state:str="",error:str=""):
        purpose="login"
        try:
            provider_config(provider)
            flow=auth.consume_state(state,provider,request.cookies.get(OAUTH_COOKIE))
            purpose=flow["purpose"]
            if error or not code:raise OAuthConflict("cancelled")
            if purpose=="link":
                user=auth.current(request)
                session_token=request.cookies.get(COOKIE)
                if not user or user["id"]!=flow["owner_id"] or not session_token or not hmac.compare_digest(digest(session_token),flow["session_hash"] or ""):
                    raise OAuthConflict("link_session_expired")
            subject,email,name=exchange_identity(provider,code,flow["verifier"])
            if not subject or not email:raise OAuthConflict("provider_identity")
            if purpose=="link":
                auth.link_identity(flow["owner_id"],provider,subject,email,flow["session_hash"])
                result=RedirectResponse("/?linked="+provider,status_code=303)
            else:
                user=auth.oauth_user(provider,subject,email,name)
                auth.revoke(request)
                result=RedirectResponse("/",status_code=303)
                cookie(result,COOKIE,auth.issue_session(user["id"]),SESSION_SECONDS)
        except OAuthConflict as exc:
            result=RedirectResponse("/?auth_error="+exc.code+("&settings=1" if purpose=="link" else ""),status_code=303)
        except Exception:
            # Do not include provider responses, tokens or secrets in browser messages.
            result=RedirectResponse("/?auth_error=oauth"+("&settings=1" if purpose=="link" else ""),status_code=303)
        result.delete_cookie(OAUTH_COOKIE,path="/")
        return result

    return router
