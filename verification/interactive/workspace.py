"""Exercise the original signed window on a clean console using synthetic inputs."""

import hashlib
import json
import re
import subprocess
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "batch"))
sys.path[:0] = [str(Path.cwd() / "src"), str(Path.cwd() / "desktop/tools")]
from fixtures import initialization_fixture, listing_fixture, tree_inventory
import macos_release_ui
from macos_release_ui import APP, UI, need, open_session, until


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
    if ui.project_name:
        ui.page("Overview")
    ui.click("Open another project folder" if ui.project_name else "Choose project folder", category="button")
    choose_native_path(ui, "Choose a mobile project folder", project)
    ui.node(project.name, category="heading")
    ui.project_name = project.name


def pick_image(ui, project_file=None):
    button = "Choose image files…"
    selector = ui.selector(button, category="button", enabled=True)
    ui.scroll_to(selector, None)
    _, control = ui.node(button, category="button", actionable=True, enabled=True)
    box = control["bounds"]
    _, window = ui.node("Mobile Release Kit", category="window")
    bounds = window["bounds"]
    x, y = box["x"] + box["width"] // 2, box["y"] + box["height"] // 2
    need(bounds["x"] < x < bounds["x"] + bounds["width"] and bounds["y"] + 35 < y <
         min(bounds["y"] + bounds["height"] - 8, ui.screen["height"] - 65), "image-picker-control-outside-viewport")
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


def initialize(ui, work, source, result):
    settings = {"TEST_RUNNER_MRK_NORMAL_UI_APPLICATION_SOURCE": source}
    verify = initialization_fixture(work, settings, result)
    project = Path(settings["TEST_RUNNER_MRK_CURRENT_INITIALIZATION_PROJECT"])
    try:
        pick_project(ui, project)
        ui.click("Advanced: prepare release files together", category="disclosuretriangle", contains=True)
        config = project / "release/mobile-release.json"
        config.replace(project.parent / "original-initialization-config.json")
        before = tree_inventory(project)
        ui.edit("Toolkit repository (owner/repo)", "Apdelrahman1911/mobile-release-kit")
        ui.edit("Full toolkit commit", source)
        ui.click("Review initialization", category="button")
        ui.node("Complete local file plan", category="heading")
        ui.image("initialization-original-review")
        need(tree_inventory(project) == before, "project-changed-before-initialization-consent")
        result["untouchedBeforeConsent"] = True
        ui.click("I reviewed the complete plan above and confirm these local file creations and ignore additions.",
                 category="checkbox")
        ui.node("Initialize project", category="button", actionable=True, enabled=True)
        result["consentEnabledOriginalAction"] = True
        ui.click("Initialize project", category="button")
        until(lambda: config.is_file() and (project / ".github/workflows/mobile-preflight.yml").is_file(),
              50, "initialized-files-did-not-appear")
        ui.node("Initialization confirmed.", contains=True)
        result["passed"] = True
        ui.image("initialization-original-result")
    finally:
        verify()


def listing(ui, work, result):
    settings = {}
    verify = listing_fixture(work, settings, result)
    project = Path(settings["TEST_RUNNER_MRK_CURRENT_LISTING_PROJECT"])
    destination = project / settings["TEST_RUNNER_MRK_CURRENT_LISTING_TARGET"]
    original = project.parent / "listing-source/لقطة.png"
    try:
        pick_project(ui, project)
        ui.page("Store listing")
        menu(ui, "Listing platform", "Android / Google Play")
        menu(ui, "Listing language / locale", "fr-FR")
        menu(ui, "Image slot / Apple device size", "Phone screenshots")
        pick_image(ui)
        need(not destination.exists(), "cancel-wrote-listing-image")
        result["pickerCancelledWithoutCopy"] = True
        pick_image(ui, original)
        ui.click("Review exact copy choices", category="button")
        ui.node(destination.relative_to(project).as_posix(), contains=True)
        ui.image("listing-original-review")
        need(not destination.exists(), "image-copied-before-consent")
        result["untouchedBeforeConsent"] = True
        ui.click("I reviewed every destination, replacement and final order.", category="checkbox", contains=True)
        ui.node("Confirm local image copy", category="button", actionable=True, enabled=True)
        result["consentEnabledOriginalAction"] = True
        ui.click("Confirm local image copy", category="button")
        until(destination.is_file, 35, "reviewed-image-did-not-appear")
        ui.node("Reviewed public images copied locally", category="heading")
        data = destination.read_bytes()
        need(data[:8] == b"\x89PNG\r\n\x1a\n" and data[16:24] == b"\x00\x00\x048\x00\x00\x07\x80",
             "listing-output-format-or-dimensions")
        result["png1080x1920"] = True
        result["passed"] = True
        ui.image("listing-original-result")
    finally:
        verify()


