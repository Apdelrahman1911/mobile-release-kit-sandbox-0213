"""Exercise the public CLI across the same signed app's ordinary process replacement."""

import json
from pathlib import Path
import subprocess

from fixtures import tree_inventory
from macos_release_ui import CLI, need


def exercise(ui, work, result, *, pick, restart):
    project = (work / "MRK Verification Android").resolve(strict=True)
    baseline = tree_inventory(project)

    def request(command, *args):
        response = subprocess.run([str(CLI), command, *args, "--json"], capture_output=True, timeout=15)
        data = json.loads(response.stdout)
        payload = data.get("response", {})
        reason = data.get("error") or (payload.get("value") if payload.get("kind") == "error" else None)
        result.setdefault("publicCLIObservations", []).append(
            {"command": command, "exit": response.returncode, "kind": payload.get("kind"), "reason": reason})
        return response.returncode, data, payload.get("value"), reason

    def attach_project():
        try:
            ui.observe_label(project.name, role="heading", timeout=7)
            ui.project_name = project.name
        except AssertionError:
            pick(ui, project)

    def access():
        ui.page("Project settings")
        label = "Check access"
        if not ui.command("element.find", selector={"label": label, "role": "button"})["nodes"]:
            ui.click("Advanced · CLI / AI access", category="disclosuretriangle", contains=True)
        ui.click(label, category="button")

    def grant():
        ui.click("Allow selected project for 1 hour", category="button")
        ui.observe_label("1 project was allowed at last check", contains=True)
        code, data, facts, _ = request("status")
        need(code == 0 and facts["readGrantAuthorizesExecution"] is False, "unexpected-execution-grant")
        code, _, projects, _ = request("projects")
        need(code == 0 and len(projects) == 1 and projects[0]["registeredInCurrentHost"] is True,
             "exact-scoped-project-not-read-back")
        return data["serviceInstance"], projects[0]["projectId"]

    attach_project()
    access()
    old, project_id = grant()
    result["existingGrantBeforeRestart"] = True
    restart(result)
    attach_project()
    access()
    ui.observe_label("Off at last check", contains=True)
    code, _, _, reason = request("status")
    need((code, reason) in {(3, "unavailable"), (4, "access_denied")},
         "prior-read-grant-survived-restart")
    result["oldLeaseDidNotSurviveOrdinaryRestart"] = True
    current, same_project = grant()
    need(current != old and same_project == project_id, "restart-did-not-bind-fresh-instance-and-same-project")
    code, _, value, _ = request("observe", same_project)
    need(code == 0 and value["projectId"] == same_project, "fresh-instance-did-not-read-exact-project")
    before = request("requests", same_project)[2]
    code, _, _, reason = request("local-history-prepare", same_project, old, "enroll")
    after = request("requests", same_project)[2]
    need(code != 0 and reason in ("access_denied", "conflict", "state_unknown") and
         before is not None and before == after and tree_inventory(project) == baseline,
         "wrong-service-instance-was-not-safely-rejected")
    result["retiredServiceInstanceRefusedAndNoRequestCreated"] = True
    ui.click("Turn off access", category="button")
    code, _, _, reason = request("status")
    need(code == 4 and reason == "access_denied", "replacement-project-grant-did-not-revoke")
    result["freshGrantRevokedAndFixturePreserved"] = True
    result["passed"] = True
