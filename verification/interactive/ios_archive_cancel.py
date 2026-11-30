"""Cancel a genuine installed-app unsigned iOS review before tool launch."""

from pathlib import Path
import plistlib
import re
from shutil import copytree

from fixtures import tree_inventory
from macos_release_ui import need


def exercise(ui, work, result, *, pick, start_archive=False):
    project = work / "MRK Unsigned iOS Fixture"
    copytree(Path("tests/fixtures/macos_ios_journey"), project)
    original = tree_inventory(project)
    pick(ui, project)
    ui.page("Build & release")
    ui.click("iOS build", category="radiobutton", region="Release tasks")
    ui.click("Refresh saved configuration", category="button")
    ui.click("Read saved version", category="button")
    ui.observe_label("Read saved version", role="button", timeout=18)
    review = "Review saved iOS inputs"
    offered = ui.observe_label(review, role="button")
    result["originalUnsignedArchiveReviewControlObserved"] = True
    if not offered["enabled"]:
        state = ui.command("tree.snapshot", format="full", limit=450)
        facts = [n.get("text") or "" for n in state["nodes"]]
        result["visiblePreflightRestrictions"] = [fact for fact in facts if any(text in fact for text in (
            "protected Xcode", "capability has not been observed", "Refresh saved configuration", "Read the current saved version",
            "separate native iOS archive capability", "not qualified"))][:15]
        need(tree_inventory(project) == original, "read-only-ios-archive-admission-changed-source")
        raise AssertionError("original-ios-review-is-disabled-after-saved-input-reads")
    ui.click(review, category="button")
    try:
        start = ui.observe_label("Create unsigned archive", role="button", timeout=15)
    except AssertionError:
        ui.click("Check archive status", category="button")
        start = ui.observe_label("Create unsigned archive", role="button", timeout=25)
    need(not start["enabled"] and tree_inventory(project) == original,
         "unsigned-ios-archive-started-before-approved-saved-inputs")
    result["actualUnsignedArchiveReviewRequiredSeparateConsent"] = True
    if start_archive:
        ui.check_review_box("I trust this project and authorize one unsigned archive", contains=True)
        ui.click("Create unsigned archive", category="button")
        result["oneAuthorizedUnsignedArchiveSubmitted"] = True
        try:
            ui.observe_label("Archive created and structurally checked", contains=True, timeout=100)
        except AssertionError:
            ui.click("Check archive status", category="button")
            ui.observe_label("Archive created and structurally checked", contains=True, timeout=55)
        archives = list(project.glob(".mobile-release/desktop-ios-archive/*/archive.xcarchive"))
        need(len(archives) == 1 and re.fullmatch(r"[0-9a-f]{32}", archives[0].parent.name),
             "original-unsigned-archive-not-bound-to-one-owned-output")
        archive = archives[0]
        applications = list((archive / "Products/Applications").glob("*.app"))
        need(len(applications) == 1, "retained-archive-app-count")
        info = plistlib.loads((applications[0] / "Info.plist").read_bytes())
        need(info["CFBundleIdentifier"] == "org.mrk.iosfixture" and
             info["CFBundleShortVersionString"] == "1.0.0" and info["CFBundleVersion"] == "1" and
             not (applications[0] / "embedded.mobileprovision").exists() and
             not list(archive.parent.glob("**/*.ipa")), "retained-unsigned-archive-identity-or-material")
        current = tree_inventory(project)
        need(all(current.get(path) == value for path, value in original.items()),
             "unsigned-archive-changed-original-source")
        result["verifiedExactUnsignedBundleAndVersionAndPreservedSource"] = True
        result["passed"] = True
        return
    ui.click("Cancel this iOS archive", category="button")
    try:
        ui.observe_label("Outcome:", contains=True, timeout=8)
    except AssertionError:
        ui.click("Check archive status", category="button")
    ui.observe_label("cancelled", contains=True, timeout=30)
    need(tree_inventory(project) == original and not ui.command("element.find", selector={
        "label": "Create unsigned archive", "role": "button", "enabled": True})["nodes"],
        "cancelled-ios-review-produced-effects-or-left-its-authority-live")
    result["prelaunchArchiveCancelPreservedAllFixtureBytes"] = True
    result["passed"] = True
