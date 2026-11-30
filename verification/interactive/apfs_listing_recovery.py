"""Hit actual APFS pressure with an approved, disposable large listing image."""

import os
import stat
from pathlib import Path
import struct
import zlib

from apfs_recovery import full, volume
from fixtures import tree_inventory
from macos_release_ui import need, until
from mobile_release.init_transaction import IMAGE_STATE_NAMES


def exercise(ui, work, result, *, configure, pick, restart=None, close=None, fixed_staging=False):
    from shutil import copytree

    fixture = work / "MRK Verification Android"
    baseline_fixture = tree_inventory(fixture)
    file = work / "synthetic-pressure.png"
    width, height = 1080, 1920

    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    def png(pixels):
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
                chunk(b"IDAT", zlib.compress(pixels, 1)) + chunk(b"IEND", b""))

    pixels = b"".join(b"\0" + os.urandom(width * 3) for _ in range(height))
    file.write_bytes(png(pixels))
    exact_input = file.read_bytes()
    with volume(work, result, need) as mount:
        project = mount / "Disposable APFS Listing"
        copytree(fixture, project)
        expected = Path("public/store/android/fr-FR/images/phoneScreenshots/synthetic-pressure.png")
        target = project / expected
        if fixed_staging:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(png(bytes(height * (1 + width * 3))))
            target.chmod(0o640)
            sibling_row = b"\0" + bytes([96]) * (width * 3)
            target.with_name("sibling.png").write_bytes(png(sibling_row * height))
        pristine = tree_inventory(project)
        configure(ui, project)

        def review_copy():
            pick(ui, file)
            if fixed_staging:
                ui.check_review_box("Replace only the existing public copy at", contains=True)
            ui.click("Review exact copy choices", category="button")
            ui.observe_label(expected.as_posix(), contains=True)
            if fixed_staging:
                ui.observe_label("Replace this exact public copy", contains=True)

        review_copy()
        need(tree_inventory(project) == pristine, "large-review-changed-files-before-consent")
        result["largeBlueprintReviewedWithoutMutation"] = True
        if fixed_staging:
            # Leave room for the transaction header and the first write, and
            # keep remaining usable space below the exact incoming image size.
            filler = mount / "outside-project-pressure.bin"
            def available_bytes():
                info = os.statvfs(mount)
                return info.f_bavail * info.f_frsize
            with filler.open("xb", buffering=0) as stream:
                for _ in range(192):
                    if available_bytes() <= 4 * 1024**2:
                        break
                    stream.write(os.urandom(512 * 1024))
            result["bytesAvailableBeforeReviewedApply"] = available_bytes()
        else:
            filler = full(mount, result, need)
        try:
            free = os.statvfs(mount)
            available = free.f_bavail * free.f_frsize
            if fixed_staging:
                need(1024**2 <= available <= 4 * 1024**2, "pressure-outside-partial-write-window")
            need(len(exact_input) > available and len(exact_input) < 10 * 1024**2,
                 "image-does-not-exceed-remaining-bounded-volume-allocation")
            ui.check_review_box("I reviewed every destination, replacement and final order.", contains=True)
            ui.click("Confirm local image copy", category="button")
            result["oneExactImageCopySubmittedWhileDiskFull"] = True
            terminal = {"Image review ended", "Image operation is unverified", "Image copy or cleanup is unconfirmed",
                        "Image recovery needs attention", "Images written; completion needs attention",
                        "Reviewed public images copied locally"}
            def observe_terminal():
                nodes = ui.command("tree.snapshot", format="full", limit=450)["nodes"]
                values = {node.get(key) for node in nodes for key in ("name", "text")}
                states = values & terminal
                return sorted(states) if states else None
            try:
                result["originalOutcomeHeadings"] = until(observe_terminal, 13, "original-full-copy-still-unresolved")
            except AssertionError:
                ui.click("Observe original status", category="button")
                result["originalOutcomeHeadings"] = until(observe_terminal, 28, "no-original-full-copy-outcome")
            result["originalsPreservedAfterFullCopyAttempt"] = (
                {k: v for k, v in tree_inventory(project).items() if k in pristine} == pristine and file.read_bytes() == exact_input)
            if fixed_staging:
                need(result["originalsPreservedAfterFullCopyAttempt"] and tree_inventory(project) == pristine,
                     "pressure-changed-existing-image-or-left-files-in-the-journal")
                need(result["originalOutcomeHeadings"] == ["Image review ended"], "patched-staging-did-not-settle")
                ui.click("Native outcome, not a retry receipt", category="disclosuretriangle")
                expected_facts = {"Native finality": "settled", "Effect": "not_started", "Journal": "clean",
                                  "Core resources": "settled", "Core reason": "filesystem_error"}
                observed = {}
                frames = []
                for attempt in range(3):
                    evidence, rows = ui.console_observation(f"original-apfs-settlement-{attempt + 1}")
                    frames.append(evidence)
                    for label, expected_value in expected_facts.items():
                        matches = [row for row in rows if row["text"] == label]
                        if len(matches) != 1:
                            continue
                        anchor = matches[0]
                        right = [row for row in rows if row["x"] > anchor["x"] and
                                 abs(row["y"] - anchor["y"]) <= 0.006]
                        below = [row for row in rows if 0.006 < row["y"] - anchor["y"] <= 0.050 and
                                 abs(row["x"] - anchor["x"]) <= 0.10]
                        adjacent = min(right, key=lambda row: row["x"], default=None) or min(
                            below, key=lambda row: row["y"], default=None)
                        if adjacent and adjacent["text"] == expected_value:
                            observed[label] = expected_value
                    result["observedOriginalSettlementFacts"] = observed
                    result["originalSettlementConsoleEvidence"] = frames
                    if observed == expected_facts:
                        break
                    title = ui.observe_label("Native outcome, not a retry receipt", role="disclosuretriangle", timeout=5)
                    bounds = title["bounds"]
                    if not title["visible"]:
                        _, title = ui.reveal("Native outcome, not a retry receipt", category="disclosuretriangle")
                        bounds = title["bounds"]
                    ui.command("pointer.scroll", x=bounds["x"] + bounds["width"] // 2,
                               y=bounds["y"] + bounds["height"] // 2, dy=3)
                need(observed == expected_facts, "rendered-original-apfs-settlement-did-not-match")
                need(not any(os.path.lexists(project / name) for name in IMAGE_STATE_NAMES),
                     "patched-original-retained-a-journal-directory")
                result["originalEnospcSettledCleanlyWithExistingFilesPreserved"] = True
            else:
                result["unapprovedTargetAbsentAfterFullCopyAttempt"] = not target.exists()
                need(result["originalsPreservedAfterFullCopyAttempt"] and result["unapprovedTargetAbsentAfterFullCopyAttempt"],
                     "full-recovery-copy-exposed-unconfirmed-bytes")
        finally:
            filler.unlink()
        need(tree_inventory(fixture) == baseline_fixture and file.read_bytes() == exact_input,
             "full-disposable-copy-changed-original-source")
        result["pressureClearedAndIndependentSourcePreserved"] = True
        if result["originalOutcomeHeadings"] == ["Image recovery needs attention"]:
            if restart:
                ui.observe_label("This project needs a separate image recovery inspection", contains=True)
                interrupted = tree_inventory(project)
                journal = {key: value for key, value in interrupted.items() if key not in pristine}
                need(journal and not target.exists(), "expected-original-journal-not-retained")
                result["recoveryPromptAndRetainedJournalObserved"] = True
                restart(result)
                need(tree_inventory(project) == interrupted, "ordinary-restart-altered-original-recovery-state")
                result["originalJournalPreservedAcrossOrdinaryRestart"] = True
                if not ui.command("element.find", selector={"label": project.name, "role": "heading"})["nodes"]:
                    from workspace import pick_project
                    pick_project(ui, project)
                ui.project_name = project.name
                ui.page("Store listing")
            ui.click("Inspect image recovery", category="button")
            try:
                ui.observe_label("Inspected image recovery action", contains=True, timeout=15)
            except AssertionError:
                ui.click("Observe original status", category="button")
                ui.observe_label("Inspected image recovery action", contains=True, timeout=24)
            ui.observe_label(expected.as_posix(), contains=True)
            result["originalFullDiskJournalOfferedBoundRecovery"] = True
            ui.click("Review inspected recovery action", category="button")
            recovery = "Apply reviewed recovery"
            need(not ui.observe_label(recovery, role="button")["enabled"], "unreviewed-original-recovery-exposed-apply")
            ui.check_review_box("I reviewed the exact restoration/cleanup action and admitted public paths.", contains=True)
            ui.click(recovery, category="button")
            try:
                ui.observe_label("Reviewed image recovery completed", role="heading", timeout=16)
            except AssertionError:
                ui.click("Observe original status", category="button")
                ui.observe_label("Reviewed image recovery completed", role="heading", timeout=25)
            need(tree_inventory(project) == pristine, "native-full-disk-recovery-did-not-retire-original-journal-cleanly")
            result["separatelyConsentedRecoveryRetiredJournalAndPreservedProject"] = True
        elif result["originalOutcomeHeadings"] != ["Image review ended"] or tree_inventory(project) != pristine:
            # Never clear an uncertain original or consume it as retry authority.
            return
        try:
            ui.reveal("Choose image files…", category="button", enabled=True, actionable=True)
        except AssertionError:
            ui.click("Cancel / close original review", category="button")
            ui.reveal("Choose image files…", category="button", enabled=True, actionable=True)
        review_copy()
        need(tree_inventory(project) == pristine, "fresh-reviewed-retry-mutated-before-consent")
        ui.check_review_box("I reviewed every destination, replacement and final order.", contains=True)
        ui.click("Confirm local image copy", category="button")
        try:
            ui.observe_label("Reviewed public images copied locally", role="heading", timeout=15)
        except AssertionError:
            ui.click("Observe original status", category="button")
            ui.observe_label("Reviewed public images copied locally", role="heading", timeout=25)
        actual = tree_inventory(project)
        need(target.is_file() and target.read_bytes() == exact_input and
             {k: v for k, v in actual.items() if k != expected.as_posix()} ==
             {k: v for k, v in pristine.items() if k != expected.as_posix()},
             "recovered-fresh-copy-did-not-match-original-reviewed-operation")
        result["freshAuthorizedRetryCompletedWithExactOutput"] = True
        if fixed_staging:
            need(stat.S_IMODE(target.stat().st_mode) == 0o640 and file.read_bytes() == exact_input,
                 "fresh-copy-changed-the-destination-mode-or-source")
            result["replacementPreservedModeAndSource"] = True
            restart(result)
            need(tree_inventory(project) == actual and tree_inventory(fixture) == baseline_fixture,
                 "restart-changed-the-settled-image-or-independent-project")
            result["committedReplacementPersistedAfterRestart"] = True
            close()
            result["reopenedSignedAppQuitNormallyBeforeDetach"] = True
            need(tree_inventory(project) == actual and file.read_bytes() == exact_input,
                 "ordinary-quit-changed-the-committed-files")
    need(result.get("isolatedVolumeDetached"), "disposable-volume-did-not-detach")
    result["passed"] = True