def cli_version(ui, work, result):
    project = work / "MRK Verification Android"
    version_path = project / "public/version.properties"
    original = version_path.read_bytes()
    pick_project(ui, project)
    ui.page("Project settings")
    ui.click("Advanced · CLI / AI access", category="disclosuretriangle", contains=True)
    ui.click("Check access", category="button")
    ui.click("Allow selected project for 1 hour", category="button")
    ui.node("1 project was allowed at last check", contains=True)
    ui.page("Overview")
    ui.click("Edit version & build number", category="disclosuretriangle", contains=True)
    ui.click("Check writer availability", category="button")
    ui.node("Open saved version editor", category="button", enabled=True)
    ui.click("Advanced: CLI version preparation", category="disclosuretriangle", contains=True)
    ui.click("Advanced: allow installed CLI to save this review", category="disclosuretriangle", contains=True)
    cli = APP / "Contents/MacOS/mrk"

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

    code, status, detail = invoke("status")
    need(code == 0 and detail["readGrantAuthorizesExecution"] is False, "exact-READ-grant")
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
        code, _, current = invoke("version-edit-status", project_id, instance, request)
        need(isinstance(current, dict) and current["origin"] == scope, "original-version-observation-mismatch")
        phase = current["phase"]
        if phase == "reviewing" and current.get("review") and code == 0:
            reviewed = current["review"]
            break
        need(phase not in {"unknown", "final", "stopping"}, "version-Prepare-ended-" + phase)
        time.sleep(0.65)
    need(reviewed is not None, "version-Prepare-remained-pending")
    need(reviewed["name"] == "2.3.4" and reviewed["build"] == "8" and
         reviewed["beforeSha256"] == hashlib.sha256(original).hexdigest() and version_path.read_bytes() == original,
         "reviewed-version-changed-before-approval")
    result["reviewBeforeSave"] = True
    button = "Allow this version Save once"
    selector = {"label": button, "role": "button"}
    _, action = ui.original_node(button, ui.command("element.find", selector=selector))
    need(not action["enabled"], "READ-unexpectedly-allowed-save")
    ui.click("and allow this one Save", category="checkbox", contains=True)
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
    # Explicitly permit the version used by this disposable driver comparison.
    # The production 0.2.13 software, bindings, and shipping pin are untouched.
    revision = subprocess.check_output(["/usr/bin/git", "-C", str(action), "rev-parse", "HEAD"], text=True).strip()
    allowed_driver_revisions = {"ba613cfd496c4bac706ce012fa6f0672e6cb7890",
                                "f1505c7541f8b9429006aeec7bc83570f57e0e60"}
    need(revision in allowed_driver_revisions, "unexpected-comparison-driver")
    macos_release_ui.UI_TEST_ACTION_REVISION = revision
    receipt = {"identity": identity, "driverRevision": revision, "cases": {}}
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

    try:
        connection, client = open_session(work, action)
        capabilities = json.loads(client.fetch("/v2/capabilities"))
        ui = UI(client, evidence, capabilities["screen"])
        ui.local_network_decision(capabilities)
        receipt["originalWindow"] = ui.attach_original_window()
        save()
        if mode == "git":
            from git_mutations import branch_mutations
            record("git-writes", lambda result: branch_mutations(ui, work, result, pick_project, menu))
        else:
            record("initialization", lambda result: initialize(ui, work, source, result))
            record("cli-version-prepare-save", lambda result: cli_version(ui, work, result))
            record("listing-copy", lambda result: listing(ui, work, result))
    except Exception as error:
        receipt["setupFailure"] = f"{type(error).__name__}: {str(error)[:250]}"
    finally:
        save()
        if client:
            client.close()
        if connection:
            (connection.parent / "stop").touch()
        (work / "token").unlink(missing_ok=True)
    return 0 if len(receipt["cases"]) == (1 if mode == "git" else 3) and all(case["passed"] for case in receipt["cases"].values()) else 1


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else "workspace"))
