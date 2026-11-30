"""Separate read-only workflow proposals from native local workflow writes."""

import base64
import hashlib
import json
import re
from pathlib import Path
import tempfile

from fixtures import tree_inventory
from macos_release_ui import need, until
from mobile_release.api._github_setup import propose_github_setup


def read_preview_metadata(ui, path, byte_count, digest):
    count_label = f"{byte_count} UTF-8 bytes"
    count = ui.command("element.find", selector={"label_contains": count_label})["nodes"]
    hashes = ui.command("element.find", selector={"label_contains": digest})["nodes"]
    if count and hashes:
        return {"path": path, "byteCount": byte_count, "sha256": digest, "observedVia": "accessibility"}

    # WebKit can omit the expanded metadata from the accessibility snapshot.
    # Read the original rendered labels from a snapshot-bound signed app frame.
    screenshot, rows = ui.console_observation(f"{Path(path).stem}-preview-integrity")
    labels = [row["text"] for row in rows]
    anchors = [row for row in rows if count_label in row["text"] and "Core-reported SHA256" in row["text"]]
    need(len(anchors) == 1, "rendered-workflow-preview-byte-count-did-not-match")
    method = "console-screenshot"
    if digest not in labels:
        # Vision can misread a letter or numeral in the hash. Select the
        # actual read-only text below the byte-count row in the disposable
        # console and copy it through the standard macOS copy shortcut.
        anchor = anchors[0]
        candidates = [row for row in rows if 0 < row["y"] - anchor["y"] < 0.045
                      and re.fullmatch(r"[A-Za-z0-9]{56,72}", row["text"])]
        need(len(candidates) == 1, "rendered-workflow-digest-line-was-not-unique")
        row = candidates[0]
        ui.command("clipboard.set", text="")
        try:
            ui.command("pointer.click", x=round(row["x"] * ui.screen["width"]),
                       y=round(row["y"] * ui.screen["height"]), count=2, settle="fast", return_diff=True)
            ui.keys("command", "c")
            need(ui.command("clipboard.get")["text"] == digest, "selected-workflow-preview-digest-did-not-match")
        finally:
            ui.command("clipboard.set", text="")
        method = "original-console-copy"
    return {"path": path, "byteCount": byte_count, "sha256": digest,
            "observedVia": method, "evidence": screenshot}


