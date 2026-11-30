"""Observe the live signed CLI authorization past its documented real deadline."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def inventory(project):
    return {
        entry.relative_to(project).as_posix(): [
            entry.stat().st_ino, entry.stat().st_mode, hashlib.sha256(entry.read_bytes()).hexdigest()
        ] for entry in project.rglob("*") if entry.is_file()
    }


def main(work):
    evidence = work / "evidence"
    source = json.loads((evidence / "INSTALLED.json").read_text())
    result = {"identity": source, "expired": False}
    cli = "/Library/Application Support/MobileReleaseKit/Mobile Release Kit.app/Contents/MacOS/mrk"
    try:
        initial = json.loads((work / "cli-read-lease.json").read_text())
        baseline = initial["projectInventory"]
        project = Path(initial["project"])
        require(project == work / "MRK Verification Android", "unknown-disposable-lease-project")
        require(inventory(project) == baseline, "lease-project-changed-before-wait")
        pid = int(initial["pid"])
        started = initial["startMonotonicSeconds"]
        allowance = initial["remainingAccessMs"] / 1000
        require(0 < allowance <= 3600, "unsupported-read-lease")
        result["initialRemainingSeconds"] = allowance
        deadline = started + allowance
        while (remaining := deadline - time.monotonic()) > 0:
            time.sleep(min(45, remaining))
        for _ in range(4):
            process = subprocess.run([cli, "status", "--json"], capture_output=True, timeout=15)
            reply = json.loads(process.stdout)
            reason = reply.get("error")
            if reply.get("response", {}).get("kind") == "error":
                reason = reply["response"]["value"]
            if process.returncode == 4 and reply.get("version") == 1 and reason == "access_denied":
                break
            time.sleep(5)
        else:
            raise RuntimeError("expired-original-read-grant-not-denied")
        observed = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "command="],
                                  capture_output=True, text=True, timeout=8)
        require(observed.returncode == 0 and "MobileReleaseKitPayload.app/Contents/MacOS/mobile-release-kit-desktop"
                in observed.stdout, "exact-installed-process-no-longer-running")
        require(inventory(project) == baseline, "lease-expiry-changed-project-bytes")
        result.update(expired=True, cliReturn=process.returncode, reason=reason,
                      elapsedMonotonicSeconds=time.monotonic()-started, originalProcessStillRunning=True,
                      exactProjectUnchanged=True)
        return 0
    except Exception as error:
        result["failure"] = str(error)[:160]
        return 1
    finally:
        (evidence / "CLI-ACTUAL-LEASE-EXPIRY.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]).resolve(strict=True)))
