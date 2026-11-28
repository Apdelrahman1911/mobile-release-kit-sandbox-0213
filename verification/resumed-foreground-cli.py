"""Run bounded, read-only installed CLI journeys in an isolated hosted account."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

work = Path(os.environ["MRK_XCTEST_WORK"]).resolve(strict=True)
media = Path(sys.argv[1])
cli = Path("/Library/Application Support/MobileReleaseKit/Mobile Release Kit.app/Contents/MacOS/mrk")
manifest_bytes = (media/"RELEASE-MANIFEST.json").read_bytes()
manifest = json.loads(manifest_bytes)
assert (manifest["sourceCommit"], manifest["sourceTree"], manifest["buildRun"], manifest["carrierRun"]) == tuple(
    os.environ[name] for name in ("MRK_SOURCE", "MRK_TREE", "MRK_BUILD", "MRK_CARRIER"))
result = {key: manifest[key] for key in ("sourceCommit", "sourceTree", "buildRun", "carrierRun")}
result.update(manifestSha256=hashlib.sha256(manifest_bytes).hexdigest(), packageSha256=manifest["packages"]["Install.pkg"]["sha256"],
              removeSha256=manifest["packages"]["Remove.pkg"]["sha256"], harnessCommit=os.environ["GITHUB_SHA"],
              observations={}, passed=False)

def require(condition, reason):
    if not condition:
        raise AssertionError(reason)

def record(name, facts=True):
    result["observations"][name] = facts

def call(*args):
    child = subprocess.run([cli, *args], capture_output=True, timeout=14)
    require(len(child.stdout) <= 262144 and len(child.stderr) <= 16384, "bounded-cli-output")
    return child

def invoke(*args):
    child = call(*args,"--json")
    return child.returncode,json.loads(child.stdout)

def body(payload, kind):
    element = payload["response"]
    require(element["kind"] == kind, "response-kind")
    return element["value"]

def denied_code(payload):
    if payload.get("ok") is False and "response" not in payload:
        return payload.get("error")
    response = payload.get("response")
    if isinstance(response, dict) and response.get("kind") == "error":
        return response.get("value")
    return None


def wait_for_access(proc, seconds):
    end = time.monotonic()+seconds
    while time.monotonic()<end:
        require(proc.poll() is None, "foreground-exited-before-access")
        code,response = invoke("status")
        if code == 0:
            return response
        require(code in {3,4}, "unexpected-status-while-starting")
        time.sleep(.3)
    raise AssertionError("foreground-access-timeout")

def identity(project):
    return {p.relative_to(project).as_posix(): (p.stat().st_ino, p.stat().st_mode, hashlib.sha256(p.read_bytes()).hexdigest())
            for p in project.rglob("*") if p.is_file() and not p.is_symlink()}

def exercise():
    (work/"evidence").mkdir(mode=0o700)
    installation = subprocess.run([sys.executable,"-I","-B","desktop/tools/macos_release_ui.py","install",str(media),str(work),"--suite","workspace"],
                                  capture_output=True, timeout=260)
    result["installReturn"] = installation.returncode
    require(installation.returncode == 0, "original-installer")
    installed = json.loads((work/"evidence/INSTALLED.json").read_bytes())
    require((installed["sourceCommit"], installed["packageSha256"], installed["nativeSignaturesVerified"]) ==
            (manifest["sourceCommit"], result["packageSha256"], True), "installed-identity")
    subprocess.run(["/usr/bin/codesign","--verify","--strict",cli],capture_output=True,check=True,timeout=20)
    result["installedNativeSignaturesVerified"] = True
    project = (work/"MRK Verification Android").resolve(strict=True)
    require(project.parent == work and project.name == "MRK Verification Android", "fixture-path")
    before = identity(project)
    require(before and all(invoke("status")[0] == code for code in (3,)), "default-off")
    record("default-off")
    invalid = [call("serve-history", "--project", str(project), "--allow-history-read-seconds", limit).returncode for limit in ("0","3601")]
    require(invalid == [2,2], "invalid-foreground-consent")
    record("invalid-consent-refused")
    args = ("serve-history","--project",str(project),"--allow-history-read-seconds")
    first = None
    with (work/"foreground.stdout").open("xb") as stdout, (work/"foreground.stderr").open("xb") as stderr:
        first = subprocess.Popen([cli,*args,"120"],stdout=stdout,stderr=stderr)
        try:
            info = wait_for_access(first,25)
            value = body(info,"info")
            require(value["readOnly"] is True and value["readGrantAuthorizesExecution"] is False
                    and value["requiresRunningDesktop"] is False and value["cachedObservationsAreAuthority"] is False,
                    "foreground-read-only-profile")
            service = info["serviceInstance"]
            require(re.fullmatch(r"[0-9a-f]{32}",service), "service-instance")
            record("foreground-read-only")
            code,payload=invoke("projects")
            require(code == 0, "foreground-projects")
            rows=body(payload,"projects")
            require(len(rows)==1 and re.fullmatch(r"[0-9a-f]{32}",rows[0]["projectId"]), "only-original-project")
            pid=rows[0]["projectId"]
            code,payload=invoke("observe",pid)
            require(code == 0 and body(payload,"observation")["projectId"]==pid, "exact-observation")
            cached=body(payload,"observation")["observation"]
            require(cached is None or cached["stale"] is True, "foreground-never-claims-fresh")
            record("exact-project-observed", {"emptySavedObservation": cached is None, "staleIfPresent": True})
            code,payload=invoke("operations",pid)
            require(code == 0 and body(payload,"operations") == [], "no-invented-history")
            record("empty-history")
            outsider="0" * 31 + ("2" if pid.endswith("1") else "1")
            code,payload=invoke("observe",outsider)
            require(code == 4 and denied_code(payload) == "access_denied", "unscoped-project-not-denied")
            record("unscoped-read-refused")
            # These are status-only probes for nonexisting request identities.
            # Never dispatch an action or open a write session.
            request="2"*32
            probes = ("local-check-status","tool-setup-status","android-build-status","ios-archive-status",
                      "git-index-status","git-commit-status","git-repository-status","git-remote-status",
                      "github-status","identity-request-status","configuration-status","initialization-status","workflow-edit-status",
                      "metadata-text-status","metadata-images-status","local-history-status","store-status","play-cleanup-status")
            closed={}
            for command in probes:
                exit_code, reply=invoke(command,pid,service,request)
                safe_error=denied_code(reply)
                require(exit_code != 0 and isinstance(safe_error,str) and re.fullmatch(r"[a-z_]{1,32}",safe_error),
                        "foreground-restricted-status-outcome")
                closed[command]=[exit_code,safe_error]
                record("restricted-status",closed)
            second=call(*args,"15")
            require(second.returncode==5 and b"No takeover was attempted." in second.stderr, "exclusive-host")
            require(invoke("status")[1]["serviceInstance"]==service, "concurrent-host-changed-original")
            record("parallel-history-refused")
        finally:
            if first.poll() is None:
                first.terminate()
            try:
                result["originalHostExit"]=first.wait(timeout=22)
            except subprocess.TimeoutExpired:
                first.kill()
                first.wait(timeout=10)
                raise AssertionError("original-history-stop-unconfirmed") from None
    require(result["originalHostExit"]==0 and invoke("status")[0]==3, "stop-did-not-retire-access")
    record("signal-stopped-and-unavailable")
    # Reopen explicitly with a short lease, then observe real process exit and
    # a declined client. The prior service instance cannot be reused.
    with (work/"expiry.stdout").open("xb") as stdout, (work/"expiry.stderr").open("xb") as stderr:
        second=subprocess.Popen([cli,*args,"8"],stdout=stdout,stderr=stderr)
        try:
            newer=wait_for_access(second,6)
            require(newer["serviceInstance"]!=service, "new-explicit-host-reused-prior-instance")
            result["expiredHostExit"]=second.wait(timeout=18)
        finally:
            if second.poll() is None:
                second.terminate()
                second.wait(timeout=14)
    require(result["expiredHostExit"]==0 and invoke("status")[0]==3, "expiry-did-not-revoke")
    record("fresh-instance-and-expiry")
    require(identity(project)==before, "project-bytes-or-identities-changed")
    result["exactProjectUnchanged"]=True
    result["passed"]=True

try:
    exercise()
except AssertionError as error:
    reason=str(error)
    result["failure"]=reason if re.fullmatch(r"[a-z-]{1,90}",reason) else "assertion"
except (KeyError,ValueError,TypeError,subprocess.SubprocessError,OSError) as error:
    result["failure"]=type(error).__name__
finally:
    (work/"FOREGROUND.json").write_text(json.dumps(result,sort_keys=True,indent=2)+"\n")
    print(json.dumps(result,sort_keys=True),flush=True)
raise SystemExit(0 if result["passed"] else 1)
