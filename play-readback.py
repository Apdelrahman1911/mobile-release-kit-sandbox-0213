"""Read one approved sandbox package and discard the ephemeral Google Play edit."""
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re


PACKAGE = "io.github.apdelrahman1911.mrksandbox0213"
EDIT = f"/androidpublisher/v3/applications/{PACKAGE}/edits"


def request(method, path, token, body=None):
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    connection = HTTPSConnection("androidpublisher.googleapis.com", timeout=15)
    try:
        connection.request(method, path, headers=headers, body=body)
        reply = connection.getresponse()
        raw = reply.read(131073)
        if len(raw) > 131072:
            raise SystemExit("Play returned an oversized reply")
        return reply.status, json.loads(raw) if raw else {}
    finally:
        connection.close()


def failure(stage, status, body):
    error = body.get("error", {})
    categories = {
        "UNAUTHENTICATED", "PERMISSION_DENIED", "NOT_FOUND", "INVALID_ARGUMENT", "FAILED_PRECONDITION",
    }
    code = error.get("status")
    summary = error.get("message", "").lower()
    reasons = (
        ("application-not-found", ("package not found", "application not found", "app not found")),
        ("permission-denied", ("permission", "not authorized", "not have access")),
        ("first-upload-required", ("at least one apk", "not uploaded", "no apk")),
    )
    classification = next((label for label, clues in reasons if any(clue in summary for clue in clues)), "unclassified")
    return {"stage": stage, "http": status, "status": code if code in categories else None,
            "classification": classification}


def main():
    if json.loads(Path("release/mobile-release.json").read_bytes())["android"]["applicationId"] != PACKAGE:
        raise SystemExit("unexpected sandbox package")
    token = os.environ.pop("PLAY_TOKEN")
    status, body = request("POST", EDIT, token, body="{}")
    if status not in (200, 201):
        print(json.dumps(failure("create-uncommitted-edit", status, body), sort_keys=True))
        raise SystemExit(1)
    edit = body.get("id")
    if type(edit) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", edit):
        raise SystemExit("remote edit creation returned an unbound identity")
    read = {}
    try:
        status, tracks = request("GET", f"{EDIT}/{edit}/tracks", token)
        if status == 200:
            rows = tracks.get("tracks", [])
            if not isinstance(rows, list) or len(rows) > 100:
                raise SystemExit("unexpected sandbox track roster")
            read = {"http": status, "tracks": len(rows),
                    "totalReleases": sum(len(row.get("releases", [])) for row in rows)}
        else:
            read = failure("list-tracks", status, tracks)
    finally:
        cleanup, data = request("DELETE", f"{EDIT}/{edit}", token)
        cleanup_result = {"http": cleanup, "confirmed": cleanup in (200, 204)}
        print(json.dumps({"packageId": PACKAGE, "trackRead": read, "editDiscard": cleanup_result}, sort_keys=True))
    if read.get("http") != 200 or not cleanup_result["confirmed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
