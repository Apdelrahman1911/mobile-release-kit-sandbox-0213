"""Observe exact signed Git consent under a controlled working-file edit."""

from pathlib import Path
import subprocess

from fixtures import normalized_project, tree_inventory
from macos_release_ui import need


def exercise(ui, work, result, choose_project):
    owned, project = normalized_project(work)
    with owned:
        git = ["/usr/bin/git", "--no-optional-locks", "-C", str(project)]
        def read(*args):
            return subprocess.check_output(git + list(args), timeout=16)
        files = ("public/version.properties", "review-binary.dat")
        plain = project / files[0]
        binary = project / files[1]
        initial = plain.read_bytes()
        proposed = b"VERSION_NAME=1.0.0\nBUILD_NUMBER=31\n"
        racing = b"VERSION_NAME=1.0.0\nBUILD_NUMBER=32\n"
        expected_binary = bytes(range(128)) + b"synthetic Git worktree input"
        plain.write_bytes(proposed)
        binary.write_bytes(expected_binary)
        index = project / ".git/index"
        original_index = index.read_bytes()
        original_head = read("symbolic-ref", "HEAD")
        original_refs = read("for-each-ref", "refs/heads")
        original_cached = read("diff", "--cached", "--name-only")
        need(original_cached == b"" and initial != proposed and initial != racing, "not-a-pristine-owned-review-fixture")

        choose_project(ui, project)
        ui.page("GitHub")
        ui.click("Connect", category="radiobutton", region="GitHub tasks")
        ui.click("Check local Git access", category="button")
        ui.observe_label("Local Git reader available", role="heading")
        changes = "Local Git changes"
        ui.click("Refresh changes", category="button", region=changes)
        ui.observe_label("Local Git read finished", role="heading", timeout=45)
        ui.click("Check local Git actions", category="button", region=changes)
        for name in files:
            ui.check_review_box("Select " + name)
        ui.click("Review files to stage", category="button", region=changes)
        try:
            stage = ui.observe_label("Stage these files", role="button", timeout=18)
        except AssertionError:
            ui.click("Check action", category="button", region="Local Git action status")
            stage = ui.observe_label("Stage these files", role="button", timeout=26)
        need(not stage["enabled"], "multipath-stage-enabled-without-explicit-authorization")
        result["originalMultiPathBinaryReviewRequiresConsent"] = True
        need(index.read_bytes() == original_index and plain.read_bytes() == proposed and binary.read_bytes() == expected_binary,
             "opening-original-index-review-changed-fixture")
        # Simulate another local editor changing the exact owned file after
        # review, before consent. This is the only independent worktree write.
        plain.write_bytes(racing)
        changed = tree_inventory(project)
        result["controlledWorkingFileRaceAfterReview"] = True
        ui.check_review_box("I reviewed all listed files, including any contents not shown here.", contains=True)
        ui.click("Stage these files", category="button")
        result["oneOriginalStageSubmitted"] = True
        try:
            ui.observe_label("Git action needs attention", role="heading", timeout=15)
        except AssertionError:
            status = ui.command("element.find", selector={"label": "Check action", "role": "button", "enabled": True,
                                                           "within": {"label": "Local Git action status"}})
            if len(status["nodes"]) == 1:
                ui.click("Check action", category="button", region="Local Git action status")
            ui.observe_label("Git action needs attention", role="heading", timeout=25)
        need(index.read_bytes() == original_index and read("symbolic-ref", "HEAD") == original_head and
             read("for-each-ref", "refs/heads") == original_refs and tree_inventory(project) == changed,
             "racing-original-review-changed-index-refs-or-files")
        result["raceRefusedWithExactIndexRefsAndWorkingBytes"] = True
        result["passed"] = True
