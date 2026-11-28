"""Exercise the exact signed media and bounded invalid copies on a fresh runner."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import plistlib
import runpy
import shutil
import subprocess
import sys
import time

MEDIA = Path(sys.argv[1])
WORK = Path(os.environ["MRK_REFUSAL_WORK"])
SOURCE = "e162063689313421abc8032e5a89b6b226a516ea"
CHECK = runpy.run_path("desktop/tools/macos_update_check.py")
RESULT = {"sourceCommit": SOURCE, "cases": {}, "passed": False}


def invoke(*argv, check=True, timeout=120):
    return subprocess.run(argv, capture_output=True, check=check, timeout=timeout)


@contextmanager
def mounted(image):
    result = invoke("/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-plist", str(image))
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
    assert status != 0 and preserved, case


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
        not_a_volume = WORK / "ordinary-directory"
        not_a_volume.mkdir(mode=0o700)
        check_refusal("unsafe-install-target", installer(package, str(not_a_volume)), baseline)

    # Keep the current product and original frozen image intact. The tested
    # package copy has a truncated archive, without a substituted payload.
    truncated = WORK / "Truncated.pkg"
    with (fixture / "Install.pkg").open("rb") as inp, truncated.open("xb") as out:
        out.write(inp.read(4096))
    check_refusal("damaged-package", installer(truncated), baseline)

    for leaf in fixture.iterdir():
        leaf.chmod(0o644)
    control = WORK / "MatchingProducer.dmg"
    invoke("/usr/bin/hdiutil", "create", "-srcfolder", str(fixture), "-fs", "HFS+", "-format", "UDRO",
           "-volname", "MRK-Matching-Producer-Verification", str(control), timeout=180)
    with mounted(control) as carrier:
        status = installer(carrier / "Install.pkg")
        RESULT["matchingCarrierControl"] = {"installerStatus": status, "originalPreserved": state_read() == baseline}
        snapshot()
        assert status == 0 and state_read() == baseline, "matching synthetic carrier could not prove this route"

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
    assert baseline == state_read()
    RESULT["passed"] = True


try:
    run()
finally:
    snapshot()
