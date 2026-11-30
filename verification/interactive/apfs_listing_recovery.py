"""Hit actual APFS pressure with an approved, disposable large listing image."""

import os
from pathlib import Path
import struct
import zlib

from apfs_recovery import full, volume
from fixtures import tree_inventory
from macos_release_ui import need


def exercise(ui, work, result, *, configure, pick):
    from shutil import copytree

    fixture = work / "MRK Verification Android"
    baseline_fixture = tree_inventory(fixture)
    file = work / "synthetic-pressure.png"
    width, height = 1080, 1920

    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    pixels = b"".join(b"\0" + os.urandom(width * 3) for _ in range(height))
    file.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
                     chunk(b"IDAT", zlib.compress(pixels, 1)) + chunk(b"IEND", b""))
    exact_input = file.read_bytes()
    with volume(work, result, need) as mount:
        project = mount / "Disposable APFS Listing"
        copytree(fixture, project)
        pristine = tree_inventory(project)
        configure(ui, project)
        pick(ui, file)
        ui.click("Review exact copy choices", category="button")
        expected = Path("public/store/android/fr-FR/images/phoneScreenshots/synthetic-pressure.png")
        target = project / expected
        ui.observe_label(expected.as_posix(), contains=True)
        need(tree_inventory(project) == pristine, "large-review-changed-files-before-consent")
        result["largeBlueprintReviewedWithoutMutation"] = True
        filler = full(mount, result, need)
        try:
            stat = os.statvfs(mount)
            need(len(exact_input) > stat.f_bavail * stat.f_frsize and len(exact_input) < 10 * 1024**2,
                 "image-does-not-exceed-remaining-bounded-volume-allocation")
            ui.check_review_box("I reviewed every destination, replacement and final order.", contains=True)
            ui.click("Confirm local image copy", category="button")
            result["oneExactImageCopySubmittedWhileDiskFull"] = True
            status = ui.command("element.find", selector={"label": "Observe original status", "role": "button", "enabled": True})
            if len(status["nodes"]) == 1:
                ui.click("Observe original status", category="button")
            result["originalsPreservedAfterFullCopyAttempt"] = (
                {k: v for k, v in tree_inventory(project).items() if k in pristine} == pristine and file.read_bytes() == exact_input)
            result["unsignedTargetAbsentAfterFullCopyAttempt"] = not target.exists()
            need(result["originalsPreservedAfterFullCopyAttempt"] and result["unsignedTargetAbsentAfterFullCopyAttempt"],
                 "full-recovery-copy-exposed-unconfirmed-bytes")
            rows = ui.command("tree.snapshot", format="full", limit=450)["nodes"]
            joined = " ".join((row.get("name") or "") + " " + (row.get("text") or "") for row in rows)
            public_codes = ("recovery required", "No success", "outcome is unverified", "Image copy did not complete",
                            "Copy did not complete", "Image copy needs attention", "no changes")
            result["originalUnconfirmedOrFailedLabels"] = [item for item in public_codes if item.casefold() in joined.casefold()]
        finally:
            filler.unlink()
        need(tree_inventory(fixture) == baseline_fixture and file.read_bytes() == exact_input,
             "full-disposable-copy-changed-original-source")
        result["pressureClearedAndIndependentSourcePreserved"] = True
        # A surviving recovery journal stays owned by the original operation.
        # The failure path must not delete or replay it to manufacture a pass.
        result["passed"] = bool(result["originalUnconfirmedOrFailedLabels"])