def exercise(ui, work, result, *, pick, strict_preview=False):
    spec = Path("desktop/native/macos-normal-ui/MRKNormalAppUITests/Fixtures/normal-project-v1.json")
    data = json.loads(spec.read_bytes())
    dec = lambda item: base64.b64decode(item, validate=True)
    with tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp") as fixture:
        project = Path(fixture).resolve(strict=True) / "project"
        draft = json.loads(dec(data["files"]["project/release/mobile-release.json"]))
        proposal = propose_github_setup(draft, "Example/mobile-release-kit", "a" * 40, None)
        expected = {row["path"]: row["content"].encode("utf-8") for row in proposal["workflows"]}
        fixture_paths = {Path(k).relative_to("project").as_posix() for k in data["stages"]["workflows"]}
        need(proposal["state"] == "proposed" and set(expected) == fixture_paths and len(expected) == 4,
             "invalid-current-exact-workflow-fixture")
        for name, encoded in data["files"].items():
            if name.startswith("project/"):
                destination = project.parent / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(dec(encoded))
        pristine = tree_inventory(project)
        pick(ui, project)
        ui.page("GitHub")
        ui.click("Release workflows", category="radiobutton", region="GitHub tasks")
        ui.observe_label("Choose workflow templates", role="heading")
        ui.edit("Toolkit repository", "Example/mobile-release-kit")
        ui.edit("Full toolkit commit", "a" * 40)
        try:
            ui.click("Preview without saving (optional)", category="button")
            preview = "Optional preview: proposed files and checklist · available"
            ui.observe_label(preview, role="disclosuretriangle")
            ui.click(preview, category="disclosuretriangle")
            ui.observe_label("Four read-only workflow previews", contains=True)
            for name in expected:
                ui.observe_label(name, contains=True)
            need(tree_inventory(project) == pristine, "passive-workflow-preview-changed-fixture")
            result["fourExactPathsInReadOnlyPreview"] = True
            if strict_preview:
                receipts = []
                for name, body in expected.items():
                    digest = hashlib.sha256(body).hexdigest()
                    ui.click(name, contains=True, category="disclosuretriangle")
                    try:
                        receipts.append(read_preview_metadata(ui, name, len(body), digest))
                    except Exception as error:
                        if ui.ownership_conflict:
                            raise
                        result.setdefault("previewMetadataReadbackFailures", []).append(
                            {"path": name, "reason": f"{type(error).__name__}: {error}"[:180]})
                    ui.click(name, contains=True, category="disclosuretriangle")
                need(tree_inventory(project) == pristine, "expanded-passive-preview-changed-fixture")
                result["observedPreviewDigestAndByteCount"] = receipts
                result["fourOriginalPreviewDigestAndByteCountReadBack"] = len(receipts) == 4

        except Exception:
            if strict_preview or ui.ownership_conflict:
                raise
            result["optionalPreviewDidNotReturnOriginalFourPaths"] = True
            need(tree_inventory(project) == pristine, "optional-preview-attempt-changed-fixture")
        ui.click("Review local workflow files", category="button")
        result["separateOriginalNativeReviewRequested"] = True
        review = "Confirm reviewed local files"

        def reveal_review(title):
            try:
                return ui.observe_label(title, role="button", timeout=18)
            except AssertionError:
                ui.click("Check workflow status", category="button", region="Local GitHub workflow files")
                return ui.observe_label(title, role="button", timeout=25)
        reveal_review(review)
        ui.click(review, category="button")
        ui.observe_label("Apply this four-caller bundle?", contains=True)
        apply = "Apply reviewed local files"
        need(not ui.observe_label(apply, role="button")["enabled"], "workflow-apply-enabled-without-consent")
        ui.click("Keep reviewing", category="button")
        need(tree_inventory(project) == pristine, "cancel-changed-workflow-fixture")
        result["actualWorkflowWriteCancellationPreservedFiles"] = True
        ui.click(review, category="button")
        ui.check_review_box("I reviewed all four paths and complete before/after text.", contains=True)
        ui.click(apply, category="button")
        def exact():
            return all((project / k).is_file() and (project / k).read_bytes() == v for k, v in expected.items())
        until(exact, 25, "the-four-exact-reviewed-workflows-did-not-persist")
        actual = tree_inventory(project)
        need({k: v for k, v in actual.items() if k not in expected} == pristine, "reviewed-workflows-wrote-unrelated-files")
        ui.observe_label("Reviewed local workflow bundle installed", role="heading")
        result["fourExactReviewedCallerBytesPersisted"] = True
        candidate = project / ".github/workflows/mobile-candidate.yml"
        customization = b"# Disposable exact user-owned change remains unchanged\n" + candidate.read_bytes()
        if strict_preview:
            original_inode = candidate.stat().st_ino
            replacement = candidate.with_suffix(".test-replacement")
            replacement.write_bytes(customization)
            replacement.replace(candidate)
            need(candidate.stat().st_ino != original_inode, "disposable-customization-did-not-replace-original-inode")
        else:
            candidate.write_bytes(customization)
        customized = tree_inventory(project)
        ui.click("Review local workflow files", category="button")
        try:
            ui.observe_label("Local workflow bundle refused", role="heading", timeout=17)
        except AssertionError:
            ui.click("Check workflow status", category="button", region="Local GitHub workflow files")
            ui.observe_label("Local workflow bundle refused", role="heading", timeout=26)
        ui.observe_label("existing_workflow_differs", contains=True)
        need(not ui.command("element.find", selector={"label": review, "role": "button", "enabled": True})["nodes"]
             and tree_inventory(project) == customized and candidate.read_bytes() == customization,
             "customized-caller-received-authority-or-changed-project")
        result["exactCustomizedCallerRefusedWithoutAnyChange"] = True
        result["passed"] = not result.get("previewMetadataReadbackFailures")
