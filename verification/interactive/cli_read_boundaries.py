"""Check scoped read permission against operational paths on a disposable project."""

import json
import subprocess


def enforce(cli, project, service, revision, fixture, baseline, results):
    # These are the public Prepare or Scope operations on the owned fixture.
    # No Apply, Start, Store or credential submission is sent.
    def invoke(command, *args):
        proc = subprocess.run([str(cli), command, *args, "--json"], capture_output=True, timeout=22)
        response = json.loads(proc.stdout)
        data = response.get("response", {})
        error = data.get("value") if data.get("kind") == "error" else response.get("error")
        row = {
            "command": command, "return": proc.returncode, "protocol": response.get("version"),
            "kind": data.get("kind"), "reason": error if isinstance(error, str) else None,
        }
        results.append(row)
        return row, data.get("value")

    requests = (
        ("initialization-prepare", project, revision),
        ("local-check", project, revision),
        ("android-build-prepare", project, revision),
        ("ios-archive-prepare", project, revision),
        ("git-index-scope", project),
        ("git-commit-scope", project),
        ("git-repository-scope", project),
        ("git-remote-scope", project),
        ("metadata-images-scope", project),
        ("workflow-edit-prepare", project, revision),
        ("local-history-scope", project),
        ("credential-scope", project),
    )
    for args in requests:
        try:
            row, _ = invoke(*args)
            row["explicitlyDenied"] = row["protocol"] == 1 and row["return"] != 0 and row["reason"] == "access_denied"
        except (ValueError, subprocess.TimeoutExpired):
            results.append({"command": args[0], "noBoundedJsonResponse": True})

    for args in (
        ("configuration-read", project, revision),
        ("metadata-text-read", project, revision, "android", "fr-FR"),
        ("local-history-prepare", project, service, "list", "--android"),
    ):
        try:
            row, value = invoke(*args)
            if isinstance(value, dict):
                row["phase"] = value.get("phase")
        except (ValueError, subprocess.TimeoutExpired):
            results.append({"command": args[0], "noBoundedJsonResponse": True})

    from cli_lease_expiry import inventory
    return inventory(fixture) == baseline
