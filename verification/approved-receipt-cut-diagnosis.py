"""Exercise the exact signed media and bounded invalid copies on a fresh runner."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import runpy
import shutil
import subprocess
import sys
import time

MEDIA = Path(sys.argv[1])
WORK = Path(os.environ["MRK_REFUSAL_WORK"])
SOURCE = "40cb526bab5fa275cf1cfa87240af809ec421e7c"
CHECK = runpy.run_path("desktop/tools/macos_update_check.py")
RESULT = {"sourceCommit": SOURCE, "cases": {}, "passed": False}
manifest_bytes = (MEDIA / "RELEASE-MANIFEST.json").read_bytes()
bound = json.loads(manifest_bytes)
assert bound["sourceCommit"] == SOURCE
RESULT.update({key: bound[key] for key in ("sourceTree", "buildRun", "carrierRun")})
RESULT.update(manifestSha256=hashlib.sha256(manifest_bytes).hexdigest(),
              packageSha256=bound["packages"]["Install.pkg"]["sha256"],
              removeSha256=bound["packages"]["Remove.pkg"]["sha256"],
              harnessCommit=os.environ["GITHUB_SHA"])


def invoke(*argv, check=True, timeout=120):
    return subprocess.run(argv, capture_output=True, check=check, timeout=timeout)


@contextmanager
def mounted(image, readonly=True):
    flags = ("-readonly",) if readonly else ()
    result = invoke("/usr/bin/hdiutil", "attach", *flags, "-nobrowse", "-noautoopen", "-plist", str(image))
    mounts = [Path(row["mount-point"]) for row in plistlib.loads(result.stdout)["system-entities"]
              if "mount-point" in row]
    assert len(mounts) == 1 and mounts[0].parent == Path("/Volumes")
    mount = mounts[0]
    try:
        yield mount
    finally:
        for _ in range(4):
            result = invoke("/usr/bin/hdiutil", "detach", str(mount), check=False)
            if result.returncode == 0:
                break
            time.sleep(2)
        assert not mount.exists(), "read-only media did not detach"


def installer(pkg, target="/"):
    return invoke("/usr/bin/sudo", "-n", "/usr/sbin/installer", "-verbose", "-pkg", str(pkg),
                  "-target", target, check=False, timeout=270).returncode


def state_read():
    receipt = CHECK["STATE"] / "installation-v2.json"
    original = invoke("/usr/bin/sudo", "-n", "/bin/cat", str(receipt)).stdout
    app = CHECK["APP"].stat()
    return (hashlib.sha256(original).hexdigest(), app.st_dev, app.st_ino, CHECK["manifest"]())


def snapshot():
    target = WORK / "RESULT.json"
    target.write_text(json.dumps(RESULT, sort_keys=True, indent=2) + "\n")


def check_refusal(case, status, baseline):
    preserved = state_read() == baseline
    RESULT["cases"][case] = {"installerStatus": status, "syntheticFilesReceiptAndAppInodePreserved": preserved}
    snapshot()


def run():
    manifest = json.loads((MEDIA / "RELEASE-MANIFEST.json").read_bytes())
    assert manifest["sourceCommit"] == SOURCE and manifest["version"] == "0.2.13"
    install = MEDIA / "MobileReleaseKit-0.2.13-macos-arm64-Install.dmg"
    remove = MEDIA / "MobileReleaseKit-0.2.13-macos-arm64-Remove.dmg"
    fixture = WORK / "source"
    fixture.mkdir(mode=0o755)
    with mounted(install) as original:
        package = original / "Install.pkg"
        checksum = CHECK["digest"](package)
        assert checksum == manifest["packages"]["Install.pkg"]["sha256"]
        assert installer(package) == 0
        result = CHECK["installed_state"]()
        assert result["sourceCommit"] == SOURCE and result["packageSha256"] == checksum
        RESULT["installSha256"] = checksum
        CHECK["seed_user_data"]()
        baseline = state_read()
        shutil.copyfile(package, fixture / "Install.pkg")
        shutil.copyfile(original / "producer.json", fixture / "producer.json")
        shutil.copyfile(original / "producer.sig", fixture / "producer.sig")
        # Installer resolved an ordinary directory on the startup volume
        # back to that volume. A separate mounted filesystem exercises the
        # distinct target contract that the postinstall hook can observe.
        alternate = WORK / "AlternateTarget.dmg"
        invoke("/usr/bin/hdiutil", "create", "-size", "64m", "-fs", "APFS",
               "-volname", "MRK-Alternate-Target", str(alternate))
        with mounted(alternate, readonly=False) as target:
            assert target.stat().st_dev != Path("/").stat().st_dev
            volume_files = sorted(item.name for item in target.iterdir() if not item.name.startswith("."))
            check_refusal("nonstartup-volume-target", installer(package, str(target)), baseline)
            RESULT["cases"]["nonstartup-volume-target"]["visibleTargetFilesPreserved"] = (
                sorted(item.name for item in target.iterdir() if not item.name.startswith(".")) == volume_files
            )
            snapshot()

    # Keep the current product and original frozen image intact. The tested
    # package copy has a truncated archive, without a substituted payload.
    truncated = WORK / "Truncated.pkg"
    with (fixture / "Install.pkg").open("rb") as inp, truncated.open("xb") as out:
        out.write(inp.read(4096))
    check_refusal("damaged-package", installer(truncated), baseline)

    check_refusal("package-outside-admitted-carrier", installer(fixture / "Install.pkg"), baseline)

    for leaf in fixture.iterdir():
        leaf.chmod(0o644)
    control = WORK / "MatchingProducer.dmg"
    invoke("/usr/bin/hdiutil", "create", "-srcfolder", str(fixture), "-fs", "HFS+", "-format", "UDRO",
           "-volname", "MRK-Matching-Producer-Verification", str(control), timeout=180)
    with mounted(control) as carrier:
        status = installer(carrier / "Install.pkg")
        control_state = CHECK["installed_state"]()
        next_baseline = state_read()
        installed_exact = (control_state["sourceCommit"] == SOURCE and
                           control_state["packageSha256"] == checksum)
        RESULT["matchingCarrierControl"] = {"installerStatus": status, "exactInstall": installed_exact,
                                            "originalUserFilesPreserved": next_baseline[3] == baseline[3]}
        snapshot()
        assert status == 0 and installed_exact and next_baseline[3] == baseline[3], "matching producer control"
        baseline = next_baseline

    # The actual signed installer is reused byte-for-byte, but both sidecars
    # come from the attested remover and belong to a different native role.
    with mounted(remove) as removal:
        for name in ("producer.json", "producer.sig"):
            shutil.copyfile(removal / ("remove-" + name), fixture / name)
    mismatched = WORK / "WrongProducer.dmg"
    invoke("/usr/bin/hdiutil", "create", "-srcfolder", str(fixture), "-fs", "HFS+", "-format", "UDRO",
           "-volname", "MRK-Wrong-Producer-Verification", str(mismatched), timeout=180)
    with mounted(mismatched) as carrier:
        assert CHECK["digest"](carrier / "Install.pkg") == checksum
        check_refusal("mismatched-signed-producer", installer(carrier / "Install.pkg"), baseline)
    RESULT["passed"] = baseline == state_read() and all(
        row["installerStatus"] != 0
        and row["syntheticFilesReceiptAndAppInodePreserved"]
        and row.get("visibleTargetFilesPreserved", True)
        for row in RESULT["cases"].values()
    )
    assert RESULT["passed"], "one or more media refusals were not confirmed"


def run_interruption(checkpoint):
    # This is destructive only to a job's own synthetic installation attempt.
    assert os.getuid() != 0 and os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.environ.get("RUNNER_ARCH") == "ARM64"
    assert WORK.parent == Path(os.environ["RUNNER_TEMP"]) and Path.home() == Path("/Users/runner")
    assert checkpoint in ("before-publication", "after-receipt")
    assert not CHECK["STATE"].exists() and not CHECK["APP"].exists()
    manifest = json.loads((MEDIA / "RELEASE-MANIFEST.json").read_bytes())
    assert manifest["sourceCommit"] == SOURCE and manifest["version"] == "0.2.13"
    user_files = CHECK["seed_user_data"]()
    state_file = CHECK["STATE"] / "installation-v2.json"
    RESULT["installationInterruption"] = receipt = {"checkpoint": checkpoint}
    image = MEDIA / "MobileReleaseKit-0.2.13-macos-arm64-Install.dmg"

    def current_original(package):
        process_rows = invoke("/bin/ps", "-Aww", "-o", "pid=,uid=,lstart=,command=").stdout.decode(errors="replace")
        suffix = " " + str(package)
        candidates = []
        for row in process_rows.splitlines():
            fields = row.split(None, 7)
            if len(fields) != 8 or fields[1] != "0":
                continue
            command = fields[7]
            if not command.endswith(suffix):
                continue
            prefix = command[:-len(suffix)]
            program = prefix.split(" ", 1)[0]
            if program == "./mrk-macos-install" or (
                    program.startswith(("/Library/InstallerSandboxes/", "/private/tmp/PKInstallSandbox")) and
                    program.endswith("/mrk-macos-install")):
                candidates.append((int(fields[0]), tuple(fields[2:7]), command))
        assert len(candidates) <= 1
        return candidates[0] if candidates else None

    with mounted(image) as volume:
        pkg = volume / "Install.pkg"
        digest = CHECK["digest"](pkg)
        RESULT["installSha256"] = digest
        assert digest == manifest["packages"]["Install.pkg"]["sha256"]
        with (WORK / "native-installer.log").open("xb") as retained_output:
            child = subprocess.Popen(
                ("/usr/bin/sudo", "-n", "/usr/sbin/installer", "-verbose", "-pkg", str(pkg), "-target", "/"),
                stdout=retained_output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            )
            watched = time.monotonic() + 210
            interrupted = False
            try:
                while child.poll() is None and time.monotonic() < watched:
                    original = current_original(pkg)
                    ready = not CHECK["STATE"].exists() if checkpoint == "before-publication" else state_file.is_file()
                    if original and ready and original[0] > 1 and original == current_original(pkg):
                        confirmed = not CHECK["STATE"].exists() if checkpoint == "before-publication" else state_file.is_file()
                        if confirmed:
                            sent = invoke("/usr/bin/sudo", "-n", "/bin/kill", "-KILL", str(original[0]), check=False)
                            interrupted = sent.returncode == 0
                            if interrupted:
                                break
                    time.sleep(0.05)
            finally:
                receipt["installerStatus"] = child.wait(timeout=180)
                receipt["specificOriginalInterrupted"] = interrupted
                receipt["originalProcessExited"] = current_original(pkg) is None
                receipt["userFilesAfterInterruptionPreserved"] = CHECK["manifest"]() == user_files
                receipt["receiptPresentAfterInterruption"] = state_file.is_file()
                snapshot()
        assert interrupted and receipt["installerStatus"] != 0 and receipt["originalProcessExited"]
        assert receipt["userFilesAfterInterruptionPreserved"]
        retry = invoke("/usr/bin/sudo", "-n", "/usr/sbin/installer", "-verbose", "-pkg", str(pkg),
                       "-target", "/", check=False, timeout=270)
        receipt["exactRetryInstallerExit"] = retry.returncode
        if retry.returncode != 0:
            retained = invoke("/usr/bin/sudo", "-n", "/usr/bin/tail", "-n", "180", "/var/log/install.log", check=False)
            evidence = (retry.stdout + retry.stderr + retained.stdout)[-512 * 1024:].decode(errors="replace")
            pattern = r"MRK_MACOS_INSTALL_COMPLETED_(REFUSED|UNSETTLED)=reasonSha256=([0-9a-f]{64})"
            literals = set(re.findall(r'"([a-z][a-z0-9-]{2,95})"', Path("desktop/src-tauri/src/bin/macos_install.rs").read_text()))
            vocabulary = {hashlib.sha256(value.encode()).hexdigest(): value for value in literals}
            receipt["originalInstallerRefusals"] = [
                {"settlement": kind, "reasonSha256": sha, "closedReason": vocabulary.get(sha, "unmapped")}
                for kind, sha in sorted(set(re.findall(pattern, evidence)))[:12]
            ]
            receipt["matchingNativeExitDiagnostic"] = bool(receipt["originalInstallerRefusals"])
            state = json.loads(invoke("/usr/bin/sudo", "-n", "/bin/cat", str(state_file)).stdout)
            durable = state.get("current", {}).get("release", {})
            receipt["originalPublishedReceiptStillMatches"] = (durable.get("sourceCommit"), durable.get("packageSha256")) == (SOURCE, digest)
            receipt["userFilesAfterRetryPreserved"] = CHECK["manifest"]() == user_files
            snapshot()
        assert retry.returncode == 0, "exact original reinstall did not settle"
        installed = CHECK["installed_state"]()
        assert (installed["sourceCommit"], installed["packageSha256"]) == (SOURCE, digest)
        assert CHECK["manifest"]() == user_files
        receipt["exactRetryInstalledAndPreservedUserFiles"] = True
    RESULT["passed"] = True

try:
    checkpoint = os.environ.get("MRK_INSTALLER_TEST", "refusals")
    if checkpoint == "refusals":
        run()
    else:
        run_interruption(checkpoint)
finally:
    snapshot()
