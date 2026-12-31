"""Opt-in Docker test execution; never run untrusted code directly on host."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import uuid

IMAGE = "python:3.12-slim"
TIMEOUT = 60
LOG_LIMIT = 64000
RUNNER = r"""
import json, os, sys, unittest
from pathlib import Path
root = Path('/work')
for name, content in json.load(sys.stdin).items():
    p = root / name
    if not p.resolve().is_relative_to(root):
        raise ValueError('Unsafe file path')
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding='utf-8')
os.chdir(root)
sys.path.insert(0, str(root))
start = 'tests' if (root/'tests').is_dir() else '.'
suite = unittest.defaultTestLoader.discover(start, pattern='test*.py')
result = unittest.TextTestRunner(verbosity=2).run(suite)
print('AF_TEST_RESULT=' + json.dumps({'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped)}), flush=True)
sys.exit(0 if result.wasSuccessful() and result.testsRun > len(result.skipped) else 1)
"""


def sandbox_status():
    if os.environ.get("AGENTFORGE_ENABLE_DOCKER_TESTS")!="1":
        return {"available":False,"message":"Docker runner disabled by operator. Static validation remains available."}
    if not shutil.which("docker"):
        return {"available":False,"message":"Docker CLI is not installed."}
    try:
        result=subprocess.run(["docker","image","inspect",IMAGE],capture_output=True,timeout=5,
                              check=False)
        if result.returncode!=0:
            return {"available":False,"message":"Start Docker Desktop and pull python:3.12-slim manually."}
        return {"available":True,"message":"Isolated Python standard-library test runner ready."}
    except (OSError,subprocess.TimeoutExpired):
        return {"available":False,"message":"Docker did not respond."}


def run_tests(files):
    status=sandbox_status()
    if not status["available"]:
        return {"status":"unavailable","message":status["message"]}
    name="agentforge-test-"+uuid.uuid4().hex
    # No host bind mounts, secret/environment forwarding, network, privileges or automatic image pull.
    cmd=["docker","run","--rm","--pull","never","--name",name,"--network","none",
         "--read-only","--tmpfs","/work:rw,noexec,nosuid,nodev,size=32m,mode=1777",
         "--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m,mode=1777",
         "--user","65534:65534","--cap-drop","ALL","--security-opt","no-new-privileges",
         "--pids-limit","64","--memory","384m","--memory-swap","384m",
         "--cpus","1","--log-driver","none","--workdir","/work","-i",IMAGE,
         "python","-I","-B","-c",RUNNER]
    captured=bytearray()
    proc=None
    truncated=False
    try:
        proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        def write():
            try:
                proc.stdin.write(json.dumps(files).encode())
                proc.stdin.close()
            except (BrokenPipeError,OSError):pass
        def read():
            nonlocal truncated
            while True:
                chunk=proc.stdout.read(4096)
                if not chunk:break
                captured.extend(chunk)
                if len(captured)>LOG_LIMIT:
                    del captured[:len(captured)-LOG_LIMIT]
                    truncated=True
        writer=threading.Thread(target=write,daemon=True)
        reader=threading.Thread(target=read,daemon=True)
        writer.start();reader.start()
        try:
            exit_code=proc.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()
            return {"status":"failed","message":"Test container exceeded 60-second limit.","log":captured.decode(errors="replace")[-8000:]}
        reader.join(timeout=3)
        output=captured.decode(errors="replace")
        result=None
        for line in output.splitlines():
            if line.startswith("AF_TEST_RESULT="):
                try:result=json.loads(line.split("=",1)[1])
                except ValueError:pass
        if not isinstance(result,dict) or any(not isinstance(result.get(k),int) or result[k]<0 for k in ("tests","failures","errors","skipped")):
            return {"status":"failed","message":"Test runner did not return a test result.","log":output[-8000:]}
        passed=exit_code==0 and result["tests"]>result["skipped"] and not result["failures"] and not result["errors"]
        return {"status":"passed" if passed else "failed",**result,"log":output[-8000:],
                "log_truncated":truncated,"message":"Unit tests completed." if passed else "Unit tests failed or no non-skipped tests ran."}
    except OSError:
        return {"status":"unavailable","message":"Could not launch Docker test runner."}
    finally:
        if proc is not None:
            if proc.poll() is None:proc.kill()
            try:proc.wait(timeout=3)
            except subprocess.TimeoutExpired:pass
        try:subprocess.run(["docker","rm","-f",name],capture_output=True,timeout=5,check=False)
        except (OSError,subprocess.TimeoutExpired):pass
