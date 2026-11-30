"""Check the original installed app's bounded iOS host diagnostics."""

import plistlib
from pathlib import Path
import subprocess

from fixtures import tree_inventory
from macos_release_ui import need


def exercise(ui, work, result, *, pick, select):
    project = work / "MRK Verification Android"
    original = tree_inventory(project)
    selection = subprocess.run(["/usr/bin/xcode-select", "-p"], check=False, capture_output=True, text=True)
    if selection.returncode == 0:
        version_file = Path(selection.stdout.strip()).parent / "version.plist"
        if version_file.is_file():
            info = plistlib.loads(version_file.read_bytes())
            result["hostSelectedXcode"] = {"version": info.get("CFBundleShortVersionString"),
                                            "build": info.get("ProductBuildVersion")}
    pick(ui, project)
    ui.page("Build tools")
    select(ui, "Release platform", "iOS")
    select(ui, "Activity", "Build / archive")
    ui.click("iOS: exact Xcode setup steps", category="disclosuretriangle")
    ui.observe_label("uses its prepared Xcode copy when present", contains=True)
    ui.observe_label("signed Prepare Xcode.pkg companion", contains=True)
    result["protectedXcodePrerequisitesReadInSignedApp"] = True
    ui.click("Check this computer", category="button")
    try:
        ui.observe_label("Tool observations from this run", role="heading", timeout=13)
    except AssertionError:
        ui.click("Read native status", category="button")
        ui.observe_label("Tool observations from this run", role="heading", timeout=25)
    ui.observe_label("iOS / build", contains=True)
    ui.observe_label("macOS developer selection", role="heading")
    ui.observe_label("Xcode version and build", role="heading")
    ui.observe_label("Native finality: settled", contains=True)
    ui.observe_label("Expected exact core baseline", contains=True)
    if "hostSelectedXcode" in result and result["hostSelectedXcode"]["build"]:
        host_build = result["hostSelectedXcode"]["build"]
        try:
            ui.observe_label(f"· build {host_build}", contains=True, timeout=5)
        except AssertionError:
            result["independentHostXcodeBuildMatchedUI"] = False
        else:
            result["independentHostXcodeBuildMatchedUI"] = True
    need(tree_inventory(project) == original, "read-only-xcode-check-changed-project")
    result["boundedIOSDiagnosticsSettledWithoutProjectWrite"] = True
    result["passed"] = True
