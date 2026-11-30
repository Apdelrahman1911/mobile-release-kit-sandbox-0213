"""Use an isolated APFS image to interrupt the original signed version Save."""

from contextlib import contextmanager
import errno
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile

from macos_release_ui import VERSION_FILE


def command(argv, *, check=True):
    return subprocess.run(argv, capture_output=True, check=check, timeout=50)


@contextmanager
def volume(work, result, need):
    need(Path("/Users/runner/work/_temp").resolve() in work.parents and os.getuid() != 0,
         "APFS-case-requires-owned-disposable-GitHub-console")
    location = Path(tempfile.mkdtemp(prefix="mrk-apfs-", dir=work))
    image = location / "limited.sparseimage"
    mount = location / "volume"
    mount.mkdir()
    mounted = False
    try:
        command(["/usr/bin/hdiutil", "create", "-size", "96m", "-type", "SPARSE",
                 "-fs", "APFS", "-volname", "MRK Disposable Recovery", str(image)])
        outcome = command(["/usr/bin/hdiutil", "attach", "-nobrowse", "-noautoopen", "-owners", "on",
                           "-mountpoint", str(mount), "-plist", str(image)])
        mounted = True
        entries = plistlib.loads(outcome.stdout)["system-entities"]
        targets = [row for row in entries if row.get("mount-point") == str(mount)]
        need(len(targets) == 1 and mount.stat().st_dev != work.stat().st_dev and os.path.ismount(mount),
             "APFS-case-writable-image-not-proven")
        info = plistlib.loads(command(["/usr/sbin/diskutil", "info", "-plist", str(mount)]).stdout)
        need(info.get("FilesystemType") == "apfs" and info.get("MountPoint") == str(mount) and
             0 < info.get("TotalSize", 0) < 125 * 1024 * 1024, "APFS-case-device-size-or-type")
        # Give runner custody of the just-created volume root only if required.
        if not os.access(mount, os.W_OK):
            command(["/usr/bin/sudo", "-n", "/usr/sbin/chown", str(os.getuid()), str(mount)])
        need(os.access(mount, os.W_OK), "disposable-APFS-volume-is-not-owned")
        yield mount
    finally:
        if mounted:
            detached = command(["/usr/bin/hdiutil", "detach", str(mount)], check=False)
            result["isolatedVolumeDetached"] = detached.returncode == 0 and not os.path.ismount(mount)
        # Never traverse an attached volume or obscure the original operation
        # with a cleanup error. Runner disposal owns a still-busy fixture.
        if not os.path.ismount(mount):
            shutil.rmtree(location)


def full(image_mount, result, need):
    allocated_bytes = 0
    filler = image_mount / "outside-project-pressure.bin"
    with filler.open("xb", buffering=0) as stream:
        for size in (1024 * 1024, 64 * 1024, 4096, 512):
            data = os.urandom(size)
            while allocated_bytes <= 96 * 1024 * 1024:
                try:
                    written = stream.write(data)
                    need(written > 0, "APFS-pressure-write-did-not-advance")
                    allocated_bytes += written
                except OSError as error:
                    if error.errno != errno.ENOSPC:
                        raise
                    break
            else:
                raise AssertionError("APFS-pressure-reached-reserved-bound-without-ENOSPC")
    need(0 < allocated_bytes < 96 * 1024 * 1024, "bounded-image-did-not-fill")
    result.update(isolatedVolumeReachedENOSPC=True, pressureBytes=allocated_bytes,
                  kernelReportedResidualBlocks=os.statvfs(image_mount).f_bavail)
    return filler


def exercise(ui, work, result, *, need, pick, inventory):
    original = (work / "MRK Verification Android").resolve(strict=True)
    original_baseline = inventory(original)
    with volume(work, result, need) as mount:
        project = mount / "Disposable version project"
        shutil.copytree(original, project)
        before = inventory(project)
        version = project / VERSION_FILE
        need(version.read_bytes() == b"VERSION_NAME=1.0.0\nBUILD_NUMBER=1\n", "original-APFS-version-fixture")
        pick(ui, project)
        ui.page("Overview")
        ui.click("Edit version & build number", category="disclosuretriangle", contains=True)
        ui.click("Open saved version editor", category="button")
        ui.click("Build number", category="textfield", contains=True)
        ui.keys("command", "a")
        ui.command("text.insert", text="2")
        ui.click("Validate and review values", category="button")
        ui.observe_label("Edit only the two selected value spans", contains=True)
        ui.click("Save version values…", category="button")
        ui.observe_label("Save the new version?", contains=True)
        need(inventory(project) == before, "original-changed-before-APFS-test")
        result["originalExactReviewBeforeDiskPressure"] = True
        filler = full(mount, result, need)
        try:
            ui.check_review_box("I reviewed the change.", contains=True)
            ui.click("Save version values", category="button")
            result["oneReviewedSaveSentWhileVolumeFull"] = True
            need(version.read_bytes() == b"VERSION_NAME=1.0.0\nBUILD_NUMBER=1\n", "signed-ENOSPC-changed-saved-version")
            result["originalVersionPreservedImmediatelyAfterAttempt"] = True
            try:
                ui.observe_label("Version operation settled — no success assumed", contains=True, timeout=15)
            except AssertionError:
                status = ui.command("element.find", selector={"label": "Check version status", "role": "button", "enabled": True})
                if len(status["nodes"]) == 1:
                    ui.click("Check version status", category="button")
                ui.observe_label("Version operation settled — no success assumed", contains=True, timeout=26)
            result["originalSaveSettledWithoutSuccess"] = True
            need(inventory(project) == before, "signed-ENOSPC-changed-project-files")
            result["exactProjectFilesPreservedAtENOSPC"] = True
        finally:
            filler.unlink()
        need(inventory(project) == before and inventory(original) == original_baseline,
             "APFS-recovery-changed-independent-or-original-project")
        result["releasedPressureAndVerifiedIndependentFixture"] = True
        result["passed"] = True
