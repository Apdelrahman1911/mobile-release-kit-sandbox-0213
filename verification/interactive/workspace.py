"""Exercise the original signed window on a clean console using synthetic inputs."""

import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "batch"))
sys.path[:0] = [str(Path.cwd() / "src"), str(Path.cwd() / "desktop/tools")]
from fixtures import initialization_fixture, listing_fixture, tree_inventory
from macos_release_ui import UI, need, open_session, until


def original_sheet(ui, title):
    return ui.node(title, contains=True)


def pick_image(ui, project_file=None):
    ui.click("Choose image files…", category="button")
    title = "Choose up to 10 public PNG or JPEG listing images"
    original_sheet(ui, title)
    if project_file is None:
        ui.click("Cancel", category="button")
        ui.node("Choose image files…", category="button", enabled=True)
        return
    ui.keys("command", "shift", "g")
    def navigation():
        rows = ui.command("tree.snapshot", format="compact", limit=45)["nodes"]
        if not rows or rows[0]["id"] != f"mac:{ui.payload_pid()}:0" or rows[0]["role"] != "sheet":
            return None
        controls = [row for row in rows if row["role"] == "textfield" and row["visible"] and row["enabled"]]
        return controls[0] if len(controls) == 1 else None
    until(navigation, 10, "original-native-navigation")
    ui.keys("command", "a")
    ui.command("text.insert", text=str(project_file))
    until(lambda: (navigation() or {}).get("text") == str(project_file), 10, "native-image-path-readback")
    ui.keys("return")
    original_sheet(ui, title)
    ui.click("Open", category="button")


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
    snapshot, target = ui.original_node(label, selection)
    ui.command("element.click", snapshot_id=snapshot, id=target["id"], settle="fast", return_diff=True)
    ui.click(choice, category="menuitem")


def initialize(ui, work, source, result):
    settings = {"TEST_RUNNER_MRK_NORMAL_UI_APPLICATION_SOURCE": source}
    verify = initialization_fixture(work, settings, result)
    project = Path(settings["TEST_RUNNER_MRK_CURRENT_INITIALIZATION_PROJECT"])
    try:
        ui.pick(project)
        ui.click("Advanced: prepare release files together", contains=True)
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
        if ui.project_name:
            ui.page("Overview")
        ui.pick(project)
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


def main(work, action):
    evidence = work / "evidence"
    identity = json.loads((evidence / "INSTALLED.json").read_bytes())
    source = identity["sourceCommit"]
    receipt = {"identity": identity, "cases": {}}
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
        record("listing-copy", lambda result: listing(ui, work, result))
        record("initialization", lambda result: initialize(ui, work, source, result))
    except Exception as error:
        receipt["setupFailure"] = f"{type(error).__name__}: {str(error)[:250]}"
    finally:
        save()
        if client:
            client.close()
        if connection:
            (connection.parent / "stop").touch()
        (work / "token").unlink(missing_ok=True)
    return 0 if len(receipt["cases"]) == 2 and all(case["passed"] for case in receipt["cases"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
