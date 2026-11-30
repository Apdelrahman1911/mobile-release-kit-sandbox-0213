"""Exercise original request routing without approving any local or remote write."""

import json
from pathlib import Path
import subprocess
from cli_lease_expiry import inventory


def exercise(ui, cli, project, project_id, instance, revision, results, need):
    baseline = inventory(project)

    def request(command, *options, stdin=None):
        completed = subprocess.run([str(cli), command, *options, "--json"], input=stdin,
                                   capture_output=True, timeout=18)
        reply = json.loads(completed.stdout)
        value = reply.get("response", {}).get("value")
        error = reply.get("error") or (value if isinstance(value, str) else None)
        results.setdefault("traces", []).append({"command": command, "exit": completed.returncode,
              "kind": reply.get("response", {}).get("kind"), "error": error})
        return completed.returncode, value, error

    new_id = "org.mrk.fixture.alternative"
    change = json.dumps({"selection": {"platform": "android", "target": ":app", "project": None},
                        "desiredIdentity": new_id, "identityIntent": "new-application"}).encode()
    code, _, error = request("identity-request", project_id, str(revision), "--stdin", stdin=change)
    results["identityProposalRefusedUnderReadOnly"] = code != 0 and error == "access_denied"
    need(inventory(project) == baseline, "ordinary-read-identity-proposal-changed-original-files")
    results["identityBoundaryPreservedOriginal"] = True

    code, current, _ = request("local-history-prepare", project_id, instance, "enroll")
    need(code == 0 and isinstance(current, dict) and current.get("phase") in {"queued", "opening", "reviewing"},
         "original-history-Prepare-was-not-retained")
    origin = current.get("origin", {})
    need(origin.get("projectId") == project_id and origin.get("serviceInstance") == instance,
         "original-history-scope-differed")
    results["originalHistoryPrepareAccepted"] = True
    req = origin["requestId"]

    try:
        ui.page("Automation")
        ui.click("Release history step", category="disclosuretriangle")
        ui.click("Check status", category="button", region="Release history step")
        ui.observe_label("CLI preparation:", contains=True)
        results["originalHistoryVisibleInAutomation"] = True
        ui.click("Show Release history", category="button")
        ui.observe_label("Release history", contains=True)
        results["routedToOriginalHistoryWithoutApproval"] = True
    finally:
        code, state, _ = request("local-history-cancel", project_id, instance, req)
        results["cancellationReturnedOriginal"] = code in {0, 5} and isinstance(state, dict) and state.get("origin") == origin
        unchanged = inventory(project) == baseline and not (project / ".mobile-release").exists()
        results["originalFilesAndUninitializedHistoryPreserved"] = unchanged
        need(unchanged, "unapproved-automation-changed-fixture")
