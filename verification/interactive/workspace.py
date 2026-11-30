"""Exercise the original signed window on a clean console using synthetic inputs."""

import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "batch"))
sys.path[:0] = [str(Path.cwd() / "src"), str(Path.cwd() / "desktop/tools")]
from fixtures import artifact_fixture, initialization_fixture, listing_fixture, tree_inventory
import macos_release_ui
from macos_release_ui import APP, PAGE_HEADINGS, UI, need, open_session, until


class SignedWorkspace(UI):
    def observe_label(self, label, *, role=None, contains=False, timeout=35):
        original_root = f"mac:{self.payload_pid()}:0"
        def read():
            nodes = self.command("tree.snapshot", format="full", limit=450)["nodes"]
            if not nodes or nodes[0]["id"] != original_root or nodes[0]["role"] != "window":
                return None
            for node in nodes:
                if role and node.get("role") != role:
                    continue
                names = (node.get("name") or "", node.get("text") or "")
                found = any(label in name for name in names) if contains else label in names
                if found:
                    return node
            return None
        return until(read, timeout, "original-content-not-observed-" + label)

    def console_observation(self, name):
        frame = self.image(name)
        reading = macos_release_ui.call("/usr/bin/swift", str(macos_release_ui.CONSOLE_OCR),
                                        str(frame), timeout=45)
        return frame.name, json.loads(reading.stdout)

    def check_review_box(self, label, *, contains=False):
        _, control = self.reveal(label, category="checkbox", contains=contains, enabled=True, actionable=True)
        bounds = control["bounds"]
        need(bounds["width"] >= 12 and bounds["height"] >= 12, "original-checkbox-bounds-invalid")
        owner = self.command("tree.snapshot", format="compact", limit=4)["nodes"][0]
        need(owner["id"] == f"mac:{self.payload_pid()}:0" and owner["role"] == "window",
             "checkbox-owner-changed-before-input")
        # WebKit may expose the full wrapping label as the checkbox frame.
        # Activate the leading glyph inside the verified AX rectangle.
        self.command("pointer.click", x=bounds["x"] + 8, y=bounds["y"] + min(8, bounds["height"] // 2),
                     settle="fast", settle_timeout_ms=2000, return_diff=True)

    def page(self, title):
        self.click(title, category="button", region="Workspace navigation")
        heading = self.project_name if title == "Overview" and self.project_name else PAGE_HEADINGS[title]
        self.observe_label(heading, role="heading")


def original_sheet(ui, title):
    return ui.node(title, contains=True)


def choose_native_path(ui, title, path):
    pid = ui.payload_pid()
    def current_sheet():
        nodes = ui.command("tree.snapshot", format="full", limit=24)["nodes"]
        if nodes and nodes[0]["id"] == f"mac:{pid}:0" and nodes[0]["role"] == "sheet":
            return nodes
        return []
    def navigation():
        rows = current_sheet()
        controls = [row for row in rows if row["role"] == "textfield" and row["visible"] and row["enabled"]]
        close = [row for row in rows if row["role"] == "button" and row["name"] == "Close"]
        return controls[0] if len(controls) == len(close) == 1 else None
    original_sheet(ui, title)
    ui.keys("command", "shift", "g")
    until(navigation, 10, "original-native-navigation")
    ui.keys("command", "a")
    ui.command("text.insert", text=str(path))
    until(lambda: (navigation() or {}).get("text") == str(path), 10, "native-path-readback")
    ui.keys("return")
    until(lambda: (current_sheet() or [{}])[0].get("name", "").lower() == title.lower(),
          12, "original-native-open-panel-did-not-resume")
    ui.click("Open", category="button")


def pick_project(ui, project):
    label = "Choose project folder"
    if ui.project_name:
        ui.page("Overview")

        def current_project_picker():
            for candidate in ("Open another project folder", "Choose another project"):
                found = ui.command("element.find", selector={"label": candidate, "role": "button", "enabled": True})
                if len(found["nodes"]) == 1 and found["nodes"][0]["visible"]:
                    ui.original_node(candidate, found)
                    return candidate
            return None

        label = until(current_project_picker, 20, "visible-original-project-picker")
    ui.click(label, category="button")
    choose_native_path(ui, "Choose a mobile project folder", project)
    ui.observe_label(project.name, role="heading")
    ui.project_name = project.name


def pick_image(ui, project_file=None):
    button = "Choose image files…"
    selector = ui.selector(button, category="button", enabled=True)
    ui.scroll_to(selector, None)
    ui.node(button, category="button", actionable=True, enabled=True)
    ui.click(button, category="button")
    title = "Choose up to 10 public PNG or JPEG listing images"
    if project_file is not None:
        choose_native_path(ui, title, project_file)
        return
    original_sheet(ui, title)
    ui.click("Cancel", category="button")
    ui.node("Choose image files…", category="button", enabled=True)


def menu(ui, label, choice):
    screen = ui.command("element.find", selector={"label_contains": label, "enabled": True})
    if any(row.get("text") == choice or row.get("value") == choice for row in screen["nodes"]):
        return
    for role in ("popupbutton", "combobox"):
        selection = ui.command("element.find", selector={"label_contains": label, "role": role, "enabled": True})
        if len(selection["nodes"]) == 1:
            break
    else:
        need(False, "native-listing-menu-" + label)
    ui.click(label, category=role, contains=True)
    ui.click(choice, category="menuitem")







def manual_version(ui, work, result):
    project = (work / "MRK Verification Android").resolve(strict=True)
    path = project / macos_release_ui.VERSION_FILE
    original = path.read_bytes()
    original_tree = tree_inventory(project)
    prior = b"VERSION_NAME=1.0.0\nBUILD_NUMBER=1\n"
    expected = b"VERSION_NAME=1.0.1\nBUILD_NUMBER=2\n"
    need(original == prior, "unexpected-disposable-version-fixture")
    pick_project(ui, project)
    ui.page("Overview")
    ui.click("Edit version & build number", category="disclosuretriangle", contains=True)
    ui.click("Open saved version editor", category="button")
    ui.observe_label("Marketing version", role="textfield", contains=True)

    def input_value(label, value):
        ui.click(label, category="textfield", contains=True)
        ui.keys("command", "a")
        ui.command("text.insert", text=value)
        item = ui.observe_label(label, role="textfield", contains=True)
        need(value in (item.get("value"), item.get("text")), "original-manual-version-field-did-not-update")

    input_value("Build number", "x")
    action = "Validate and review values"
    need(not ui.observe_label(action, role="button")["enabled"] and path.read_bytes() == original,
         "invalid-manual-version-admitted")
    result["invalidBuildNumberRefused"] = True
    input_value("Marketing version", "1.0.1")
    input_value("Build number", "2")
    ui.click(action, category="button")
    ui.observe_label("Edit only the two selected value spans", contains=True)
    ui.click("Save version values…", category="button")
    ui.observe_label("Save the new version?", contains=True)
    ui.click("Keep reviewing", category="button")
    need(tree_inventory(project) == original_tree, "manual-version-cancel-changed-original-files")
    result["cancelPreservedProject"] = True
    ui.click("Save version values…", category="button")
    ui.check_review_box("I reviewed the change.", contains=True)
    ui.click("Save version values", category="button")
    result["oneOriginalSaveRequested"] = True
    try:
        ui.observe_label("Submitted version values saved", contains=True, timeout=12)
    except AssertionError:
        ui.click("Check status", category="button", region="Native version edit")
        ui.observe_label("Submitted version values saved", contains=True, timeout=25)
    current = tree_inventory(project)
    changed = macos_release_ui.VERSION_FILE.as_posix()
    need(path.read_bytes() == expected and
         {k: v for k, v in current.items() if k != changed} ==
         {k: v for k, v in original_tree.items() if k != changed}, "manual-version-exact-write-not-observed")
    result["exactManualVersionBytes"] = True
    result["passed"] = True

def cli_lease_admission(ui, work, result):
    project = (work / "MRK Verification Android").resolve(strict=True)
    baseline = tree_inventory(project)
    pick_project(ui, project)
    ui.page("Project settings")
    ui.click("Advanced · CLI / AI access", contains=True)
    ui.click("Check access", category="button")
    ui.click("Allow selected project for 1 hour", category="button")
    ui.observe_label("1 project was allowed at last check", contains=True)
    clock = time.monotonic()
    process = subprocess.run([str(macos_release_ui.CLI), "status", "--json"], capture_output=True, timeout=15)
    reply = json.loads(process.stdout)
    info = reply["response"]["value"]
    remaining = info["remainingAccessMs"]
    need(process.returncode == 0 and reply["response"]["kind"] == "info"
         and type(remaining) is int and 0 < remaining <= 3600000
         and info["readGrantAuthorizesExecution"] is False, "original-read-lease-not-admitted")
    need(tree_inventory(project) == baseline, "original-read-lease-changed-project-bytes")
    (work / "cli-read-lease.json").write_text(json.dumps({
        "pid": ui.payload_pid(), "startMonotonicSeconds": clock,
        "remainingAccessMs": remaining, "project": str(project), "projectInventory": baseline
    })+"\n")
    result["oneHourScopedReadGrantObserved"] = True
    result["originalReadGrantAtStart"] = remaining
    result["passed"] = True

def android_helper(ui, work, result):
    project = (work / "MRK Verification Android").resolve(strict=True)
    baseline = tree_inventory(project)
    pick_project(ui, project)
    ui.page("Build & release")
    ui.click("Android build", category="radiobutton")
    ui.click("Refresh saved configuration", category="button")
    ui.click("Read saved version", category="button")
    ui.click("Saved settings used", category="disclosuretriangle")
    ui.observe_label("Saved configuration:", contains=True)
    ui.observe_label("Saved version source:", contains=True)
    ui.observe_label("1.0.0", role="statictext")
    result["originalSavedInputsObserved"] = True
    # Build review already requires the protected toolchain. Read its saved
    # input facts here, then register the helper before requesting that review.
    ui.page("Build tools")
    menu(ui, "Release platform", "Android")
    menu(ui, "Activity", "Build / archive")
    request = "Request system-service registration"
    ui.click("Read service action status", category="button")
    check = "Check installed service"
    region = "Android system service setup"
    try:
        _, control = ui.reveal(check, category="button", region=region, enabled=True, actionable=True)
    except Exception as error:
        if getattr(error, "status", None) != 404 or ui.ownership_conflict:
            raise
        selector = {"label": check, "role": "button", "enabled": True, "within": {"label": region}}
        for _ in range(18):
            _, control = ui.original_node(check, ui.command("element.find", selector=selector))
            if control["visible"] and control.get("bounds"):
                break
            window = ui.command("tree.snapshot", format="full", limit=4)["nodes"][0]
            need(window["id"] == f"mac:{ui.payload_pid()}:0" and window["role"] == "window"
                 and control.get("raw_bounds") and window.get("bounds"), "original-service-scroll-owner-not-proven")
            box = window["bounds"]
            x, y = box["x"] + box["width"] * 2 // 3, box["y"] + box["height"] // 2
            ui.command("pointer.scroll", x=x, y=y, dy=6 if control["raw_bounds"]["y"] > y else -6)
        else:
            raise AssertionError("original-service-control-remained-offscreen")
        result["physicalScrollRecoveredOriginalHelperControl"] = True
    frame = control.get("bounds")
    need(frame is not None and control["window_id"] == f"mac:{ui.payload_pid()}:0",
         "original-android-service-button-owner-not-proven")
    ui.command("pointer.click", x=frame["x"]+frame["width"]//2, y=frame["y"]+frame["height"]//2,
               settle="fast", settle_timeout_ms=2000, return_diff=True)
    result["readOnlyServiceCheckRequested"] = True
    states = ("Not registered with macOS", "Enabled in macOS", "Approval required in System Settings",
              "The expected service was not found", "No usable service state", "macOS could not provide a usable service state")

    def observed_service():
        nodes = ui.command("tree.snapshot", format="full", limit=450)["nodes"]
        if not nodes or nodes[0]["id"] != f"mac:{ui.payload_pid()}:0" or nodes[0]["role"] != "window":
            return None
        body = "\n".join(node.get("text") or node.get("name") or "" for node in nodes
                         if node["role"] in ("status", "statictext"))
        if "Read-only service observation returned" in body:
            result["readOnlyServiceReceiptObserved"] = True
            return next((state for state in states if state in body), None)
        return None

    try:
        observed = until(observed_service, 12, "original-service-check-not-observed")
    except AssertionError:
        ui.click("Read service action status", category="button")
        observed = until(observed_service, 20, "original-service-state-not-observed-together-with-receipt")
    result["observedMacOSServiceState"] = observed
    need(tree_inventory(project) == baseline, "service-check-changed-project-bytes")
    result["readOnlyServiceCheckPreservedProject"] = True
    if observed == "Approval required in System Settings":
        result["requiresOwnerApprovalInSystemSettings"] = True
        return
    # The installed native SMAppService path explicitly permits one registration
    # after NotFound. Neither this observation nor consent establishes readiness.
    need(observed in (states[0], states[1], states[3]), "original-service-status-does-not-admit-registration")
    if observed != "Enabled in macOS":
        need(not ui.observe_label(request, role="button")["enabled"], "service-registration-enabled-before-consent")
        result["registrationRequiredSeparateConsent"] = True
        ui.check_review_box("I authorize one registration request for the fixed Android helper", contains=True)
        ui.click(request, category="button", region=region)
        result["oneRegistrationRequestSubmitted"] = True
        outcomes = ("Registration request returned", "Service was already registered", "macOS requires your approval",
                    "System request failed", "System outcome is unknown", "Request refused",
                    "macOS reported that registration was denied")

        def registration_return():
            nodes = ui.command("tree.snapshot", format="full", limit=450)["nodes"]
            if not nodes or nodes[0]["id"] != f"mac:{ui.payload_pid()}:0" or nodes[0]["role"] != "window":
                return None
            body = "\n".join(node.get("text") or node.get("name") or "" for node in nodes
                             if node["role"] in ("status", "statictext"))
            return next((value for value in outcomes if value in body), None)

        try:
            original = until(registration_return, 16, "original-registration-return-not-observed")
        except AssertionError:
            ui.click("Read service action status", category="button")
            original = until(registration_return, 22, "original-registration-result-not-observed")
        result["originalRegistrationResult"] = original
        need(tree_inventory(project) == baseline, "service-request-changed-project-bytes")
        result["exactProjectUnchanged"] = True
        if original == "macOS requires your approval":
            result["requiresOwnerApprovalInSystemSettings"] = True
            return
        if original == "System request failed":
            # Restrict logging to the fixed helper. Persist categories only.
            predicate = '(process == "backgroundtaskmanagementd" OR process == "launchd" OR subsystem == "com.apple.ServiceManagement") AND eventMessage CONTAINS "dev.mobile-release-kit.desktop.android-register"'
            try:
                logs = subprocess.run(["/usr/bin/log", "show", "--style", "compact", "--last", "4m", "--predicate", predicate],
                                      capture_output=True, text=True, timeout=20)
                phrases = ("job not found", "job plist not found", "service not found", "invalid plist",
                           "bundle not found", "no such file", "permission denied", "not permitted", "already registered",
                           "not authorized", "rejected", "failed", "registered")
                lines = [line.casefold() for line in logs.stdout.splitlines()
                         if "dev.mobile-release-kit.desktop.android-register" in line and not line.startswith("Filtering")]
                result["scopedAppleServiceDiagnostics"] = {
                    "exitCode": logs.returncode, "matchingLines": len(lines),
                    "categories": [phrase for phrase in phrases if any(phrase in line for line in lines)],
                }
            except subprocess.TimeoutExpired:
                result["scopedAppleServiceDiagnostics"] = {"timedOut": True}
        need(original in outcomes[:2], "original-registration-did-not-return-enabled")
        ui.click(check, category="button", region=region)
        until(lambda: observed_service() == "Enabled in macOS", 24,
              "fresh-read-only-service-check-did-not-return-enabled")
    result["enabledHelperConfirmed"] = True
    ui.click("About this installation", category="disclosuretriangle", contains=True)
    ui.click("Refresh preparation status", category="button")
    ui.check_review_box("I want to stop the installed Android helper and prepare this application to quit.", contains=True)
    ui.click("Prepare and quit", category="button")
    ui.observe_label("Quit and discard unsaved drafts?", contains=True, timeout=45)
    result["registeredHelperPreparedQuit"] = True
    ui.click("Quit", category="button")
    until(lambda: subprocess.run(["/usr/bin/pgrep", "-f", macos_release_ui.PAYLOAD_PATTERN],
              capture_output=True, check=False, timeout=4).returncode == 1, 16, "original-helper-preparation-app-still-running")
    result["originalAppExited"] = True
    need(tree_inventory(project) == baseline, "service-preparation-changed-project-bytes")
    result["exactProjectUnchanged"] = True
    result["passed"] = True

def android_history(ui, work, result):
    project = (work / "MRK Verification Android").resolve(strict=True)
    config = project / "release/mobile-release.json"
    config_data = json.loads(config.read_text())
    config_data.setdefault("source", {}).update(localStoreEnabled=True, candidateBranch="main")
    config.write_text(json.dumps(config_data, indent=2) + "\n")
    baseline = tree_inventory(project)

    path = os.fsencode(project)
    identity = b"MRK-LOCAL-PROJECT-LOCATOR/1\0" + os.getuid().to_bytes(4, "big") + len(path).to_bytes(4, "big") + path
    journal = Path.home() / ".local/share/mobile-release-kit/local-releases" / hashlib.sha256(identity).hexdigest()
    need(not journal.exists() and not journal.is_symlink(), "original-android-history-not-absent")
    pick_project(ui, project)
    ui.page("Build & release")
    ui.click("Store delivery", category="radiobutton", region="Release tasks")
    section = "Local release history"
    menu(ui, "History action", "Enroll this project for the first time")
    ui.click("Review enrollment", category="button", region=section)
    need(not journal.exists(), "android-history-seen-before-consent")
    ui.check_review_box("I authorize this specific local action.", contains=True)
    ui.click("Enroll project", category="button", region=section)
    result["sentEnrolledConsent"] = True
    first = journal / "0001.json"

    def original_genesis():
        if journal.is_symlink() or first.is_symlink() or not first.is_file():
            return False
        if first.stat().st_size > 32768 or journal.stat().st_uid != os.getuid():
            return False
        observed = json.loads(first.read_bytes())
        return (observed.get("sequence"), observed.get("origin"), observed.get("phase")) == (
            1, "local-desktop", "genesis")

    try:
        until(original_genesis, 18, "android-owned-journal-not-observed")
        result["originalGenesisObserved"] = True
    finally:
        ui.snapshot("android-original-history")
    need(tree_inventory(project) == baseline, "android-history-changed-project-bytes")
    result["originalProjectPreserved"] = True
    ui.click("Refresh history status", category="button", region=section)
    result["originalStatusRefreshed"] = True
    try:
        ui.observe_label("Verified local history", timeout=18)
    except AssertionError:
        # A read-only verification is offered only when the original enrollment
        # no longer disables the history picker. Never repeat enrollment.
        menu(ui, "History action", "Verify existing history")
        ui.click("Review history verification", category="button", region=section)
        ui.check_review_box("I authorize this specific local action.", contains=True)
        ui.click("Verify history", category="button", region=section)
        result["verifiedExistingHistoryRequested"] = True
        ui.observe_label("Verified local history", timeout=25)
    ui.observe_label("Checkpoint 1", contains=True, timeout=22)
    result["exactHistoryReadback"] = True
    need(original_genesis() and tree_inventory(project) == baseline, "verify-history-changed-original-fixture")
    ui.image("android-original-history")
    result["passed"] = True



def artifact_bytes(ui, work, result, finish):
    variables = {}
    verify = artifact_fixture(work, variables, result)
    finish.append((result, verify))
    project = Path(variables["TEST_RUNNER_MRK_CURRENT_ARTIFACT_PROJECT"])
    files = project.parent / "artifact-sources"
    pick_project(ui, project)
    ui.page("Build files")
    inspector = "Inspect selected artifact bytes"
    review = "Confirm selected artifact inspection"

    for name, expected in (("fixture-signed.aab", "Passed this check"),
                           ("fixture-truncated.aab", "Failed this check")):
        selected = files / name
        original = selected.read_bytes()
        digest = hashlib.sha256(original).hexdigest()
        ui.click("Choose AAB", category="button", region=inspector)
        choose_native_path(ui, "Choose an Android App Bundle to inspect", selected)
        ui.observe_label(name, contains=True)
        ui.click("Review artifact inspection", category="button", region=inspector)
        action = ui.observe_label("Inspect selected bytes", role="button")
        need(not action["enabled"], "artifact-inspection-does-not-require-consent")
        ui.check_review_box("I understand this inspects only the selected bytes", contains=True)
        ui.click("Inspect selected bytes", category="button", region=review)
        try:
            ui.observe_label("Recorded artifact checks", timeout=18)
        except AssertionError:
            ui.click("Check artifact status", category="button", region=inspector)
            ui.observe_label("Recorded artifact checks", timeout=24)
        ui.observe_label(digest, contains=True)
        caption = ui.observe_label("Package or archive structure")
        snapshot = ui.command("tree.snapshot", format="full", limit=450)
        rows = {node["id"]: node for node in snapshot["nodes"]}
        row = rows.get(caption["parent_id"])
        if row and row["role"] != "row":
            row = rows.get(row.get("parent_id"))
        need(row is not None and row["role"] == "row", "artifact-structure-result-not-scoped")
        need(any(node["id"].startswith(row["id"] + ".") and
                 expected in ((node.get("name") or ""), (node.get("text") or ""))
                 for node in rows.values()), "artifact-original-structure-result-mismatch")
        need(selected.read_bytes() == original, "inspection-changed-original-bytes")
        result[name] = {"structure": expected, "sha256": digest, "immutable": True}
        ui.click("Discard selection and review", category="button", region=inspector)
    result["passed"] = True

def github_readiness(ui, work, result):
    selected = work / "MRK Verification Android"
    pick_project(ui, selected)
    ui.page("GitHub")
    ui.click("Connect", category="radiobutton", region="GitHub tasks")
    target = "Apdelrahman1911/mobile-release-kit-sandbox-0213"
    ui.edit("Your app’s GitHub repository", target, region="GitHub connection and observations")
    result["exactRepositoryEntered"] = True
    ui.click("Advanced: use a personal access token", contains=True)
    status = ui.command("element.find", selector={"label": "Check connection status", "role": "button",
           "enabled": True, "within": {"label": "GitHub connection and observations"}})
    if len(status["nodes"]) == 1:
        ui.click("Check connection status", category="button", region="GitHub connection and observations")
        result["checkedOriginalConnectionStatus"] = True
    expected = {
        "ready": "Connect for read-only observations",
        "unavailable": "Token connection unavailable",
    }
    for key, label in expected.items():
        try:
            ui.observe_label(label, role="button", timeout=5)
        except AssertionError:
            continue
        result[key] = True
    ui.snapshot("github-readiness")
    ui.image("github-readiness")
    result["passed"] = result.get("ready") is True
    need(result["passed"], "native-token-form-not-available")



def github_local_availability(ui, work, result):
    project = work / "MRK Verification Android"
    original = tree_inventory(project)
    pick_project(ui, project)
    ui.page("GitHub")
    ui.click("Connect", category="radiobutton", region="GitHub tasks")
    target = "Apdelrahman1911/mobile-release-kit-sandbox-0213"
    ui.edit("Your app’s GitHub repository", target, region="GitHub connection and observations")
    browser = "Connect to GitHub in your browser"
    cli = "Use a GitHub CLI account"
    start = "Get a GitHub sign-in code"

    need(not ui.observe_label(start, role="button")["enabled"], "device-request-enabled-before-consent")
    ui.click("Check browser sign-in availability", category="button", region=browser)
    for value in ("The publisher has not configured its device-enabled GitHub OAuth App.",
                  "The installed device sign-in runtime is unavailable."):
        try:
            ui.observe_label(value, contains=True, timeout=5)
        except AssertionError:
            continue
        result["browserUnavailableReason"] = value
        break
    need(not ui.observe_label(start, role="button")["enabled"], "availability-check-authorized-device-login")
    result["deviceCodeStillRequiresConsent"] = True
    ui.click("Check GitHub CLI availability", category="button", region=cli)
    accounts = ui.observe_label("Find local GitHub accounts", role="button", timeout=10)
    if accounts["enabled"]:
        ui.click("Find local GitHub accounts", category="button", region=cli)
        ui.observe_label("Names only: no account was authenticated", contains=True, timeout=22)
        result["localAccountReadWithoutAuthentication"] = True
    else:
        result["localAccountReadUnavailable"] = True
    need(tree_inventory(project) == original, "availability-check-mutated-project")
    result["exactProjectUnchanged"] = True
    result["passed"] = True

def initialize(ui, work, source, result, finish):
    settings = {"TEST_RUNNER_MRK_NORMAL_UI_APPLICATION_SOURCE": source}
    verify = initialization_fixture(work, settings, result)
    finish.append((result, verify))
    project = Path(settings["TEST_RUNNER_MRK_CURRENT_INITIALIZATION_PROJECT"])
    pick_project(ui, project)
    ui.click("Advanced: prepare release files together", category="disclosuretriangle", contains=True)
    config = project / "release/mobile-release.json"
    config.replace(project.parent / "original-initialization-config.json")
    before = tree_inventory(project)
    ui.edit("Toolkit repository (owner/repo)", "Apdelrahman1911/mobile-release-kit")
    review = "Review initialization"
    for invalid in ("abc123", "g" * 40):
        ui.edit("Full toolkit commit", invalid)
        ui.observe_label("Enter a valid toolkit repository and its full 40-character lowercase hexadecimal commit SHA.", contains=True)
        need(not ui.observe_label(review, role="button")["enabled"] and tree_inventory(project) == before,
             "invalid-toolkit-pin-granted-review-or-changed-project")
    result["shortAndNonhexadecimalPinsRefusedWithoutMutation"] = True
    ui.edit("Full toolkit commit", source)
    ui.click(review, category="button")
    ui.observe_label("Complete local file plan", role="heading")
    need(not ui.observe_label("Initialize project", role="button")["enabled"], "initialization-allowed-before-consent")
    ui.click("Cancel review", category="button", region="Project initialization")
    try:
        ui.reveal(review, category="button", enabled=True, actionable=True)
    except Exception:
        if ui.ownership_conflict:
            raise
        ui.click("Check status", category="button", region="Project initialization")
        ui.reveal(review, category="button", enabled=True, actionable=True)
    need(tree_inventory(project) == before, "initialization-cancellation-mutated-project")
    result["reviewCancellationPreservedProject"] = True
    ui.click(review, category="button")
    ui.observe_label("Complete local file plan", role="heading")
    ui.image("initialization-original-review")
    need(tree_inventory(project) == before, "project-changed-before-initialization-consent")
    result["untouchedBeforeConsent"] = True
    consent = "I reviewed the complete plan above and confirm these local file creations and ignore additions."
    ui.check_review_box(consent)
    ui.reveal("Initialize project", category="button", actionable=True, enabled=True)
    result["consentEnabledOriginalAction"] = True
    ui.click("Initialize project", category="button")
    until(lambda: config.is_file() and (project / ".github/workflows/mobile-preflight.yml").is_file(),
          50, "initialized-files-did-not-appear")
    result["configurationAndPreflightCallerPresent"] = True
    from mobile_release.initialization_targets import prepare_input
    baseline = json.loads((project.parent / "original-initialization-config.json").read_bytes())
    plan = prepare_input(baseline, "Apdelrahman1911/mobile-release-kit", source)
    # Preserve digest observations for the fixed public targets only.
    after = tree_inventory(project)
    result["plannedFileReadback"] = {
        path: {"actual": after[path][2] if path in after else None,
               "matches": (path in after and (path == ".gitignore" or
                           after[path][2] == hashlib.sha256(plan.desired(index)).hexdigest()))}
        for index, path in enumerate(plan.paths)
    }
    saved = json.loads(config.read_bytes())
    expected = json.loads(plan.desired(0))
    def different_paths(left, right, path):
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(left.keys() | right.keys()):
                if key not in left or key not in right:
                    yield path + [key]
                else:
                    yield from different_paths(left[key], right[key], path + [key])
        elif left != right:
            yield path
    result["configurationDifferencePaths"] = list(different_paths(saved, expected, []))
    result["sameParsedConfiguration"] = saved == expected
    result["pinnedToolkitSchema"] = saved.get("$schema") == expected.get("$schema")
    ui.observe_label("Initialization confirmed.", contains=True)
    result["confirmedByInstalledApp"] = True
    detailed = result["plannedFileReadback"]
    need(result["sameParsedConfiguration"] and result["pinnedToolkitSchema"] and
         all(entry["matches"] for path, entry in detailed.items() if path != "release/mobile-release.json"),
         "desktop-initialization-content-differs-from-plan")
    ui.image("initialization-original-result")

    baseline = tree_inventory(project)
    ui.click("Review initialization", category="button")
    ui.observe_label("Complete local file plan", role="heading")
    ui.check_review_box(consent)
    ui.click("Initialize project", category="button")
    ui.observe_label("All target files already matched and were preserved.", contains=True)
    need(tree_inventory(project) == baseline, "repeat-initialization-changed-reviewed-files")
    result["idempotentNoChanges"] = True
    ui.image("initialization-idempotent")

    external = project / ".github/workflows/mobile-preflight.yml"
    external.write_bytes(external.read_bytes() + b"\n# Preserved disposable customization.\n")
    customized = tree_inventory(project)
    ui.click("Review initialization", category="button")
    ui.observe_label("Existing targets differ — nothing overwritten", role="heading")
    need(tree_inventory(project) == customized, "customized-workflow-was-modified")
    result["customizedCallerRefusedWithoutMutation"] = True
    result["passed"] = True
    ui.image("initialization-customized-refusal")


def initialization_concurrent_change(ui, work, source, result):
    from shutil import copytree

    project = work / "MRK Concurrent Initialization"
    copytree(work / "MRK Verification Android", project)
    config = project / "release/mobile-release.json"
    pick_project(ui, project)
    ui.click("Advanced: prepare release files together", category="disclosuretriangle", contains=True)
    config.replace(work / "retained-original-release-config.json")
    baseline = tree_inventory(project)
    ui.edit("Toolkit repository (owner/repo)", "Apdelrahman1911/mobile-release-kit")
    ui.edit("Full toolkit commit", source)
    ui.click("Review initialization", category="button")
    ui.observe_label("Complete local file plan", role="heading")
    need(tree_inventory(project) == baseline, "initialization-review-modified-original-fixture")
    omission = project / ".gitignore"
    with omission.open("ab") as stream:
        stream.write(b"\n# Work added by the fixture owner while the review was open.\n")
    concurrent = tree_inventory(project)
    need(concurrent != baseline, "fixture-external-edit-did-not-occur")
    result["originalReviewedFilesObservedBeforeExternalChange"] = True
    consent = "I reviewed the complete plan above and confirm these local file creations and ignore additions."
    ui.check_review_box(consent)
    ui.click("Initialize project", category="button")
    try:
        ui.observe_label("This attempt did not confirm initialization", contains=True, timeout=15)
    except AssertionError:
        ui.click("Check status", category="button", region="Project initialization")
        ui.observe_label("This attempt did not confirm initialization", contains=True, timeout=30)
    ui.observe_label("stale_revision", contains=True)
    need(tree_inventory(project) == concurrent and not config.exists(),
         "stale-initialization-overwrote-a-concurrent-owner-change")
    result["originalAttemptRefusedAndConcurrentChangesPreserved"] = True
    result["passed"] = True


def configure_listing(ui, project):
    pick_project(ui, project)
    ui.page("Store listing")
    menu(ui, "Listing platform", "Android / Google Play")
    menu(ui, "Listing language / locale", "fr-FR")
    menu(ui, "Image slot / Apple device size", "Phone screenshots")


def listing_invalid(ui, work, result, finish):
    settings = {}
    verify = listing_fixture(work, settings, result)
    finish.append((result, verify))
    project = Path(settings["TEST_RUNNER_MRK_CURRENT_LISTING_PROJECT"])
    invalid = project.parent / "listing-source/invalid.png"
    configure_listing(ui, project)
    before = tree_inventory(project)
    pick_image(ui, invalid)
    try:
        ui.observe_label("image.format", contains=True, timeout=15)
    except AssertionError:
        # Observe the same selection once through the ordinary original-status
        # control. Never resubmit the picker or an Apply to force an outcome.
        ui.click("Observe original status", category="button")
        ui.reveal("image.format", contains=True)
    need(tree_inventory(project) == before, "invalid-image-changed-project")
    result["invalidImageRefusedWithoutMutation"] = True
    ui.image("listing-invalid-image-refusal")
    ui.click("Cancel / close original review", category="button")
    ui.reveal("Choose image files…", category="button", enabled=True, actionable=True)
    need(tree_inventory(project) == before, "closing-invalid-image-review-changed-project")
    result["invalidReviewClosedAndPickerReusable"] = True
    result["passed"] = True


def listing(ui, work, result, finish):
    settings = {}
    verify = listing_fixture(work, settings, result)
    finish.append((result, verify))
    project = Path(settings["TEST_RUNNER_MRK_CURRENT_LISTING_PROJECT"])
    destination = project / settings["TEST_RUNNER_MRK_CURRENT_LISTING_TARGET"]
    original = project.parent / "listing-source/لقطة.png"
    configure_listing(ui, project)
    pick_image(ui)
    need(not destination.exists(), "cancel-wrote-listing-image")
    result["pickerCancelledWithoutCopy"] = True
    pick_image(ui, original)
    ui.click("Review exact copy choices", category="button")
    relative = destination.relative_to(project).as_posix()
    # The same destination is deliberately repeated in the review inventory.
    # It is readback only. No row is selected or used as an action target.
    ui.observe_label(relative, contains=True)
    ui.image("listing-original-review")
    need(not destination.exists(), "image-copied-before-consent")
    result["untouchedBeforeConsent"] = True
    ui.check_review_box("I reviewed every destination, replacement and final order.", contains=True)
    ui.reveal("Confirm local image copy", category="button", actionable=True, enabled=True)
    result["consentEnabledOriginalAction"] = True
    ui.click("Confirm local image copy", category="button")
    until(destination.is_file, 35, "reviewed-image-did-not-appear")
    ui.observe_label("Reviewed public images copied locally", role="heading")
    data = destination.read_bytes()
    need(data[:8] == b"\x89PNG\r\n\x1a\n" and data[16:24] == b"\x00\x00\x048\x00\x00\x07\x80",
         "listing-output-format-or-dimensions")
    result["png1080x1920"] = True
    result["copiedSourceSha256"] = hashlib.sha256(data).hexdigest()
    need(data == original.read_bytes(), "reviewed-copy-bytes-differ-from-source")
    ui.image("listing-original-result")

    expected = tree_inventory(project)
    pick_image(ui, original)
    ui.observe_label("Identical bytes are always preserved; no replacement is needed.", contains=True)
    ui.click("Cancel / close original review", category="button")
    need(tree_inventory(project) == expected, "identical-image-selection-modified-project")
    result["identicalImagePreserved"] = True

    invalid = original.with_name("invalid.png")
    pick_image(ui, invalid)
    ui.observe_label("image.format", contains=True)
    ui.observe_label("Needs correction", contains=True)
    need(tree_inventory(project) == expected, "invalid-image-changed-project")
    result["invalidImageRefusedWithoutMutation"] = True
    ui.image("listing-invalid-image-refusal")
    result["passed"] = True


def cli_version(ui, work, result):
    project = work / "MRK Verification Android"
    version_path = project / "public/version.properties"
    original = version_path.read_bytes()
    pick_project(ui, project)
    ui.page("Project settings")
    ui.click("Advanced · CLI / AI access", category="disclosuretriangle", contains=True)
    ui.click("Check access", category="button")
    ui.click("Allow selected project for 1 hour", category="button")
    result["oneSignedDesktopReadGrantRequested"] = True
    cli = macos_release_ui.CLI

    def invoke(command, *args):
        try:
            process = subprocess.run([str(cli), command, *args, "--json"], capture_output=True, timeout=15)
        except subprocess.TimeoutExpired:
            result.setdefault("trace", []).append({"command": command, "timedOut": True})
            raise AssertionError("installed CLI request timed out") from None
        need(0 < len(process.stdout) <= 16384, "installed-CLI-output-bound")
        reply = json.loads(process.stdout)
        envelope = reply.get("response") or {}
        data = envelope.get("value")
        phase = data.get("phase") if isinstance(data, dict) else None
        error = (reply.get("error") or data) if envelope.get("kind") == "error" else reply.get("error")
        result.setdefault("trace", []).append({"command": command, "exit": process.returncode,
                                              "kind": envelope.get("kind"), "phase": phase, "error": error})
        return process.returncode, reply, data

    def original_read_grant():
        code, status, detail = invoke("status")
        if (code == 0 and isinstance(detail, dict) and detail.get("readGrantAuthorizesExecution") is False
                and 0 < (detail.get("remainingAccessMs") or 0) <= 3600000):
            return status
        return None

    service_dir = Path.home() / "Library/Application Support/dev.mobile-release-kit.desktop/service-v1"

    def endpoint_identity():
        found = {}
        for name in ("s", "agent.connection"):
            path = service_dir / name
            try:
                entry = path.lstat()
            except FileNotFoundError:
                continue
            found[name] = (entry.st_dev, entry.st_ino, entry.st_uid, entry.st_mode)
        return found

    status = until(original_read_grant, 20, "original-signed-CLI-read-grant-not-confirmed")
    old_endpoint = endpoint_identity()
    old_pid = ui.payload_pid()
    result["originalReadEndpointFilesObserved"] = sorted(old_endpoint)
    result["originalReadGrantConfirmedByInstalledCLI"] = True
    # Opening preparation from Settings intentionally cancels before ownership.
    # The qualified Dashboard does not require its optional editing disclosure.
    ui.page("Overview")
    result["registeredDashboardBoundBeforePrepare"] = True
    instance = status["serviceInstance"]
    code, _, projects = invoke("projects")
    need(code == 0 and len(projects) == 1 and projects[0]["registeredInCurrentHost"], "registered-project-scope")
    project_id = projects[0]["projectId"]
    code, _, pending = invoke("version-edit-prepare", project_id, instance, "--manual", "2.3.4", "8")
    need(code == 0 and pending["phase"] == "queued", "original-version-Prepare-refused")
    request = pending["origin"]["requestId"]
    scope = {"projectId": project_id, "serviceInstance": instance, "requestId": request}
    reviewed = None
    end = time.monotonic() + 52
    while time.monotonic() < end:
        code, reply, current = invoke("version-edit-status", project_id, instance, request)
        if code != 0 and not isinstance(current, dict):
            result["originalReceiptPreserved"] = reply.get("request") == scope and reply.get("doNotReplay") is True
            info_code, info, info_data = invoke("status")
            project_code, _, granted = invoke("projects")
            observe_code, _, observed = invoke("observe", project_id)
            receipt_code, _, retained = invoke("requests", project_id)
            result["afterOriginalVersionDenial"] = {
                "sameLiveServiceInstance": info_code == 0 and info.get("serviceInstance") == instance,
                "liveScopedReadStillAllowed": info_code == 0 and isinstance(info_data, dict)
                                              and info_data.get("readGrantAuthorizesExecution") is False
                                              and 0 < (info_data.get("remainingAccessMs") or 0) <= 3600000,
                "sameProjectStillGranted": project_code == 0 and isinstance(granted, list)
                                           and any(row.get("projectId") == project_id for row in granted),
                "sameProjectObservationStillAllowed": observe_code == 0 and isinstance(observed, dict)
                                                       and observed.get("projectId") == project_id,
                "retainedRequestDiscoveryAllowed": receipt_code == 0 and isinstance(retained, dict),
                "versionFileUnchanged": version_path.read_bytes() == original,
            }
            new_endpoint = endpoint_identity()
            result["serviceEndpointAfterDenial"] = {
                "sameDesktopPID": ui.payload_pid() == old_pid,
                "present": sorted(new_endpoint),
                "sameSocketInode": "s" in old_endpoint and new_endpoint.get("s") == old_endpoint["s"],
                "sameDescriptorInode": "agent.connection" in old_endpoint
                                       and new_endpoint.get("agent.connection") == old_endpoint["agent.connection"],
            }
            try:
                ui.page("Project settings")
                if not ui.command("element.find", selector={"label": "Check access", "role": "button"})["nodes"]:
                    ui.click("Advanced · CLI / AI access", category="disclosuretriangle", contains=True)
                ui.click("Check access", category="button")
                phrases = ("Access is not confirmed", "Off at last check", "allowed at last check", "Check access")
                def settings_access():
                    nodes = ui.command("tree.snapshot", format="full", limit=450)["nodes"]
                    text = "\n".join(node.get("name") or node.get("text") or "" for node in nodes)
                    return [label for label in phrases[:3] if label in text] or None
                result["desktopReadStatusAfterDenial"] = until(settings_access, 10, "original-read-panel-status-not-observed")
            except Exception as error:
                result["desktopReadStatusAfterDenialUnavailable"] = type(error).__name__
            need(False, "original-version-preparation-status-refused")
        need(isinstance(current, dict) and current["origin"] == scope, "original-version-observation-mismatch")
        phase = current["phase"]
        if phase == "reviewing" and current.get("review") and code == 0:
            reviewed = current["review"]
            break
        if phase in {"unknown", "final", "stopping"}:
            result["terminalPreparationReceipt"] = {
                "phase": phase, "settlement": current.get("settlement"),
                "originalOwnerPublished": current.get("original") is not None,
                "checkoutPublished": current.get("checkout") is not None,
                "reviewPublished": current.get("review") is not None,
                "cancelRequested": current.get("cancelRequested"),
                "doNotReplay": current.get("doNotReplay"),
                "effect": current.get("result"),
            }
            code, info, facts = invoke("status")
            result["originalTerminalDiagnostic"] = {
                "sameLiveServiceInstance": code == 0 and info.get("serviceInstance") == instance,
                "readGrantStillScoped": code == 0 and isinstance(facts, dict)
                                       and facts.get("readGrantAuthorizesExecution") is False,
                "versionFileUnchanged": version_path.read_bytes() == original,
            }
            current_endpoint = endpoint_identity()
            result["originalEndpointAtTerminal"] = {
                "sameDesktopPID": ui.payload_pid() == old_pid,
                "sameSocketInode": "s" in old_endpoint and old_endpoint["s"] == current_endpoint.get("s"),
                "sameDescriptorInode": "agent.connection" in old_endpoint and
                                       old_endpoint["agent.connection"] == current_endpoint.get("agent.connection"),
            }
            need(False, "version-Prepare-ended-" + phase)
        time.sleep(0.65)
    need(reviewed is not None, "version-Prepare-remained-pending")
    need(reviewed["name"] == "2.3.4" and reviewed["build"] == "8" and
         reviewed["beforeSha256"] == hashlib.sha256(original).hexdigest() and version_path.read_bytes() == original,
         "reviewed-version-changed-before-approval")
    result["reviewBeforeSave"] = True
    ui.page("Overview")
    ui.click("Edit version & build number", category="disclosuretriangle", contains=True)
    ui.click("Advanced: allow installed CLI to save this review", category="disclosuretriangle", contains=True)
    button = "Allow this version Save once"
    selector = {"label": button, "role": "button"}
    _, action = ui.original_node(button, ui.command("element.find", selector=selector))
    need(not action["enabled"], "READ-unexpectedly-allowed-save")
    ui.check_review_box("and allow this one Save", contains=True)
    ui.click(button, category="button")
    command_pattern = re.compile(r"mrk version-edit-submit (?:[a-f0-9]{32} ){5}--reviewed --json")
    def get_command():
        rows = ui.command("element.find", selector={"label_contains": "mrk version-edit-submit "})["nodes"]
        commands = {match.group() for row in rows for field in ("name", "text")
                    for match in command_pattern.finditer(row.get(field) or "")}
        return next(iter(commands)) if len(commands) == 1 else None
    words = until(get_command, 22, "separate-Save-command-not-projected").split()
    need(words[2:4] == [project_id, instance], "Save-command-detached-from-original")
    need(words[5:7] == [reviewed["original"]["sessionId"], reviewed["original"]["planToken"]],
         "Save-command-detached-from-reviewed-plan")
    need(version_path.read_bytes() == original, "Save-mutated-before-authorized-command")
    code, _, _ = invoke(words[1], *words[2:-1])
    need(code == 0, "authorized-Save-command-refused")
    until(lambda: hashlib.sha256(version_path.read_bytes()).hexdigest() == reviewed["afterSha256"],
          30, "Save-did-not-persist-exact-reviewed-bytes")
    result["persistedExactAuthorizedBytes"] = True
    ui.page("Project settings")
    ui.click("Turn off access", category="button")
    ui.node("Off at last check", contains=True)
    code, _, _ = invoke("status")
    need(code == 4, "CLI-READ-did-not-revoke")
    result["passed"] = True


def main(work, action, mode):
    evidence = work / "evidence"
    identity = json.loads((evidence / "INSTALLED.json").read_bytes())
    source = identity["sourceCommit"]
    revision = subprocess.check_output(["/usr/bin/git", "-C", str(action), "rev-parse", "HEAD"], text=True).strip()
    need(revision == "8d1fdc28f271bcc12778255d803723ab76a0c033", "unexpected-ui-test-actions-release")
    macos_release_ui.UI_TEST_ACTION_REVISION = revision
    receipt = {"identity": identity, "driverRevision": revision, "cases": {}}
    finish = []
    connection = None
    client = None
    ui = None

    def save():
        (evidence / "WORKSPACE-ACCEPTANCE.json").write_text(json.dumps(receipt, indent=2) + "\n")

    def record(name, test):
        result = {"case": name, "passed": False}
        receipt["cases"][name] = result
        try:
            test(result)
        except Exception as error:
            result["passed"] = False
            result["failure"] = f"{type(error).__name__}: {str(error)[:250]}"
            if ui and not ui.ownership_conflict:
                for observe in (ui.image, ui.snapshot):
                    try:
                        observe(name + "-failure")
                    except Exception:
                        pass
        finally:
            save()

    def ordinary_quit():
        old = ui.payload_pid()
        ui.keys("command", "q")
        ui.node("Quit and discard unsaved drafts?", category="statictext", contains=True)
        ui.click("Quit", category="button")
        until(lambda: macos_release_ui.call("/usr/bin/pgrep", "-f", macos_release_ui.PAYLOAD_PATTERN,
              check=False).returncode == 1, 22, "normal-original-payload-did-not-quit")
        return old

    def ordinary_restart(result):
        nonlocal connection, client
        old = ordinary_quit()
        result["originalAppQuitNormally"] = True
        macos_release_ui.call("/usr/bin/open", "-a", str(APP))
        new = until(lambda: ui.reopened_payload_pid(old), 18, "signed-reopened-payload-not-observed")
        previous = {str(path) for path in Path(os.environ["RUNNER_TEMP"]).glob("ui-session-*/connection.json")}
        token = secrets.token_hex(32)
        (work / "reopen-token").write_text(token + "\n")
        request = work / "reopen-request.next"
        request.write_text(hashlib.sha256(token.encode()).hexdigest() + "\n")
        request.replace(work / "reopen-token-digest")
        client.close()
        (connection.parent / "stop").touch()
        connection, client = open_session(work, action, previous=previous, token_name="reopen-token")
        ui.client = client
        need(ui.payload_pid() == new, "reopened-original-signed-payload-identity")
        ui.project_name = None
        ui.click("Overview", category="button", region="Workspace navigation")
        (work / "reopen-token").unlink(missing_ok=True)
        result["freshSignedAppPIDBound"] = True

    try:
        connection, client = open_session(work, action)
        capabilities = json.loads(client.fetch("/v2/capabilities"))
        ui = SignedWorkspace(client, evidence, capabilities["screen"])
        ui.local_network_decision(capabilities)
        receipt["originalWindow"] = ui.attach_original_window()
        save()
        if mode == "git":
            from git_mutations import branch_mutations
            record("git-writes", lambda result: branch_mutations(ui, work, result, pick_project, menu))
        elif mode in {"apfs-listing", "apfs-listing-reopen", "apfs-listing-patched"}:
            from apfs_listing_recovery import exercise
            result_restart = ordinary_restart if mode != "apfs-listing" else None
            record(mode, lambda result: exercise(ui, work, result, configure=configure_listing, pick=pick_image,
                                                 restart=result_restart, close=ordinary_quit,
                                                 fixed_staging=mode == "apfs-listing-patched"))
        elif mode == "apfs-recovery":
            from apfs_recovery import exercise
            record(mode, lambda result: exercise(ui, work, result, need=need, pick=pick_project,
                                                 inventory=tree_inventory))
        elif mode == "cli-version-diagnosis":
            record(mode, lambda result: cli_version(ui, work, result))
        elif mode in {"renderer-restart", "renderer-force-restart"}:
            from workspace_recovery import renderer_interruption
            project = (work / "MRK Verification Android").resolve(strict=True)
            inventory_before_interruption = tree_inventory(project)
            def restart_after_loss(result):
                nonlocal connection, client
                previous_pid = ui.payload_pid()
                ui.keys("command", "q")
                try:
                    ui.node("Quit and discard unsaved drafts?", category="statictext", contains=True)
                    ui.click("Quit", category="button")
                except Exception:
                    if ui.ownership_conflict:
                        raise
                def original_app_exited():
                    return macos_release_ui.call("/usr/bin/pgrep", "-f", macos_release_ui.PAYLOAD_PATTERN,
                                                 check=False).returncode == 1
                try:
                    until(original_app_exited, 20, "original-crash-window-did-not-honor-normal-quit")
                    result["ordinaryQuitAfterRendererLoss"] = True
                except AssertionError:
                    need(mode == "renderer-force-restart" and ui.payload_pid() == previous_pid,
                         "unconfirmed-normal-quit-needs-controlled-recovery")
                    check = macos_release_ui.call("/bin/ps", "-p", str(previous_pid), "-o", "uid=,comm=", check=False)
                    process = check.stdout.decode().strip().split(maxsplit=1)
                    expected_path = ("MobileReleaseKitPayload.app/Contents/MacOS/mobile-release-kit-desktop")
                    need(check.returncode == 0 and len(process) == 2 and process[0] == str(os.getuid()) and
                         process[1].startswith("/Library/Application Support/MobileReleaseKit/") and
                         process[1].endswith(expected_path), "uncertain-original-app-process-identity")
                    need(inventory_before_interruption == tree_inventory(project), "unapproved-project-changed-before-recovery")
                    # The disposable runner owns both the exact original app
                    # and fixture. Simulate Force Quit only after the native
                    # Quit did not return and the unapproved files are intact.
                    os.kill(previous_pid, signal.SIGKILL)
                    until(original_app_exited, 18, "owned-force-quit-did-not-terminate")
                    result["originalAppRecoveredByForceQuit"] = True
                macos_release_ui.call("/usr/bin/open", "-a", str(APP))
                new_pid = until(lambda: ui.reopened_payload_pid(previous_pid), 18, "replacement-original-payload-unavailable")
                previous = {str(path) for path in Path(os.environ["RUNNER_TEMP"]).glob("ui-session-*/connection.json")}
                token = secrets.token_hex(32)
                (work / "reopen-token").write_text(token + "\n")
                request = work / "reopen-request.next"
                request.write_text(hashlib.sha256(token.encode()).hexdigest() + "\n")
                request.replace(work / "reopen-token-digest")
                client.close()
                (connection.parent / "stop").touch()
                connection, client = open_session(work, action, previous=previous, token_name="reopen-token")
                ui.client = client
                need(ui.payload_pid() == new_pid, "original-crash-restart-pid-differed")
                result["freshProcessBoundToExactSignedApp"] = True
                ui.project_name = None
                ui.click("Overview", category="button", region="Workspace navigation")
                has_project = ui.command("element.find", selector={"label": project.name, "role": "heading"})["nodes"]
                if not has_project:
                    pick_project(ui, project)
                ui.project_name = project.name
                (work / "reopen-token").unlink(missing_ok=True)

            def verify_renderer(result):
                pick_project(ui, project)
                renderer_interruption(ui, project, result, need=need, until=until,
                                      inventory=tree_inventory, restart=restart_after_loss)
            record(mode, verify_renderer)
        elif mode == "workspace-recovery":
            from workspace_recovery import active_workspace, renderer_interruption
            project = (work / "MRK Verification Android").resolve(strict=True)
            record("active-workspace", lambda result: active_workspace(
                ui, project, result, need=need, pick=pick_project, inventory=tree_inventory))
            if ui.project_name == project.name:
                record("renderer-interruption", lambda result: renderer_interruption(
                    ui, project, result, need=need, until=until, inventory=tree_inventory))
        elif mode == "store-cli-gates":
            from store_cli_gates import original_store_permission, original_version_reservation
            project = (work / "MRK Verification Android").resolve(strict=True)
            pick_project(ui, project)
            record("store-cli-no-approval", lambda result: original_store_permission(ui, project, result))
            record("version-reservation-no-authority", lambda result: original_version_reservation(ui, project, result))
        elif mode == "installation-integrity":
            from installation_window import fullscreen_shortcut, integrity
            record("fullscreen-shortcut", lambda result: fullscreen_shortcut(ui, work, result))
            record("installation-integrity", lambda result: integrity(ui, work, result))
        elif mode == "installation-window":
            from installation_window import window, maintenance
            record("native-window", lambda result: window(ui, work, result))
            record("maintenance", lambda result: maintenance(ui, work, result))
        elif mode in {"workflow-files", "workflow-preview-integrity"}:
            from workflow_files import exercise
            record(mode, lambda result: exercise(ui, work, result, pick=pick_project,
                                                 strict_preview=mode == "workflow-preview-integrity"))
        elif mode == "workspace-editor-batch":
            from metadata_root import exercise as metadata_root
            from metadata_locales import exercise as metadata_locales
            from project_draft_scope import exercise as project_draft_scope
            record("metadata-root", lambda result: metadata_root(ui, work, result, pick=pick_project))
            record("metadata-locales", lambda result: metadata_locales(
                ui, work, result, need=need, pick=pick_project, select=menu, inventory=tree_inventory))
            record("project-draft-scope", lambda result: project_draft_scope(
                ui, work, result, pick=pick_project, select=menu, restart=ordinary_restart))
        elif mode == "provider-boundary-batch":
            from store_cli_gates import original_store_permission, original_version_reservation
            record("github-readiness", lambda result: github_readiness(ui, work, result))
            record("github-local-availability", lambda result: github_local_availability(ui, work, result))
            project = (work / "MRK Verification Android").resolve(strict=True)
            pick_project(ui, project)
            record("store-cli-no-approval", lambda result: original_store_permission(ui, project, result))
            record("version-reservation-no-authority", lambda result: original_version_reservation(ui, project, result))
        elif mode == "tool-readiness-batch":
            from xcode_prerequisites import exercise as check_xcode
            record("android-history", lambda result: android_history(ui, work, result))
            record("xcode-prerequisites", lambda result: check_xcode(ui, work, result, pick=pick_project, select=menu))
        elif mode == "metadata-root":
            from metadata_root import exercise
            record(mode, lambda result: exercise(ui, work, result, pick=pick_project))
        elif mode in {"ios-archive-cancel", "ios-archive-local", "ios-archive-pinned"}:
            from ios_archive_cancel import exercise
            record(mode, lambda result: exercise(ui, work, result, pick=pick_project,
                                                 start_archive=mode != "ios-archive-cancel"))
        elif mode == "xcode-prerequisites":
            from xcode_prerequisites import exercise
            record(mode, lambda result: exercise(ui, work, result, pick=pick_project, select=menu))
        elif mode == "project-draft-scope":
            from project_draft_scope import exercise
            record(mode, lambda result: exercise(ui, work, result, pick=pick_project,
                                                 select=menu, restart=ordinary_restart))
        elif mode == "file-boundary-batch":
            record("initialization-concurrent-change", lambda result: initialization_concurrent_change(ui, work, source, result))
            record("listing-invalid", lambda result: listing_invalid(ui, work, result, finish))
        elif mode == "initialization-batch":
            record("initialization", lambda result: initialize(ui, work, source, result, finish))
            record("initialization-concurrent-change", lambda result: initialization_concurrent_change(ui, work, source, result))
        elif mode == "listing-edge-batch":
            from listing_jpeg import exercise
            record("listing-jpeg", lambda result: exercise(ui, work, result, configure=configure_listing, pick=pick_image))
            record("listing-invalid", lambda result: listing_invalid(ui, work, result, finish))
        elif mode == "initialization-concurrent-change":
            record(mode, lambda result: initialization_concurrent_change(ui, work, source, result))
        elif mode == "metadata-locales":
            from metadata_locales import exercise
            record(mode, lambda result: exercise(ui, work, result, need=need, pick=pick_project,
                                                 select=menu, inventory=tree_inventory))
        elif mode in {"manual-version", "manual-version-reopen"}:
            def verify_version(result):
                nonlocal connection, client
                manual_version(ui, work, result)
                if mode == "manual-version":
                    return
                project = (work / "MRK Verification Android").resolve(strict=True)
                saved = tree_inventory(project)
                previous_pid = ui.payload_pid()
                ui.keys("command", "q")
                ui.node("Quit and discard unsaved drafts?", category="statictext", contains=True)
                ui.click("Quit", category="button")
                until(lambda: macos_release_ui.call("/usr/bin/pgrep", "-f", macos_release_ui.PAYLOAD_PATTERN,
                      check=False).returncode == 1, 18, "original-version-payload-did-not-quit")
                result["originalAppQuit"] = True
                macos_release_ui.call("/usr/bin/open", "-a", str(APP))
                new_pid = until(lambda: ui.reopened_payload_pid(previous_pid), 18, "new-version-payload-unavailable")
                previous = {str(path) for path in Path(os.environ["RUNNER_TEMP"]).glob("ui-session-*/connection.json")}
                token = secrets.token_hex(32)
                (work / "reopen-token").write_text(token + "\n")
                request = work / "reopen-request.next"
                request.write_text(hashlib.sha256(token.encode()).hexdigest() + "\n")
                request.replace(work / "reopen-token-digest")
                client.close()
                (connection.parent / "stop").touch()
                connection, client = open_session(work, action, previous=previous, token_name="reopen-token")
                ui.client = client
                need(ui.payload_pid() == new_pid, "original-version-restart-pid")
                ui.project_name = None
                ui.click("Overview", category="button", region="Workspace navigation")
                empty = PAGE_HEADINGS["Overview"]
                def active_heading():
                    nodes = ui.command("tree.snapshot", format="full", limit=450)["nodes"]
                    labels = {label for node in nodes if node["role"] == "heading"
                              for label in (node.get("name"), node.get("text"))}
                    choices = labels & {empty, project.name}
                    return next(iter(choices)) if len(choices) == 1 else None
                if until(active_heading, 25, "original-reopened-overview-not-observed") == empty:
                    pick_project(ui, project)
                editor = "Open saved version editor"
                if not ui.command("element.find", selector={"label": editor, "role": "button"})["nodes"]:
                    ui.click("Edit version & build number", category="disclosuretriangle", contains=True)
                ui.click(editor, category="button")
                ui.observe_label("Values: 1.0.1 · Build 2.", contains=True)
                need(tree_inventory(project) == saved, "reopening-changed-exact-version-project")
                result["reopenedExactSavedVersion"] = True
                (work / "reopen-token").unlink(missing_ok=True)
            record(mode, verify_version)
        elif mode == "cli-restart-scope":
            from cli_restart_scope import exercise
            record(mode, lambda result: exercise(ui, work, result, pick=pick_project, restart=ordinary_restart))
        elif mode == "cli-lease-expiry":
            record("cli-lease-admission", lambda result: cli_lease_admission(ui, work, result))
        elif mode == "android-upload-key":
            from android_upload_key import exercise
            record(mode, lambda result: exercise(ui, work, result, pick=pick_project, select=menu))
        elif mode == "fresh-empty-vault":
            from vault_fresh_profile import empty_lifecycle
            record(mode, lambda result: empty_lifecycle(ui, work, result, pick=pick_project, restart=ordinary_restart))
        elif mode in {"fresh-vault-profile", "fresh-vault-continuation", "fresh-vault-denied-permissions"}:
            from vault_fresh_profile import exercise
            record(mode, lambda result: exercise(ui, work, result, pick=pick_project, select=menu,
                                                 native_pick=choose_native_path,
                                                 restart=ordinary_restart if mode == "fresh-vault-continuation" else None,
                                                 denied_permissions=mode == "fresh-vault-denied-permissions"))
        elif mode == "android-helper":
            record(mode, lambda result: android_helper(ui, work, result))
        elif mode == "android-history":
            record("android-history", lambda result: android_history(ui, work, result))
        elif mode in {"git-rename", "git-switch", "git-switch-same-tip"}:
            from git_mutations import branch_mutations
            record(mode, lambda result: branch_mutations(ui, work, result, pick_project, menu, mode))
        elif mode == "artifact-bytes":
            record(mode, lambda result: artifact_bytes(ui, work, result, finish))
        elif mode == "github-local-availability":
            record(mode, lambda result: github_local_availability(ui, work, result))
        elif mode == "github-readiness":
            record("github-readiness", lambda result: github_readiness(ui, work, result))
        elif mode == "git-index-race":
            from git_index_race import exercise
            record(mode, lambda result: exercise(ui, work, result, pick_project))
        elif mode == "git-local-init":
            from git_mutations import initialize_local
            record(mode, lambda result: initialize_local(ui, work, result, pick_project))
        elif mode == "git-commit":
            from git_mutations import local_commit
            record(mode, lambda result: local_commit(ui, work, result, pick_project))
        elif mode == "git-branches":
            from git_mutations import branch_mutations
            record("git-branches", lambda result: branch_mutations(ui, work, result, pick_project, menu, "branches"))
        elif mode == "git-remaining":
            from git_mutations import branch_mutations
            record("git-unstage", lambda result: branch_mutations(ui, work, result, pick_project, menu, "unstage"))
            record("git-branches", lambda result: branch_mutations(ui, work, result, pick_project, menu, "branches"))
        elif mode == "listing-jpeg":
            from listing_jpeg import exercise
            record(mode, lambda result: exercise(ui, work, result, configure=configure_listing, pick=pick_image))
        elif mode == "listing":
            record("listing-copy", lambda result: listing(ui, work, result, finish))
        elif mode == "listing-invalid":
            record("listing-invalid", lambda result: listing_invalid(ui, work, result, finish))
        else:
            record("listing-copy", lambda result: listing(ui, work, result, finish))
            if not receipt["cases"]["listing-copy"]["passed"]:
                cancel = ui.command("element.find", selector={"label": "Cancel / close original review",
                                                              "role": "button", "enabled": True})
                if len(cancel["nodes"]) == 1:
                    ui.click("Cancel / close original review", category="button")
            record("initialization", lambda result: initialize(ui, work, source, result, finish))
            record("cli-version-prepare-save", lambda result: cli_version(ui, work, result))
    except Exception as error:
        receipt["setupFailure"] = f"{type(error).__name__}: {str(error)[:250]}"
    finally:
        for result, verify in finish:
            try:
                verify()
            except Exception as error:
                result["passed"] = False
                result["fixtureReadbackFailure"] = type(error).__name__
        save()
        if client:
            client.close()
        if connection:
            (connection.parent / "stop").touch()
        (work / "token").unlink(missing_ok=True)
    wanted = {"file-boundary-batch": 2, "workspace-editor-batch": 3, "provider-boundary-batch": 4, "tool-readiness-batch": 2, "initialization-batch": 2, "listing-edge-batch": 2, "android-history": 1, "android-upload-key": 1, "android-helper": 1, "fresh-empty-vault": 1, "fresh-vault-profile": 1, "fresh-vault-continuation": 1, "fresh-vault-denied-permissions": 1, "artifact-bytes": 1, "cli-lease-expiry": 1, "cli-restart-scope": 1, "manual-version": 1, "manual-version-reopen": 1, "metadata-locales": 1, "initialization-concurrent-change": 1, "project-draft-scope": 1, "xcode-prerequisites": 1, "ios-archive-cancel": 1, "ios-archive-local": 1, "ios-archive-pinned": 1, "metadata-root": 1, "workflow-files": 1, "workflow-preview-integrity": 1, "installation-window": 2, "installation-integrity": 2, "store-cli-gates": 2, "workspace-recovery": 2, "renderer-restart": 1, "renderer-force-restart": 1, "cli-version-diagnosis": 1, "apfs-recovery": 1, "apfs-listing": 1, "apfs-listing-reopen": 1, "apfs-listing-patched": 1, "github-readiness": 1, "github-local-availability": 1, "git-commit": 1, "git-local-init": 1, "git-index-race": 1, "git-rename": 1, "git-switch": 1, "git-switch-same-tip": 1, "git": 1, "git-branches": 1, "git-remaining": 2, "listing": 1, "listing-jpeg": 1, "listing-invalid": 1}.get(mode, 3)
    return 0 if len(receipt["cases"]) == wanted and all(case["passed"] for case in receipt["cases"].values()) else 1


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    work, action = Path(sys.argv[1]), Path(sys.argv[2])
    mode = sys.argv[3] if len(sys.argv) > 3 else "workspace"
    if mode.startswith("stock-"):
        suite = "cli-read" if mode in {"stock-cli-lease", "stock-cli-boundaries", "stock-cli-inbox"} else mode.removeprefix("stock-")
        need(suite in macos_release_ui.SUITE_SCENARIOS, "original-suite-not-supported")
        macos_release_ui.UI_TEST_ACTION_REVISION = "8d1fdc28f271bcc12778255d803723ab76a0c033"
        macos_release_ui.UI = SignedWorkspace
        media = Path(os.environ["RUNNER_TEMP"]) / "exact-batch-media"
        raise SystemExit(macos_release_ui.observe(work, action, media, suite))
    raise SystemExit(main(work, action, mode))
