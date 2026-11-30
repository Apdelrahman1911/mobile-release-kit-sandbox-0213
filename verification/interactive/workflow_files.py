"""Separate read-only workflow proposals from native local workflow writes."""

import base64
import json
from pathlib import Path
import tempfile

from fixtures import tree_inventory
from macos_release_ui import need, until


def exercise(ui, work, result, *, pick):
    spec = Path("desktop/native/macos-normal-ui/MRKNormalAppUITests/Fixtures/normal-project-v1.json")
    data = json.loads(spec.read_bytes())
    dec = lambda item: base64.b64decode(item, validate=True)
    with tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp") as fixture:
        project = Path(fixture).resolve(strict=True) / "project"
        expected = {Path(k).relative_to("project").as_posix(): dec(v) for k, v in data["stages"]["workflows"].items()}
        need(len(expected) == 4 and all(k.startswith(".github/workflows/") for k in expected), "invalid-exact-workflow-fixture")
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

        except Exception:
            if ui.ownership_conflict:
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
        result["fourExactReviewedCallerBytesPersisted"] = True
        result["passed"] = True
