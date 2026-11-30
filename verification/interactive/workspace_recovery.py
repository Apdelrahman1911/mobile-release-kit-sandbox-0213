"""Exercise repeated signed workspace operations and an owned renderer interruption."""

import math
import os
import re
import signal
import subprocess
import time

from macos_update_check import resource_sample


def active_workspace(ui, project, result, *, need, pick, inventory):
    baseline = inventory(project)
    pick(ui, project)
    original = ui.payload_pid()
    started = time.monotonic()
    metrics = []
    durations = []
    routes = ("GitHub", "Project settings", "Store listing", "Overview")
    while time.monotonic() - started < 180 and len(durations) < 24:
        cycle = time.monotonic()
        for route in routes:
            before = time.monotonic()
            ui.page(route)
            need(ui.payload_pid() == original, "original-active-workspace-process-changed")
            metric = resource_sample(original, started, "active")
            need(metric["appRssKiB"] is not None and metric["processes"] >= 1, "active-sample-missing-original-app")
            metrics.append(metric)
            durations.append(round(time.monotonic() - before, 3))
        # Sample repeated work over useful time while preserving a real window.
        deadline = min(started + 180, cycle + 30)
        if (remaining := deadline - time.monotonic()) > 0:
            time.sleep(remaining)
    need(len(metrics) >= 12 and inventory(project) == baseline, "active-observation-incomplete-or-fixture-changed")
    result.update(actions=len(metrics), elapsedSeconds=round(time.monotonic() - started, 2),
                  peakAppRssKiB=max(row["appRssKiB"] for row in metrics),
                  maximumSupportingProcesses=max(row["processes"] - 1 for row in metrics),
                  maximumActionSeconds=max(durations), lastActionSeconds=durations[-1],
                  firstAppRssKiB=metrics[0]["appRssKiB"], lastAppRssKiB=metrics[-1]["appRssKiB"],
                  sameOriginalProcess=True, exactProjectUnchanged=True, resourceSamples=metrics, passed=True)


def renderer_interruption(ui, project, result, *, need, until, inventory, restart=None):
    baseline = inventory(project)
    ui.page("Overview")
    ui.click("Edit version & build number", category="disclosuretriangle", contains=True)
    ui.click("Open saved version editor", category="button")
    label = "Build number"
    ui.click(label, category="textfield", contains=True)
    ui.keys("command", "a")
    ui.command("text.insert", text="2")
    ui.click("Validate and review values", category="button")
    ui.observe_label("Edit only the two selected value spans", contains=True)
    ui.click("Save version values…", category="button")
    ui.observe_label("Save the new version?", contains=True)
    need(not ui.observe_label("Save version values", role="button")["enabled"], "version-save-enabled-without-consent")
    need(inventory(project) == baseline, "original-project-changed-before-interruption")
    result["originalPendingReviewDidNotAuthorizeApply"] = True

    # A process name alone cannot authorize a signal to an XPC service.
    # Require a same-user WebKit process which launchd attributes to this
    # exact original payload, and decline if that evidence is unavailable.
    original = ui.payload_pid()
    census = subprocess.run(["/bin/ps", "-ax", "-o", "pid=,uid=,comm="], capture_output=True,
                            check=True, text=True, timeout=8).stdout
    matches = []
    for line in census.splitlines():
        columns = line.split(maxsplit=2)
        if len(columns) != 3 or columns[1] != str(os.getuid()):
            continue
        pid_text, _, exe = columns
        if not exe.endswith("/com.apple.WebKit.WebContent"):
            continue
        try:
            pid = int(pid_text)
        except ValueError:
            continue
        info = subprocess.run(["/usr/bin/sudo", "-n", "/bin/launchctl", "procinfo", str(pid)],
                              capture_output=True, check=False, text=True, timeout=8)
        owner = re.search(r"(?mi)^\s*responsible(?: process)?(?: pid)?\s*[:=]\s*(\d+)(?:\s|$)", info.stdout)
        if info.returncode == 0 and owner and int(owner[1]) == original:
            matches.append(pid)
    result["provenOriginalWebContentCandidates"] = len(matches)
    need(len(matches) == 1 and matches[0] != original, "original-webcontent-ownership-not-provable")
    pid = matches[0]
    os.kill(pid, signal.SIGKILL)
    result["originalWebContentTerminated"] = True
    need(inventory(project) == baseline, "webcontent-interruption-changed-unapproved-project")
    result["exactProjectPreservedAtInterruption"] = True
    def webview_ready():
        try:
            nodes = ui.command("tree.snapshot", format="compact", limit=55)["nodes"]
            return any(row["role"] == "webarea" for row in nodes)
        except Exception:
            if ui.ownership_conflict:
                raise
            return False
    try:
        until(webview_ready, 22, "original-workspace-did-not-recover-visibility")
        result["webViewRecoveredInOriginalProcess"] = True
    except AssertionError:
        if restart is None:
            raise
        restart(result)
        until(webview_ready, 22, "original-relaunched-workspace-did-not-render")
    ui.page("Overview")
    anchors = ui.command("tree.snapshot", format="full", limit=450)["nodes"]
    need(not any("Save the new version?" in ((row.get("name") or "") + (row.get("text") or ""))
                 for row in anchors), "expired-review-still-displayed")
    need(inventory(project) == baseline, "recovery-changed-unapproved-project")
    result["originalReviewAuthorityClearedAtRecoveredWorkspace"] = True
    result["passed"] = True
