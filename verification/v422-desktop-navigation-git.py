"""Exercise the installed release through a pinned ui-test-actions loopback session."""
import argparse
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time


APP = Path("/Applications/Mobile Release Kit.app")
PRODUCT = Path("/Library/Application Support/MobileReleaseKit")
CLI = PRODUCT / "Mobile Release Kit.app/Contents/MacOS/mrk"
FIXTURE = Path("tests/fixtures/macos_android_journey")
VERSION_FILE = Path("public/version.properties")
CONFIG_FILE = Path("release/mobile-release.json")
PAYLOAD_PATTERN = r"[/]MobileReleaseKitPayload\.app/Contents/MacOS/mobile-release-kit-desktop( |$)"
CONSOLE_OCR = Path(__file__).with_name("macos_release_ui_privacy.swift")
PAGE_HEADINGS = {
    "Overview": "Get your app ready.",
    "Build & release": "Build and release your app",
    "Store listing": "Write your Store listing",
    "Signing & accounts": "Signing and Store accounts",
    "Project settings": "Set up your project",
    "Build tools": "Check your build tools",
    "GitHub": "Connect GitHub",
    "Build files": "Inspect a build",
    "Recover work": "Check interrupted work safely",
    "Automation": "Let a command-line tool help",
}
NAVIGATION_SCENARIOS = {"nav-" + re.sub(r"[^a-z]+", "-", page.lower()).strip("-"): page for page in PAGE_HEADINGS}
EXPECTED_SCENARIOS = {
    "native-console-admission", "cold-runtime-and-cli-denial", "cancel-native-project-picker",
    "bound-native-project-selection", *NAVIGATION_SCENARIOS, "cli-grant-and-revoke",
    "version-cancel-save-quit-reopen", "git-local-diff-and-no-side-effects", "window-layouts",
}

SUITE_SCENARIOS = {
    "local-git-diagnostic": {"native-console-admission", "bound-native-project-selection", "independent-original-local-branch-action"},
    "initialization-diagnostic": {"native-console-admission", "bound-native-project-selection", "initialize-exact-release-files-cancel-repeat-and-refuse-conflict"},
    "workspace": EXPECTED_SCENARIOS,
    "cli-read": {"native-console-admission", "bound-native-project-selection", "installed-cli-read-data-and-refusals"},
    "vault-lifecycle": {"native-console-admission", "bound-native-project-selection", "vault-cancel-lock-reopen"},
    "metadata": {"native-console-admission", "bound-native-project-selection", "metadata-negative-cancel-save-readback"},
    "projects": {"native-console-admission", "bound-native-project-selection", "project-switch-and-cli-isolation"},
}
METADATA_TITLE = Path("public/store/android/en-US/title.txt")


class Blocked(Exception):
    pass


def need(condition, reason):
    if not condition:
        raise AssertionError(reason)


def call(*argv, timeout=90, check=True):
    return subprocess.run(argv, timeout=timeout, check=check, capture_output=True)


def until(operation, timeout, reason):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = operation()
        if value:
            return value
        time.sleep(0.5)
    raise AssertionError(reason)


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_observation(work, media, suite):
    evidence = work / "evidence"
    status_path = work / "observer-status"
    status = status_path.read_text().strip() if status_path.is_file() else "missing"
    result_path = evidence / "RESULT.json"
    result = json.loads(result_path.read_bytes()) if result_path.is_file() else {}
    scenarios = result.get("scenarios", {})
    expected_scenarios = SUITE_SCENARIOS[suite]
    statuses = {}
    for name in sorted(expected_scenarios):
        state = scenarios.get(name, {}).get("status", "Not Tested")
        statuses[name] = state if state in {"Passed", "Failed", "Blocked", "Not Tested"} else "Invalid"
    summary = dict(observerExit=status if re.fullmatch(r"[0-9]{1,3}", status) else "unavailable",
                   scenarios=statuses, extraScenarioCount=len(scenarios.keys() - expected_scenarios),
                   suite=suite,
                   resultSha256=file_hash(result_path) if result_path.is_file() else None,
                   sourceCommit=result.get("sourceCommit"), harnessCommit=os.environ["GITHUB_SHA"])
    safe_errors = {
        "branch-field-roster", "branch-create-field", "branch-create-field-identity",
        "branch-create-field-value", "branch-picker-exact-alternate",
        "branch-create-changed-checkout-files-or-unrelated-refs",
        "branch-rename-changed-contents-tip-or-unrelated-refs",
        "original-initialization-region", "initialization-review-precondition",
        "initialization-exact-preview", "initialization-confirmed-result",
        "initialization-cancelled-original-review", "initialization-invalid-pin-terminal",
        "initialization-existing-customized-caller-conflict",
        "exact-full-toolkit-pin-entry", "missing-reviewed-inventory-or-unapproved-apply",
        "review-alone-wrote-files", "only-disposable-clean-initialization-fixture",
        "initialization-unapproved-apply-enabled", "git-reviewed-original-heading-missing",
        "git-branch-apply-admitted-before-consent", "git-review-ambiguous", "git-native-refusal-before-branch-review",
        "image-copy-available-before-consent", "exact-image-preview-roster",
        "original-image-copy-review-control-not-ready", "image-picker-not-admitted",
        "original-native-picker-cancellation-projection",
        "single-enabled-android-configuration", "cli-native-original-preparation",
        "original-cli-prepare-final-without-review", "superseded-preparation-result",
        "original-project-picker-did-not-resume", "exact-go-to-folder-sheet",
        "native-folder-completion-did-not-match-fixture",
    }
    failure_codes = {}
    for name in sorted(expected_scenarios):
        row = scenarios.get(name, {})
        if row.get("status") != "Failed":
            continue
        kind, _, code = row.get("reason", "").partition(": ")
        if kind == "AssertionError" and code in safe_errors:
            failure_codes[name] = code
        elif kind == "AssertionError" and code.startswith("missing-or-ambiguous-region-"):
            failure_codes[name] = "ambiguous-region"
        elif kind == "AssertionError" and code.startswith(("missing-or-ambiguous-element-", "target-not-reachable-")):
            failure_codes[name] = "missing-or-unreachable-control"
        elif kind == "ClientError":
            match = re.fullmatch(r"HTTP (408|409) \((condition_timeout|stale_snapshot)\)", code)
            failure_codes[name] = match.group(2) if match else "driver-error"
        else:
            failure_codes[name] = kind if kind in {
                "AssertionError", "AttributeError", "DescriptorError", "ImportError",
                "ModuleNotFoundError", "KeyError", "FileNotFoundError", "CalledProcessError",
            } else "other"
    summary["failureCodes"] = failure_codes
    trace = evidence / "trace.jsonl"
    summary["traceSha256"] = file_hash(trace) if trace.is_file() else None
    payload = json.dumps(summary, sort_keys=True)
    (evidence / "SCENARIO-SUMMARY.json").write_text(payload + "\n")
    print(payload, flush=True)
    manifest_file = media / "RELEASE-MANIFEST.json"
    manifest = json.loads(manifest_file.read_bytes())
    expected = {key: manifest[key] for key in ("sourceCommit", "sourceTree", "buildRun", "carrierRun")}
    expected.update(manifestSha256=file_hash(manifest_file),
                    packageSha256=manifest["packages"]["Install.pkg"]["sha256"],
                    removeSha256=manifest["packages"]["Remove.pkg"]["sha256"])
    need(all(result.get(key) == value for key, value in expected.items()), "observation-release-identity")
    need(result.get("suite") == suite, "observation-suite-identity")
    need(status == "0", "observer-exit-status")
    need(scenarios.keys() == expected_scenarios, "observation-scenario-roster")
    need(all(state == "Passed" for state in statuses.values()), "observation-scenario-failure")
    need(summary["traceSha256"] is not None, "observation-trace-absent")


def detach_install_media(mount, evidence):
    attempts = []
    try:
        for attempt in range(5):
            result = call("/usr/bin/hdiutil", "detach", str(mount), timeout=35, check=False)
            attempts.append(dict(returnCode=result.returncode, error=result.stderr.decode(errors="replace")[-500:]))
            if result.returncode != 16 or attempt == 4:
                return result.returncode
            # Installer can retain the read-only image briefly after its
            # success reply. Retry the detach, never Installer or a forced eject.
            time.sleep(2)
    except (OSError, subprocess.TimeoutExpired) as error:
        attempts.append(dict(error=type(error).__name__))
        return None
    finally:
        (evidence / "detach-install-media.json").write_text(json.dumps(attempts, indent=2) + "\n")


def install(media, work, suite):
    manifest = json.loads((media / "RELEASE-MANIFEST.json").read_bytes())
    name = f"MobileReleaseKit-{manifest['version']}-macos-arm64-Install.dmg"
    image = media / name
    need(file_hash(image) == manifest["images"][name]["sha256"], "exact-install-disk-image")
    reply = call("/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-plist", str(image))
    mounts = [Path(row["mount-point"]) for row in plistlib.loads(reply.stdout)["system-entities"]
              if "mount-point" in row]
    need(len(mounts) == 1 and mounts[0].parent == Path("/Volumes"), "exact-install-volume")
    mount = mounts[0]
    try:
        package = mount / "Install.pkg"
        expected = manifest["packages"]["Install.pkg"]
        for file, digest in ((package, expected["sha256"]), (mount / "producer.json", expected["descriptorSha256"]),
                             (mount / "producer.sig", expected["signatureSha256"])):
            need(file_hash(file) == digest, "signed-install-contents")
        outcome = call("/usr/bin/sudo", "-n", "/usr/sbin/installer", "-pkg", str(package), "-target", "/",
                       timeout=180, check=False)
        (work / "evidence/installer.log").write_bytes(outcome.stdout[-65536:] + outcome.stderr[-65536:])
        need(outcome.returncode == 0, "installer-original-return")
        state = json.loads(call("/usr/bin/sudo", "-n", "/bin/cat", str(PRODUCT / "installation-v2.json")).stdout)
        release = state["current"]["release"]
        need((release["sourceCommit"], release["packageVersion"], release["packageSha256"]) ==
             (manifest["sourceCommit"], manifest["version"], expected["sha256"]), "native-installed-identity")
        call("/usr/bin/codesign", "--verify", "--strict", str(APP))
        call("/usr/bin/codesign", "--verify", "--strict", str(PRODUCT / "Mobile Release Kit.app"))
        installed = dict(sourceCommit=release["sourceCommit"], packageSha256=expected["sha256"],
                         packageVersion=release["packageVersion"], nativeSignaturesVerified=True)
        (work / "evidence/INSTALLED.json").write_text(json.dumps(installed, indent=2) + "\n")
    finally:
        detached = detach_install_media(mount, work / "evidence")
    need(detached == 0, "installer-mounted-media-still-busy")
    shutil.copytree(FIXTURE, work / "MRK Verification Android")
    project = work / "MRK Verification Android"
    if suite == "metadata":
        fixture = json.loads(Path("desktop/native/macos-normal-ui/MRKNormalAppUITests/Fixtures/normal-project-v1.json").read_bytes())
        (project / ".gitignore").write_bytes(base64.b64decode(fixture["stages"]["config"]["project/.gitignore"], validate=True))
        metadata_folder = project / METADATA_TITLE.parent
        metadata_folder.mkdir(parents=True)
        for name in ("title.txt", "short_description.txt", "full_description.txt"):
            encoded = fixture["files"]["project/release/store/android/en-US/" + name]
            (metadata_folder / name).write_bytes(base64.b64decode(encoded, validate=True))
    call("/usr/bin/git", "-C", str(project), "init", "-b", "main")
    call("/usr/bin/git", "-C", str(project), "add", "--all")
    call("/usr/bin/git", "-C", str(project), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "-m", "Original synthetic project")
    if suite == "projects":
        secondary = work / "MRK Verification Secondary"
        shutil.copytree(FIXTURE, secondary)
        (secondary / VERSION_FILE).write_bytes(b"VERSION_NAME=2.1.0\nBUILD_NUMBER=41\n")



class UI:
    def __init__(self, client, evidence, screen):
        self.client = client
        self.evidence = evidence
        self.screen = screen
        self.count = 0
        self.project_name = None
        self.ownership_conflict = None
        self.mac_path_scoping = False

    def command(self, name, **params):
        observations = {"tree.snapshot", "tree.diff", "element.find", "element.wait", "element.assert", "takeover.status",
                        "windows.list", "ui.active_window", "ui.active_application", "screenshot.capture"}
        if self.ownership_conflict and name not in observations:
            raise Blocked(f"UI control is paused after {self.ownership_conflict}")
        self.count += 1
        started = time.monotonic_ns()
        event = dict(sequence=self.count, timeNs=time.time_ns(), command=name, passed=False)
        if "selector" in params:
            event["selector"] = params["selector"]
        if name == "tree.snapshot":
            event["format"] = params.get("format", "full")
        if name in ("element.click", "pointer.click", "pointer.scroll"):
            event["target"] = {key: params[key] for key in ("id", "ref", "x", "y", "dy") if key in params}
        try:
            if name == "batch":
                result = self.client.batch(params["steps"], policy="stop_on_error")
            else:
                result = self.client.command(name, params)
            event.update(passed=result["ok"], error=(result.get("error") or {}).get("code"))
            event["responseBytes"] = len(json.dumps(result, ensure_ascii=False).encode())
            payload = result.get("result")
            if isinstance(payload, dict):
                for key in ("settle", "diff"):
                    metric = payload.get(key)
                    if isinstance(metric, dict):
                        event[key] = {field: metric[field] for field in ("mode", "settled", "elapsed_ms") if field in metric}
        except Exception as error:
            event.update(error=type(error).__name__, httpStatus=getattr(error, "status", None))
            payload = getattr(error, "payload", None)
            if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
                event["errorCode"] = payload["error"].get("code")
            elif name == "batch" and isinstance(payload, dict):
                failed = [step for step in payload.get("steps", []) if step.get("ok") is False]
                if len(failed) == 1:
                    event["errorCode"] = (failed[0].get("error") or {}).get("code")
            code = event.get("errorCode")
            if (event["httpStatus"], code) in {(423, "human_takeover_active"), (409, "device_in_use")}:
                self.ownership_conflict = code
                raise Blocked(f"UI control is paused after {code}") from None
            raise
        finally:
            event["elapsedMs"] = round((time.monotonic_ns() - started) / 1_000_000, 2)
            with (self.evidence / "trace.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event) + "\n")
        need(result["ok"], f"{name}-{event['error']}")
        if name == "batch":
            need(result["completed"] == len(params["steps"]), "ui-batch-incomplete")
            return result["steps"]
        return result["result"]

    def attach_original_window(self):
        pid = self.payload_pid()

        def window():
            choices = [row for row in self.command("windows.list")["windows"]
                       if row["process_id"] == pid and row["title"] == "Mobile Release Kit"]
            need(len(choices) <= 1, "ambiguous-original-app-window")
            return next(iter(choices), None)

        original = until(window, 20, "the-installed-app-did-not-open-its-window")
        focus_evidence = {"originalWindowLocated": True, "focusMethod": "already-focused"}
        target = self.evidence / "macos-focus.json"

        def focused():
            tree = self.command("tree.snapshot", format="full", limit=20, force_refresh=True)
            nodes = tree["nodes"]
            root = nodes[0] if nodes else {}
            role = root.get("role")
            focus_evidence.update(
                observedOriginalPid=root.get("id") == f"mac:{pid}:0",
                rootRole=role if role in {"application", "window", "sheet", "dialog"} else "unrecognized",
                observedAppWindowTitle=root.get("name") == "Mobile Release Kit",
            )
            return tree if (focus_evidence["observedOriginalPid"] and role == "window" and
                            focus_evidence["observedAppWindowTitle"]) else None

        try:
            tree = focused()
            if tree is None:
                focus_evidence["focusMethod"] = "windows.focus"
                receipt = self.command("windows.focus", id=original["id"])
                focus_evidence["verifiedFocusReceipt"] = (
                    receipt.get("focused") is True and receipt.get("verified") is True
                    and receipt.get("window_id") == original["id"]
                    and receipt.get("process_id") == receipt.get("frontmost_pid") == pid
                )
                need(focus_evidence["verifiedFocusReceipt"], "unverified-original-window-focus-receipt")
                tree = until(focused, 10, "the-driver-did-not-observe-the-original-window")
            focus_evidence["windowFocusSettled"] = True
        except Exception:
            focus_evidence["windowFocusSettled"] = False
            # Cross-check the original target independently without sending any input.
            probe = r"""
import AppKit
import CoreGraphics
let expected = Int32(CommandLine.arguments[1])!
let foreground = NSWorkspace.shared.frontmostApplication
let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
    as? [[String: Any]] ?? []
let mainWindow = rows.first { ($0[kCGWindowLayer as String] as? Int) == 0 }
let checked = [
    "workspaceReportsPayload": foreground?.processIdentifier == expected,
    "workspaceReportsProductName": foreground?.localizedName == "Mobile Release Kit",
    "windowServerTopWindowMatchesPayload": mainWindow?[kCGWindowOwnerPID as String] as? Int == Int(expected)
]
FileHandle.standardOutput.write(try JSONEncoder().encode(checked))
"""
            try:
                focus_evidence["nativeReadback"] = json.loads(
                    call("/usr/bin/swift", "-e", probe, str(pid), timeout=22).stdout)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
                focus_evidence["nativeReadbackUnavailable"] = True
            raise
        finally:
            target.write_text(json.dumps(focus_evidence, sort_keys=True) + "\n")
        native_parent_links = any(isinstance(node.get("parent_id"), str) for node in tree["nodes"][1:])
        scope = {"label": "Overview", "role": "button"}
        parents = self.command("element.find", selector={"label": "Workspace navigation"})["nodes"]
        contents = self.command("element.find", selector=scope)["nodes"]
        scoped = self.command("element.find", selector={**scope, "within": {"label": "Workspace navigation"}})["nodes"]
        return {"focusedOriginalPayload": True, "nativeParentLinksAvailable": native_parent_links,
                "navigationRegions": len(parents), "directOverviewMatches": len(contents),
                "scopedOverviewMatches": len(scoped),
                "overviewUnderOriginalNavigation": any(
                    child["id"].startswith(parent["id"] + ".") for child in contents for parent in parents)}

    def selector(self, name, *, category=None, contains=False, enabled=False, region=None):
        selector = {"label_contains" if contains else "label": name}
        if category:
            selector["role"] = category
        if enabled:
            selector["enabled"] = True
        if region:
            if not self.mac_path_scoping:
                selector["within"] = {"label": region}
            else:
                # UI Test Actions #4. macOS paths describe ancestry while parent_id is absent.
                tree = self.command("tree.snapshot", format="full", limit=300)
                groups = [row for row in tree["nodes"] if region in (row.get("name"), row.get("text"))]
                need(len(groups) == 1, f"missing-or-ambiguous-region-{region}")
                candidates = []
                for row in tree["nodes"]:
                    if not row["id"].startswith(groups[0]["id"] + "."):
                        continue
                    if category and row["role"] != category or enabled and not row["enabled"]:
                        continue
                    labels = (row.get("name", ""), row.get("text", ""))
                    matched = any(name in label for label in labels) if contains else name in labels
                    if matched:
                        candidates.append(row)
                need(len(candidates) == 1, f"missing-or-ambiguous-element-{name}")
                selector["id"] = candidates[0]["id"]
        return selector

    def original_node(self, name, found):
        nodes = found["nodes"]
        need(len(nodes) == 1, f"missing-or-ambiguous-element-{name}")
        node = nodes[0]
        root = f"mac:{self.payload_pid()}:0"
        need(node["id"] == root or node["id"].startswith(root + "."), "original-focused-app-window-or-sheet")
        return found["snapshot_id"], node

    def node(self, name, *, category=None, contains=False, enabled=False, actionable=False, region=None):
        selector = self.selector(name, category=category, contains=contains, enabled=enabled, region=region)
        found = self.command("element.wait", selector=selector, state="actionable" if actionable else "visible",
                             timeout_ms=10000)
        return self.original_node(name, found)

    def reveal(self, name, *, category=None, contains=False, enabled=False, actionable=False, region=None):
        selector = self.selector(name, category=category, contains=contains, enabled=enabled, region=region)
        found = self.command("element.find", selector=selector)
        if len(found["nodes"]) == 1:
            node = found["nodes"][0]
            bounds = node.get("bounds") or {}
            if (node["visible"] and bounds.get("width", 0) > 0 and bounds.get("height", 0) > 0
                    and (not actionable or node["enabled"])):
                return self.original_node(name, found)
        scroll = {"selector": selector, "max_scrolls": 12}
        if region == "Workspace navigation":
            scroll["container_selector"] = {"label": region}
        try:
            found = self.command("element.scroll_into_view", **scroll)
            return self.original_node(name, found)
        except Exception as error:
            if (getattr(error, "status", None), getattr(error, "code", None)) != (404, "element_not_found"):
                raise
            recovered = self.reveal_with_wheel(name, selector, actionable=actionable, region=region)
            if recovered is None:
                raise
            self.wheel_recoveries = getattr(self, "wheel_recoveries", 0) + 1
            return recovered

    def reveal_with_wheel(self, name, selector, *, actionable, region):
        # The macOS helper reports false boundaries on desktop WebKit content.
        # https://github.com/ui-test-actions/ui-test-actions/issues/21
        pid = self.payload_pid()
        root = self.command("tree.snapshot", format="full", limit=1, force_refresh=True)["nodes"]
        need(len(root) == 1 and root[0]["id"] == f"mac:{pid}:0" and root[0]["role"] == "window",
             "wheel-viewport-not-original-app-window")
        box = root[0]["bounds"]
        need(box and box["width"] >= 360 and box["height"] >= 350, "wheel-viewport-missing")
        column = 0.16 if region == "Workspace navigation" else 0.73
        x = min(self.screen["width"] - 2, box["x"] + int(box["width"] * column))
        y = min(self.screen["height"] - 2, box["y"] + int(box["height"] * 0.65))
        need(0 <= x and 0 <= y and box["x"] < x < box["x"] + box["width"]
             and box["y"] < y < box["y"] + box["height"], "wheel-point-outside-original-window")
        for delta in [10] * 5 + [-12] * 8:
            original = self.command("tree.snapshot", format="full", limit=1)["nodes"]
            need(len(original) == 1 and original[0]["id"] == f"mac:{pid}:0"
                 and original[0]["role"] == "window" and original[0]["bounds"] == box, "wheel-owner-changed")
            self.command("pointer.scroll", x=x, y=y, dy=delta, settle="fast", settle_timeout_ms=1000)
            try:
                result = self.command("element.wait", selector=selector,
                                      state="actionable" if actionable else "visible", timeout_ms=650)
            except Exception as error:
                if (getattr(error, "status", None), getattr(error, "code", None)) not in {
                    (404, "element_not_found"), (408, "condition_timeout")
                }:
                    raise
                continue
            return self.original_node(name, result)
        return None

    def click(self, name, *, category=None, contains=False, region=None):
        for attempt in range(2):
            _, target = self.reveal(name, category=category, contains=contains, enabled=True,
                                    actionable=True, region=region)
            selector = self.selector(name, category=category, contains=contains, enabled=True)
            # UI Test Actions #5. A missing scope may return the whole tree.
            compact = self.command("tree.snapshot", format="compact", scope_selector={**selector, "id": target["id"]},
                                   visible_only=True, limit=1200, ref_all=True, force_refresh=True)
            matches = []
            for row in compact["nodes"]:
                label = row.get("label", "")
                matched = name in label if contains else name == label
                if row["id"] == target["id"] and row.get("pinned_ref") and matched:
                    matches.append(row)
            _, node = self.original_node(name, {**compact, "nodes": matches})
            try:
                self.command("element.click", ref=node["pinned_ref"], settle="fast",
                             settle_timeout_ms=2000, return_diff=True)
                return
            except Exception as error:
                status = (getattr(error, "status", None), getattr(error, "code", None))
                details = getattr(error, "details", None)
                if attempt:
                    raise
                if status == (422, "element_not_actionable") and details and details.get("reason") == "offscreen":
                    self.command("element.scroll_into_view", selector={**selector, "id": target["id"]}, max_scrolls=12)
                elif status != (409, "stale_snapshot"):
                    raise

    def edit(self, name, text, *, region=None):
        self.click(name, category="textfield", contains=True, region=region)
        self.command("batch", steps=[
            {"command": "keyboard.press", "params": {"keys": ["command", "a"]}},
            {"command": "text.insert", "params": {"text": text}},
        ])

    def keys(self, *keys):
        self.command("keyboard.press", keys=keys)

    def image(self, name):
        metadata = self.command("screenshot.capture", bind_snapshot=True, timeout_ms=4500)
        frame = self.client.fetch("/v2/screenshot/latest")
        need(frame.startswith(b"\x89PNG\r\n\x1a\n") and metadata["snapshot_id"] and
             hashlib.sha256(frame).hexdigest() == metadata["sha256"], "ui-screenshot-binding")
        path = self.evidence / f"{name}.png"
        path.write_bytes(frame)
        path.with_suffix(".json").write_text(json.dumps(metadata, sort_keys=True) + "\n")
        return path

    def snapshot(self, name):
        observation_format = "full" if name.endswith("-failure") else "compact"
        tree = self.command("tree.snapshot", format=observation_format, limit=160)
        (self.evidence / f"{name}-tree.json").write_text(json.dumps(tree, indent=2) + "\n")

    def local_network_decision(self, capabilities):
        def records(path):
            result = call("/usr/bin/swift", str(CONSOLE_OCR), str(path), timeout=45)
            return json.loads(result.stdout)

        def prompt(rows):
            return any("allow python to find devices" in row["text"].translate(
                str.maketrans("", "", "\"“”")).lower() for row in rows)

        evidence = dict(beforeApp=prompt(records(self.evidence / "before-app-launch.png")),
                        beforeDriver=prompt(records(self.evidence / "before-ui-driver.png")))
        rows = records(self.image("first-window"))
        evidence["afterDriver"] = prompt(rows)
        target = self.evidence / "local-network-decision.json"
        target.write_text(json.dumps(evidence, indent=2) + "\n")
        need(not evidence["beforeApp"], "unexpected-privacy-prompt-before-app")
        if not evidence["afterDriver"]:
            need(not evidence["beforeDriver"], "privacy-prompt-disappeared-without-a-decision")
            return

        def label(text):
            return [row for row in rows if row["text"].lower().replace("’", "'") == text]

        deny, allow = label("don't allow"), label("allow")
        need(len(deny) == len(allow) == 1, "exact-local-network-choice-labels")
        question = [row for row in rows if "find devices" in row["text"].lower()]
        need(len(question) == 1 and 0 < deny[0]["y"] - question[0]["y"] < 0.25 and
             abs(deny[0]["y"] - allow[0]["y"]) < 0.02 and 0 < allow[0]["x"] - deny[0]["x"] < 0.25,
             "exact-local-network-choice-geometry")
        screen = capabilities["screen"]
        self.command("pointer.click", x=round(deny[0]["x"] * screen["width"]),
                     y=round(deny[0]["y"] * screen["height"]))
        time.sleep(1)
        evidence["denied"] = not prompt(records(self.image("after-local-network-denial")))
        target.write_text(json.dumps(evidence, indent=2) + "\n")
        need(evidence["denied"], "local-network-prompt-remained-after-denial")

    def page(self, title):
        self.click(title, category="button", region="Workspace navigation")
        heading = self.project_name if title == "Overview" and self.project_name else PAGE_HEADINGS[title]
        self.reveal(heading, category="heading")

    def pick(self, project, *, cancel=False):
        self.qualification_step = "picker-command"
        self.click("Choose another project" if self.project_name else "Choose project folder", category="button")
        self.qualification_step = "picker-native-sheet"
        self.node("Choose a mobile project folder", contains=True)
        if cancel:
            self.click("Cancel", category="button")
            self.node(self.project_name or PAGE_HEADINGS["Overview"], category="heading")
            return
        self.qualification_step = "picker-exact-folder-completion"
        self.keys("command", "shift", "g")
        pid = self.payload_pid()

        def navigation_field():
            nodes = self.command("tree.snapshot", limit=40)["nodes"]
            if not nodes or nodes[0]["id"] != f"mac:{pid}:0" or nodes[0]["role"] != "sheet":
                return None
            matching_caption = any(node["visible"] and ("Go to Folder" in node["name"] or
                                   "Go to Folder" in node["text"] or node["text"] == "Go to:") for node in nodes)
            edits = [node for node in nodes if node["role"] == "textfield" and node["enabled"] and node["visible"]]
            need(len(edits) <= 1, "ambiguous-goto-input")
            return (edits[0], nodes) if matching_caption and edits else None

        until(navigation_field, 10, "exact-go-to-folder-sheet")
        self.keys("command", "a")
        self.command("text.insert", text=str(project))

        def completed_path():
            observation = navigation_field()
            if observation is None:
                return None
            field, nodes = observation
            return field["text"] == str(project) and any(
                node["role"] == "statictext" and project.name in (node["name"], node["text"])
                for node in nodes)

        until(completed_path, 10, "native-folder-completion-did-not-match-fixture")
        self.keys("return")

        def original_picker():
            nodes = self.command("tree.snapshot", limit=1)["nodes"]
            return len(nodes) == 1 and nodes[0]["id"] == f"mac:{pid}:0" and nodes[0]["role"] == "sheet" and \
                nodes[0]["name"].lower() == "choose a mobile project folder"

        until(original_picker, 5, "original-project-picker-did-not-resume")
        self.qualification_step = "picker-affirmative-native-open"
        self.click("Open", category="button")
        self.qualification_step = "picker-original-window-after-open"
        def project_window():
            nodes = self.command("tree.snapshot", format="full", limit=1, force_refresh=True)["nodes"]
            return (len(nodes) == 1 and nodes[0]["id"] == f"mac:{pid}:0"
                    and nodes[0]["role"] == "window" and nodes[0]["name"] == "Mobile Release Kit")
        until(project_window, 15, "native-picker-did-not-return-to-original-window")
        self.qualification_step = "picker-app-selected-project"
        choose_again = {"label": "Choose another project", "role": "button"}
        arrived = self.command("element.wait", selector=choose_again, state="present", timeout_ms=16000)
        self.original_node("selected workspace", arrived)
        self.qualification_step = "picker-exact-selected-project-heading"
        heading_selector = {"label": project.name, "role": "heading"}
        heading = self.command("element.wait", selector=heading_selector, state="present", timeout_ms=16000)
        self.original_node("exact selected fixture heading", heading)
        self.project_name = project.name
        self.qualification_step = "picker-native-path-and-original-heading-bound"

    def record_session(self, name, exercise):
        self.command("recording.start", duration_seconds=25)
        try:
            # Give the action's 2 fps recorder time for a frame before the
            # first serialized AX command holds its capture lock.
            time.sleep(1)
            exercise()
        except Exception:
            try:
                self.save_recording(name)
            except Exception:
                pass
            raise
        self.save_recording(name)

    def save_recording(self, name):
        self.command("recording.stop")
        frame = self.client.fetch("/v2/recording")
        need(frame.startswith((b"GIF87a", b"GIF89a")), "ui-recording-gif")
        (self.evidence / f"{name}.gif").write_bytes(frame)

    def payload_pid(self):
        active = call("/usr/bin/pgrep", "-f", PAYLOAD_PATTERN).stdout.splitlines()
        need(len(active) == 1, "exact-original-payload")
        return int(active[0])

    def reopened_payload_pid(self, prior_pid):
        reply = call("/usr/bin/pgrep", "-f", PAYLOAD_PATTERN, check=False)
        need(reply.returncode in (0, 1), "reopened-payload-process-observation")
        if reply.returncode == 1:
            return None
        pids = reply.stdout.splitlines()
        need(len(pids) == 1, "ambiguous-reopened-payload")
        pid = int(pids[0])
        return pid if pid != prior_pid else None

    def resize(self, width, height):
        pid = self.payload_pid()

        def window():
            nodes = self.command("tree.snapshot", limit=1)["nodes"]
            need(len(nodes) == 1 and nodes[0]["id"] == f"mac:{pid}:0" and nodes[0]["role"] == "window" and
                 nodes[0]["name"] == "Mobile Release Kit", "exact-focused-payload-window")
            rows = [row for row in self.command("windows.list")["windows"]
                    if row["process_id"] == pid and row["title"] == nodes[0]["name"] and row["bounds"] == nodes[0]["bounds"]]
            need(len(rows) == 1 and rows[0]["bounds"] is not None, "exact-original-window")
            return rows[0]

        original = window()
        self.command("windows.move_resize", id=original["id"], width=width, height=height, x=20, y=55)

        def resized_bounds():
            observed = window()["bounds"]
            if abs(observed["width"] - width) <= 1 and abs(observed["height"] - height) <= 1:
                return observed
            return None

        return until(resized_bounds, 3, "observed-window-size")


def open_session(work, action, *, previous=None, token_name="token"):
    def new_connection():
        found = [path for path in Path(os.environ["RUNNER_TEMP"]).glob("ui-session-*/connection.json")
                 if str(path) not in previous]
        need(len(found) <= 1, "unique-ui-session")
        return found[0] if found else None

    if previous is None:
        previous = set(json.loads((work / "previous-sessions.json").read_bytes()))
    path = until(new_connection, 260, "ui-action-never-ready")
    revision = call("/usr/bin/git", "-C", str(action), "rev-parse", "HEAD").stdout.decode().strip()
    need(revision == "b26ae05859d24b771ccc52aaaa2c38e434bc3870", "unexpected-ui-test-actions-client")
    spec = importlib.util.spec_from_file_location("pinned_ui_client", action / "agent.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    connection = json.loads(path.read_bytes())
    need(connection["transport"] == "local" and connection["target"] == "macos", "loopback-only-session")
    need(re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", connection["url"]), "loopback-only-origin")
    return path, module.Client(connection, work / token_name)


def observe(work, action, media, suite):
    evidence = work / "evidence"
    manifest = json.loads((media / "RELEASE-MANIFEST.json").read_bytes())
    results = dict(sourceCommit=manifest["sourceCommit"], sourceTree=manifest["sourceTree"],
                   buildRun=manifest["buildRun"], carrierRun=manifest["carrierRun"],
                   manifestSha256=file_hash(media / "RELEASE-MANIFEST.json"),
                   packageSha256=manifest["packages"]["Install.pkg"]["sha256"],
                   removeSha256=manifest["packages"]["Remove.pkg"]["sha256"], suite=suite, scenarios={})
    scenarios = results["scenarios"]
    (evidence / "RESULT.json").write_text(json.dumps(results, indent=2) + "\n")
    connection, client = open_session(work, action)
    results["uiTestActionsRevision"] = "b26ae05859d24b771ccc52aaaa2c38e434bc3870"
    capabilities = json.loads(client.fetch("/v2/capabilities"))
    ui = UI(client, evidence, capabilities["screen"])
    project = work / "MRK Verification Android"
    original = {path.relative_to(project): file_hash(path) for path in project.rglob("*")
                if path.is_file() and ".git" not in path.relative_to(project).parts}

    def save():
        tmp = evidence / "RESULT.next"
        tmp.write_text(json.dumps(results, indent=2) + "\n")
        tmp.replace(evidence / "RESULT.json")

    def scenario(name, exercise):
        ui.qualification_step = "scenario-entry"
        try:
            exercise()
            scenarios[name] = dict(status="Passed")
        except Blocked as error:
            scenarios[name] = dict(status="Blocked", reason=str(error))
        except Exception as error:
            scenarios[name] = dict(status="Failed", reason=f"{type(error).__name__}: {error}"[:180])
            try:
                ui.image(name + "-failure")
            except Exception:
                pass
            try:
                ui.snapshot(name + "-failure")
            except Exception:
                pass
        finally:
            scenarios[name]["checkpoint"] = ui.qualification_step
            results["desktopWheelRecoveries"] = min(99, getattr(ui, "wheel_recoveries", 0))
            save()
        return scenarios[name]["status"] == "Passed"

    def start_observation():
        results["commands"] = sorted(capabilities["commands"])
        if not {"element.wait", "element.click", "tree.snapshot"} <= set(capabilities["commands"]):
            raise Blocked("macOS Accessibility is unavailable to the action on this runner")
        ui.local_network_decision(capabilities)
        results["macosAccessibility"] = ui.attach_original_window()
        ui.snapshot("first-window")

    def startup():
        ui.page("Build tools")
        ui.click("Advanced · app connection details", contains=True)
        ui.node("Bundled runtime", category="heading")
        need(call(str(CLI), "status", "--json", check=False).returncode == 3, "initial-cli-denial")

    def cancel_picker():
        ui.page("Overview")
        ui.pick(project, cancel=True)
        need(all(file_hash(project / name) == digest for name, digest in original.items()),
             "cancelled-project-picker-changed-fixture")

    def select_project(*, check_version=False):
        ui.page("Overview")
        ui.pick(project)
        need(all(file_hash(project / name) == digest for name, digest in original.items()), "project-originals")

    def metadata_journey():
        def title():
            return ui.node("App title", category="textarea")[1]["text"]

        def edit_title(text):
            ui.click("App title", category="textarea")
            ui.keys("command", "a")
            ui.command("text.insert", text=text)
            need(title() == text, "exact-metadata-title-draft")

        initial = (project / METADATA_TITLE).read_text()
        replacement = "Fixture public UI title"
        ui.page("Store listing")
        ui.click("Load text", category="button")
        ui.snapshot("metadata-editor-loaded")
        need(title() == initial, "original-public-text-readback")
        edit_title("x" * 31)
        ui.click("Check text", category="button")
        ui.node("Needs changes", category="statictext")
        need(not ui.node("Review changes", category="button")[1]["enabled"], "over-limit-title-can-be-reviewed")
        need(file_hash(project / METADATA_TITLE) == original[METADATA_TITLE], "invalid-edit-changed-file")
        edit_title(replacement)
        ui.click("Check text", category="button")
        ui.node("Text looks good", category="statictext")
        ui.click("Review changes", category="button")
        ui.click("Save text…", category="button")
        ui.node("Save your Store text?", category="heading")
        ui.click("Keep reviewing", category="button")
        need(file_hash(project / METADATA_TITLE) == original[METADATA_TITLE], "cancelled-text-save-changed-file")
        ui.click("Save text…", category="button")
        ui.click("I reviewed the changes.", category="checkbox")
        ui.click("Save text", category="button")
        ui.node("Text saved", category="heading")
        need((project / METADATA_TITLE).read_bytes() == replacement.encode()
             and all(file_hash(project / name) == digest for name, digest in original.items() if name != METADATA_TITLE),
             "metadata-save-edited-unrelated-bytes")
        ui.click("Refresh text", category="button")
        need(title() == replacement, "saved-public-text-readback")

    def permission_lifecycle():
        ui.page("Project settings")
        ui.click("Advanced · CLI / AI access", contains=True)
        ui.click("Check access", category="button")
        ui.click("Allow selected project for 1 hour", category="button")
        ui.node("1 project was allowed at last check", category="statictext", contains=True)
        need(call(str(CLI), "status", "--json", check=False).returncode == 0, "cli-native-grant")
        projects = json.loads(call(str(CLI), "projects", "--json").stdout)
        response = projects["response"]
        need(response["kind"] == "projects" and len(response["value"]) == 1
             and response["value"][0]["registeredInCurrentHost"] is True, "cli-project-readback")
        ui.click("Turn off access", category="button")
        ui.node("Off at last check", category="statictext", contains=True)
        need(call(str(CLI), "status", "--json", check=False).returncode == 4, "cli-native-revocation")

    def release_initialization():
        sys.path.insert(0, str((Path("src")).resolve()))
        from mobile_release.initialization_targets import prepare_input
        from mobile_release.config_payloads import prepare_edit_ignore

        ui.page("Overview")
        results.setdefault("diagnosticStages", []).append("initialization-open-panel")
        save()
        ui.click("Advanced: prepare release files together",category="disclosuretriangle",contains=True)
        zone = "Project initialization"
        repo = "Apdelrahman1911/mobile-release-kit"
        pin = "7e2b0eaa4e320f72a82468c84d4c61e322dbe7fc"
        facts = results["releaseInitialization"] = {}
        config = project / "release/mobile-release.json"
        sentinel = project / "public/store/android/en-US/title.txt"
        need(project.is_relative_to(work) and not project.is_symlink() and
             config.is_file() and not sentinel.exists() and not (project / ".github").exists(),
             "only-disposable-clean-initialization-fixture")
        results.setdefault("diagnosticStages", []).append("initialization-read-fixture")
        save()
        draft = json.loads(config.read_bytes())
        expected = prepare_input(draft,repo,pin)
        target = {Path(path): (prepare_edit_ignore((project / ".gitignore").read_bytes())[0] if i == 1
                               else expected.desired(i)) for i,path in enumerate(expected.paths)}
        # Keep the normally loaded draft, but stage the original fixture file
        # outside its root so that initialization can create its saved copy.
        config.rename(work / "baseline-config-preserved.json")
        sentinel.parent.mkdir(parents=True)
        sentinel.write_bytes(b"Previously prepared disposable Store title.\n")
        target[sentinel.relative_to(project)] = sentinel.read_bytes()
        sentinel_identity = sentinel.stat().st_ino

        def source_state():
            return {p.relative_to(project): (file_hash(p),p.stat().st_ino) for p in project.rglob("*")
                    if p.is_file() and ".git" not in p.relative_to(project).parts}

        baseline = source_state()
        start, confirm = "Review initialization", "Initialize project"
        check = "Check status"
        consent = "I reviewed the complete plan above and confirm these local file creations and ignore additions."
        refused = "Existing targets differ — nothing overwritten"

        def read_region():
            tree = ui.command("tree.snapshot", limit=800)
            groups = [r["id"] + "." for r in tree["nodes"] if r["role"]=="group" and r["name"]==zone and r["visible"]]
            need(len(groups)==1, "original-initialization-region")
            return [r for r in tree["nodes"] if r["id"].startswith(groups[0]) and r["visible"]]

        def enabled(label):
            return any(r["role"]=="button" and r["name"]==label and r["enabled"] for r in read_region())

        def run_state(predicate, stage, timeout=55):
            next_read = time.monotonic()+3
            def observe():
                nonlocal next_read
                nodes = read_region()
                if predicate(nodes):
                    return True
                if time.monotonic()>=next_read and any(r["role"]=="button" and r["name"]==check and r["enabled"] for r in nodes):
                    ui.click(check,category="button",region=zone)
                    next_read = time.monotonic()+5
                return False
            until(observe,timeout,"initialization-" + stage)

        def seen(nodes, label):
            return any((label in r["name"] or label in r["text"]) for r in nodes if r["role"] in {"heading","statictext"})

        def begin():
            until(lambda: enabled(start),22,"initialization-review-precondition")
            ui.click(start,category="button",region=zone)

        def review(*, full_inventory=True):
            run_state(lambda rows: seen(rows,"Complete local file plan") and
                      any(r["role"]=="button" and r["name"]==confirm for r in rows),"exact-preview")
            # WebKit can separately name a cell and provide its code value.
            # Retain the exact relative path, regardless of which of those
            # two accessibility fields contains it.
            labels = {value.strip() for row in read_region() for value in (row["name"], row["text"])}
            def path_present(path):
                exact = re.compile(r"(?<![\w/.-])" + re.escape(path) + r"(?![\w/.-])")
                return any(exact.search(value) for value in labels)

            missing = [str(path) for path in sorted(target) if not path_present(str(path))]
            for path in missing.copy() if full_inventory else ():
                try:
                    _, node = ui.reveal(path, category="statictext", region=zone)
                except (AssertionError, TimeoutError):
                    continue
                if path in (node["name"], node["text"]):
                    missing.remove(path)
            facts["latestPlanMissingRelativePaths"] = missing
            facts["latestPlanApplyDisabledBeforeConsent"] = not enabled(confirm)
            save()
            if full_inventory:
                need(not missing, "missing-reviewed-inventory-or-unapproved-apply")
            need(facts["latestPlanApplyDisabledBeforeConsent"], "initialization-unapproved-apply-enabled")

        def apply_and_read(label):
            ui.click(consent,category="checkbox",region=zone)
            ui.click(confirm,category="button",region=zone)
            run_state(lambda rows: seen(rows,label),"confirmed-result")

        results.setdefault("diagnosticStages", []).append("initialization-enter-toolkit")
        save()
        ui.edit("Toolkit repository (owner/repo)",repo,region=zone)
        ui.edit("Full toolkit commit (40 hexadecimal characters)",pin,region=zone)
        need(ui.node("Full toolkit commit (40 hexadecimal characters)",category="textfield",contains=True,region=zone)[1]["text"]==pin,
             "exact-full-toolkit-pin-entry")
        begin()
        review(full_inventory=False)
        results.setdefault("diagnosticStages", []).append("initialization-review-ready")
        save()
        need(source_state()==baseline,"review-alone-wrote-files")
        ui.click("Cancel review",category="button",region=zone)
        run_state(lambda rows: enabled(start) and not enabled(confirm),"cancelled-original-review")
        need(source_state()==baseline,"cancelled-initialization-wrote-files")
        facts["reviewCancellationKeptOriginalFiles"] = True
        save()
        results.setdefault("diagnosticStages", []).append("initialization-short-pin-refusal")
        save()
        ui.edit("Full toolkit commit (40 hexadecimal characters)",pin[:7],region=zone)
        begin()
        def invalid_pin_observed(rows):
            return ((seen(rows,"This attempt did not confirm initialization") and seen(rows,"Native finality: settled"))
                    or (enabled(start) and not enabled(confirm)
                        and any(seen(rows,label) for label in ("invalid","not be confirmed","not available"))))
        try:
            run_state(invalid_pin_observed,"invalid-pin-terminal")
        except AssertionError:
            visible = read_region()
            known = {"Native finality: settled", "Native finality: unknown",
                "This attempt did not confirm initialization", "preview", "invalid", "Review initialization",
                "Existing targets differ", "Initialization confirmed", "Operation: initialize; opening",
                "Operation: initialize; editing", "Operation: initialize; preparing", "Operation: initialize; final",
                "Native reason: protocol_error", "Native reason: runtime_unavailable",
                "The original initialization status is unavailable or invalid", "Ownership is unverified"}
            facts["invalidPinStatusMarkers"] = sorted(key for key in known if seen(visible,key))
            facts["invalidPinOriginalFilesUnchangedAtTimeout"] = source_state() == baseline
            save()
            raise
        need(not enabled(confirm) and source_state()==baseline,"invalid-pin-mutated-fixture")
        facts["shortPinRefusedBeforeAnyWrite"] = True
        save()
        run_state(lambda rows: enabled(start) and not enabled(confirm), "short-pin-settlement")
        ui.edit("Full toolkit commit (40 hexadecimal characters)", pin, region=zone)
        begin()
        review()
        results.setdefault("diagnosticStages", []).append("initialization-confirm-reviewed-plan")
        save()
        apply_and_read("Initialization confirmed.")
        result = source_state()
        need(set(result)==set(baseline)|set(target) and all((project / path).read_bytes()==data for path,data in target.items())
             and all(result[path]==value for path,value in baseline.items() if path not in target)
             and sentinel.stat().st_ino==sentinel_identity, "created-files-did-not-match-reviewed-exact-bytes")
        facts["exactConfigCallersMetadataAndIgnoreReadback"] = {str(path):result[path][0] for path in sorted(target)}
        save()
        begin()
        review()
        results.setdefault("diagnosticStages", []).append("initialization-confirm-noop")
        save()
        apply_and_read("All target files already matched and were preserved.")
        need(source_state()==result,"no-op-replaced-file-bytes-or-inode")
        facts["noOpKeepsAllFileIdentities"] = True
        save()
        caller = next(path for path in target if path.as_posix().startswith(".github/workflows/"))
        with (project / caller).open("ab") as stream:
            stream.write(b"\n# Preserved disposable customization.\n")
        results.setdefault("diagnosticStages", []).append("initialization-customized-file-refusal")
        save()
        customized = source_state()
        begin()
        run_state(lambda rows: seen(rows,refused),"existing-customized-caller-conflict")
        need(not enabled(confirm) and source_state()==customized,"conflict-overwrote-untouched-or-customized-file")
        facts["customizedCallerRefusedWithoutChanges"] = True
        save()
        run_state(lambda rows: enabled(start) and not enabled(confirm), "refused-original-settlement")

    def git_nodes(region, name, role, *, enabled=False):
        tree = ui.command("tree.snapshot", limit=800)
        containers = [row for row in tree["nodes"] if row["role"] == "group" and row["name"] == region and row["visible"]]
        need(len(containers) <= 1, "ambiguous-git-original-region-" + region)
        if not containers:
            return []
        prefix = containers[0]["id"] + "."
        return [row for row in tree["nodes"] if row["id"].startswith(prefix) and row["role"] == role
                and row["visible"] and name in (row["name"], row["text"]) and (not enabled or row["enabled"])]

    def git_has(name, role, region, *, enabled=False):
        return len(git_nodes(region, name, role, enabled=enabled)) == 1

    def wait_for_git_original(title, region, *, read=False, outcome=None):
        status = "Local Git read status" if read else "Local Git action status"
        check = "Check read" if read else "Check action"
        refused = ("Local Git read did not complete", "Local Git read needs attention") if read else (
            "Git action did not complete", "Git action needs attention", "Git recovery is needed")
        next_check = time.monotonic() + 3

        def observe():
            nonlocal next_check
            if git_has(title, "heading", region) and (outcome is None or outcome()):
                return True
            if any(git_has(label, "heading", status) for label in refused):
                raise AssertionError("original-git-operation-refused-" + title)
            if not read and time.monotonic() >= next_check and git_has(check, "button", status, enabled=True):
                ui.click(check, category="button", region=status)
                next_check = time.monotonic() + 4
            return False

        until(observe, 60, "original-git-result-" + title)

    def git_branches():
        fact = results["gitBranches"] = {}
        action_status = "Local Git action status"
        read_status = "Local Git read status"
        group = "Local Git changes"
        start_branch = b"refs/heads/main"
        alternate = "mrk-switch-fixture"
        created = "mrk-created-fixture"
        renamed = "mrk-renamed-fixture"
        readme = project / "README.md"
        main_bytes = readme.read_bytes()
        alternate_bytes = main_bytes + b"\nReviewed alternate fixture content.\n"

        def git(*args):
            return call("/usr/bin/env", "GIT_OPTIONAL_LOCKS=0", "/usr/bin/git", "-C", str(project), *args).stdout.rstrip(b"\n")

        def file_map():
            return {p.relative_to(project): file_hash(p) for p in project.rglob("*")
                    if p.is_file() and ".git" not in p.relative_to(project).parts}

        def refs():
            return {ref.encode(): oid.encode() for ref, oid in
                    (row.split(" ", 1) for row in git("for-each-ref", "--format=%(refname) %(objectname)").decode().splitlines())}

        def branch_ref(name):
            return ("refs/heads/" + name).encode()

        def runnable(label, region):
            if label == "Read local branches":
                until(lambda: ui.node(label, category="button")[1]["enabled"], 22, "git-original-branches-admission")
            else:
                until(lambda: git_has(label, "button", region, enabled=True), 15, "git-action-admission-" + label)

        def refresh(branch_name):
            if git_has("Check local Git access", "button", read_status, enabled=True):
                ui.click("Check local Git access", category="button", region=read_status)
            runnable("Refresh changes", "Local Git changes")
            ui.click("Refresh changes", category="button", region="Local Git changes")
            wait_for_git_original("Local Git read finished", read_status, read=True)
            runnable("Read local branches", group)
            ui.click("Read local branches", category="button")
            wait_for_git_original("Local Git read finished", read_status, read=True,
                                  outcome=lambda: bool(git_nodes(group, branch_name, "statictext")))
            runnable("Check local Git actions", action_status)
            ui.click("Check local Git actions", category="button", region=action_status)

        def field(label, value, region):
            ui.click(label, category="textfield", region=region)
            ui.keys("command", "a")
            ui.command("text.insert", text=value)

        def native_control(operation, group, label, expected):
            helper = Path(__file__).with_name("git-original-controls.swift")
            notice = call("/usr/bin/swift", str(helper), str(ui.payload_pid()), operation, group, label,
                          timeout=32).stdout.decode("ascii").strip()
            need(notice in {"admission", "window", "group", "control", "unknown-enabled", "enabled-before-consent",
                            "disabled-before-consent", "disabled", "not-unchecked", "refused", "pressed",
                            "checked", "not-checked", "pointer-geometry", "pointer-hit", "clicked-exact", "target-observed", "target-unconfirmed"},
                 "unknown-git-native-control")
            fact.setdefault("nativeControls", {})[operation] = notice
            save()
            need(notice == expected, "git-native-" + operation + "-did-not-confirm")

        def apply(review, heading, action, consent, outcome):
            next_status = time.monotonic() + 2
            markers = set()
            def observe_review():
                nonlocal next_status
                rows = ui.command("tree.snapshot", limit=800)["nodes"]
                labels = {value for row in rows if row["visible"] for value in (row["name"], row["text"])}
                markers.update(labels & {"Review before changing Git", "Git action needs attention",
                    "Git recovery is needed", "Git action did not complete", "Git action is still running"})
                if time.monotonic() >= next_status and git_has("Check action", "button", action_status, enabled=True):
                    ui.click("Check action", category="button", region=action_status)
                    next_status = time.monotonic() + 4
                    return False
                need(not markers & {"Git action needs attention", "Git recovery is needed", "Git action did not complete"},
                     "git-native-refusal-before-branch-review")
                sections = [row["id"] + "." for row in rows if row["role"] == "group"
                            and row["name"] == review and row["visible"]]
                need(len(sections) <= 1, "git-review-ambiguous")
                if not sections:
                    return False
                original_headings = [row for row in rows if row["role"] == "heading"
                                     and row["id"].startswith(sections[0])]
                # WebKit can flatten its bdi children. Check the same target
                # separately in the exact original review's heading subtree.
                target = {"create": created, "rename": renamed, "switch": alternate}[branch_case]
                for item in original_headings:
                    descendants = [row["text"] or row["name"] for row in rows
                                   if row["role"] == "statictext" and row["id"].startswith(item["id"] + ".")]
                    variants = {item["text"], item["name"], " ".join(" ".join(descendants).split())}
                    if heading in variants or any(target in value.split() for value in variants):
                        return True
                return False

            try:
                if branch_case == "create":
                    def exact_review_group_visible():
                        return any(row["role"] == "group" and row["name"] == review and row["visible"]
                                   for row in ui.command("tree.snapshot", limit=800)["nodes"])
                    until(exact_review_group_visible, 42, "git-original-create-group-missing")
                    native_control("target", review, created, "target-observed")
                else:
                    until(observe_review, 42, "git-reviewed-original-heading-missing")
            except AssertionError:
                markers = {"Review before changing Git", "Git action needs attention", "Git recovery is needed",
                           "Waiting for the original Git request", "Git action is still running", "Git action did not complete",
                           "Git check finished", "Load the current repository state", "Stop original action"}
                rows = ui.command("tree.snapshot", limit=800)["nodes"]
                fact["nativeReviewStatusMarkers"] = sorted(markers & {
                    value for row in rows if row["visible"] for value in (row["name"], row["text"])
                })
                known_help = {'invalid-input': 'Check the selected files and commit details, then make a new review.', 'not-repository': 'This project is not a supported Git working folder.', 'unsupported-repository': 'This repository setup is not supported by these safe Git actions. Use your Git client instead.', 'unsupported-path': 'One selected entry is unsupported. Links, nested repositories and submodules need your Git client.', 'unsupported-filter': 'This repository uses a Git filter. MRK will not run it or bypass its requirements.', 'required-hooks': 'This repository requires Git hooks. Use your Git client; MRK will not bypass them.', 'required-signing': 'This repository requires signed commits. Use your configured Git client to commit.', 'conflicts': 'Resolve Git conflicts in your editor or Git client, then refresh.', 'nothing-staged': 'Stage the files you want to commit first.', 'sensitive-content': 'Potential credential content was withheld. Review it privately; do not paste it here.', 'stale-observation': 'The repository changed. Refresh and make a new review; your commit draft is kept.', 'locked': 'Another Git operation holds the repository. Wait for it; do not delete its lock files.', 'authorization': 'The original project session no longer permits this action. Reopen it through the application.', 'deadline': 'The bounded Git operation reached its time limit. Check its original status before continuing.', 'limit': 'This action exceeds a safe size limit. Select fewer files or use your Git client.', 'command-failed': 'Git did not complete this action. No raw command output is displayed.', 'response-invalid': 'The original response could not be verified. Keep its state; do not repeat the action.', 'recovery-required': 'The operation needs recovery. Keep its original state; do not retry or remove locks.', 'unknown': 'The original outcome or cleanup is unknown. Keep its state; a refresh cannot authorize another write.', 'already-used': 'This review has already been submitted. Check its original outcome instead of sending it again.', 'operation-in-progress': 'A merge, rebase or similar Git operation is in progress. Finish it in your Git client, then refresh.', 'branch-exists': 'That branch name or a conflicting name already exists. Nothing is overwritten; choose another name and read local branches again.', 'branch-parent-missing': 'Use a top-level branch name or a namespace already created by your Git client. This action will not create missing reference or log folders.', 'branch-identity-required': 'Set a repository-local user.name and user.email with your Git client, then refresh and review again. The app will not invent an identity or disable the branch log.', 'unborn-head': 'Create the first local commit before creating another branch.', 'switch-dirty': 'Commit or otherwise preserve your local changes in your Git client first. This switch never discards, stashes, stages or overwrites untracked or ignored files.', 'switch-layout': 'This switch supports a clean regular checkout with the same file names and modes on both branches, at most 8 content changes, and ordinary file ownership. Use your Git client for other layouts; do not change ownership just to bypass this check.', 'switch-target': 'Start from an attached local branch with a commit. The target must exist, differ from the current branch and match the current list. Refresh changes and local branches before a new review; use your Git client for detached or empty checkouts.', 'switch-conversion': 'This repository needs an unsupported checkout conversion, filter or LFS step. Use your Git client; the app will not execute it or silently bypass its policy.', 'switch-identity-required': 'Set a repository-local user.name and user.email in your Git client, then refresh and review again. The app will not invent an identity or disable required logging.', 'switch-log-limit': 'The existing branch log exceeds this bounded switch. Use your Git client; the app will not truncate the log.', 'switch-file-mode': 'The current file-creation mode is unsupported. No checkout was started. Use your Git client; the app will not change the process mask or rewrite file permissions.', 'rename-layout': 'This rename supports a regular checkout on an attached branch with a commit and a small existing index. Use your Git client for other layouts; no reset or permission changes are attempted.', 'rename-target': 'Use a different, unused name in the same branch folder (for example feature/old → feature/new). Refresh changes and branches first. Existing or case-conflicting names are never replaced.', 'rename-config': 'The local branch settings are ambiguous or outside this bounded editor. Use your Git client. The app will not discard upstream settings, comments or unrelated configuration.', 'rename-log': 'The existing branch logs cannot be preserved by this bounded rename. Use your Git client; the app will not truncate or rebuild them.', 'rename-log-missing': 'The branch and HEAD logs do not match the repository’s logging policy. Use your Git client; the app will not assume a missing log is safe to replace.', 'rename-identity-required': 'Set repository-local user.name and user.email in your Git client, then refresh and review again. The app will not invent a name for the rename log.', 'rename-packed': 'The selected branch has a packed reference as well as a loose reference. Rename it in your Git client; the app will not rewrite packed references.', 'git-already-present': 'This folder already has Git metadata or is inside another repository. Refresh local changes or use your Git client; initialization never replaces an existing repository.', 'git-init-layout': 'This folder layout cannot be initialized safely here. Use your Git client for nested repositories, worktrees, submodules or unusual metadata. Your project files are not rewritten.', 'git-init-candidate': 'The new Git metadata did not match this bounded setup. Keep the original task and any retained metadata; do not delete folders or repeat an unconfirmed initialization.', 'ff-target': 'This update needs a current local branch and its configured, already-fetched tracking tip. It never fetches or selects another remote.', 'ff-not-descendant': 'The cached tip is not a complete, strictly ahead history within this check. Nothing is merged, rebased, reset or forced; use your Git client.', 'ff-layout': 'This bounded update requires a clean regular checkout, loose branch and tracking refs, existing log folders, the same file names and modes, and at most 8 changed files. Use your Git client for other layouts.', 'ff-log-limit': 'A required Git log exceeds this bounded update. The app will not truncate it; use your Git client.', 'fetch-remote': 'This remote must point directly to the selected GitHub repository with an ordinary HTTPS fetch mapping. Use your Git client for other remote settings; nothing is rewritten here.', 'fetch-layout': 'This checkout or its Git policy is outside the bounded Fetch support. Use your Git client; the app does not bypass hooks, filters, LFS or repository policy.', 'fetch-identity-required': 'Configure this repository’s Git user name and email in your Git client, then refresh and review again. Fetch preserves its required reference logging.', 'fetch-ref-parent': 'The required remote-tracking or log folder is missing or conflicts. Use your Git client for the initial fetch or layout repair; do not remove locks or change permissions to bypass this check.', 'fetch-output': 'The fetched output could not be verified. Keep the original task and any retained files; do not repeat it to dismiss this warning.', 'fetch-object-limit': 'This fetch exceeds the supported object or staging limits. Use your Git client after the original task has settled.', 'fetch-target-changed': 'The selected branch or local references changed. Keep the original result, then explicitly refresh and review again only after it settles.', 'fetch-up-to-date': 'This tracking copy matched the observed GitHub commit. Close this review; it does not check future remote changes.', 'unsupported-protocol': 'This server response is outside the supported Git protocol. No alternate transport or account is tried automatically.', 'target-changed': 'The account, repository or branch changed. A new explicit review is needed after the original task finishes.', 'network-unavailable': 'The GitHub request could not finish. Check the original task; a network error is not proof that no local changes occurred.', 'tls-failed': 'The protected connection could not be verified. The app will not disable TLS checks or try an unverified connection.', 'unauthorized': 'The connected account could not authenticate this request. Check the original task, then reconnect explicitly if needed.', 'forbidden': 'The connected account lacks access for this request. Check repository access; the app will not switch accounts automatically.', 'not-found-or-inaccessible': 'The repository or branch could not be found with this account, or access is restricted. This does not prove it is absent.', 'rate-limited': 'GitHub limited the request. Preserve the original task; no automatic retry is scheduled.', 'expired': 'The original connection or review expired. Close an unused review and create a new one explicitly; never repeat an uncertain fetch.', 'cancelled': 'Stopping was requested. Wait for the original task and all cleanup to settle; cancellation alone is not completion.', 'cleanup-unknown': 'Original cleanup is unconfirmed. Keep the app and files and use the original status and Stop controls; do not retry or delete retained files.', 'push-upstream': 'This first Push supports an existing configured upstream in the selected GitHub repository. Set up a new branch or remote in your Git client; MRK does not rewrite those settings.', 'push-history': 'The cached upstream must be strictly behind this branch, with 1–64 outgoing commits and complete history. Fetch and review first if it is behind, diverged or uncertain; no reset or force is offered.', 'push-policy': 'This checkout or Git policy is outside bounded Push support. MRK does not bypass repository hooks, signing, LFS, submodules or transport policy.', 'push-output': 'The original push output could not be verified. Preserve the task and files; do not repeat Push to dismiss the warning.', 'push-target-changed': 'The branch, account or remote tip changed. Preserve the original result, then explicitly refresh and review only after it settles.', 'push-remote-refused': 'The server did not accept this ordinary update. Check the original result and repository policy; MRK will not force or retry the push.', 'remote-rejected': 'The server rejected the update. No force-push, alternate ref or automatic retry is attempted.', 'upstream-config': 'This local Git configuration is outside the supported safe setup. Review it manually; nothing is overwritten.', 'upstream-conflict': 'Existing remote, branch mapping or identity conflicts with this choice. Keep it and review it manually.', 'upstream-identity-required': 'Supply both repository-local name and email only if both are missing. Existing valid identity is preserved.', 'upstream-layout': 'Use an attached, already committed local branch and supported protected Git directories.', 'upstream-unchanged': 'This exact upstream and its local parent directories are already configured. Close the review; no Apply is needed.', 'upstream-parent-changed': 'A reviewed local directory changed. Keep the original operation and files; do not retry an uncertain change.'}
                groups = [row["id"] + "." for row in rows if row["name"] == action_status]
                if len(groups) == 1:
                    text = {" ".join(value.split()) for row in rows if row["id"].startswith(groups[0])
                            for value in (row["name"], row["text"]) if isinstance(value, str)}
                    fact["nativeRefusalReasons"] = sorted(reason for reason, label in known_help.items()
                                                           if label in text)
                fact["exactReviewSectionObserved"] = any(row["role"] == "group" and row["name"] == review
                                                        for row in rows if row["visible"])
                try:
                    ui.click("Action details", category="disclosuretriangle", region=action_status)
                    detail = ui.command("tree.snapshot", limit=800)["nodes"]
                    fact["nativeActionOutcomes"] = sorted({match[1] for row in detail if row["visible"]
                        for value in (row["name"], row["text"])
                        for match in re.finditer(r"Native outcome: ([a-z-]{1,40})\.", value)})
                except (AssertionError, TimeoutError, ClientError):
                    fact["nativeActionOutcomes"] = []
                fact["refusalKeptOriginalRefsAndContents"] = (
                    refs() == original_refs and git("symbolic-ref", "HEAD") == start_branch
                    and file_map() == original_files and git("status", "--porcelain=v1") == b"")
                save()
                raise
            results["diagnosticStages"].append("git-original-review-visible")
            save()
            ui.command("element.assert", selector=ui.selector(action, category="button", region=review), state="disabled")
            fact.setdefault("nativeControls", {})["proof"] = "disabled-before-consent"
            ui.click(consent, category="checkbox", region=review)
            ui.command("element.assert", selector=ui.selector(action, category="button", region=review), state="enabled")
            fact["nativeControls"]["consent"] = "apply-enabled-after-explicit-consent"
            ui.click(action, category="button", region=review)
            fact["nativeControls"]["apply"] = "submitted"
            save()
            results["diagnosticStages"].append("git-original-confirmation-submitted")
            save()
            try:
                wait_for_git_original(outcome, action_status, outcome=None)
                fact["nativeOriginalTerminalSeen"] = True
            finally:
                current_refs, current_files = refs(), file_map()
                current_head = git("symbolic-ref", "HEAD")
                fact["recordedOriginalAfterApply"] = {
                    "headStayedMain": current_head == start_branch,
                    "headMatchesTarget": current_head == branch_ref(alternate if branch_case == "switch" else renamed),
                    "expectedCreateRef": current_refs == original_refs | {branch_ref(created): original_head},
                    "expectedRenameRefs": current_refs == {branch_ref(renamed): original_head, branch_ref(alternate): target_head},
                    "originalRefsPreserved": current_refs == original_refs,
                    "allSourceFilesPreserved": current_files == original_files,
                    "selectedReadmeMatchesTarget": readme.read_bytes() == alternate_bytes,
                    "originalIndexPreserved": file_hash(index) == original_index,
                    "workingTreeClean": git("status","--porcelain=v1") == b"",
                }
                rows = ui.command("tree.snapshot", limit=800)["nodes"]
                wanted = {outcome, "Git action did not complete", "Git action needs attention",
                          "Git recovery is needed", "Git action is still running", "Check action"}
                values = {value for row in rows if row["visible"] for value in (row["text"], row["name"])}
                fact["visibleOriginalAfterApply"] = sorted(wanted & values)
                save()
                helper = Path(__file__).with_name("git-original-controls.swift")
                native_result = call("/usr/bin/swift", str(helper), str(ui.payload_pid()), "details", action_status,
                                     "Action details", timeout=35).stdout.decode("ascii").strip()
                if re.fullmatch(r"[a-z-,]{1,200}", native_result):
                    fact["nativeControls"]["postApplyStatus"] = native_result.split(",")
                    save()

        # The application retains the repository-local reflog identity.
        # Command-only -c identity on the fixture commit does not supply it.
        git("config", "--local", "user.name", "Fixture")
        git("config", "--local", "user.email", "fixture@example.invalid")
        original_head = git("rev-parse", "HEAD")
        git("switch", "-c", alternate)
        readme.write_bytes(alternate_bytes)
        git("add", "--", readme.name)
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Alternate content fixture")
        target_head = git("rev-parse", "HEAD")
        git("switch", "main")
        # Both branches contain this synthetic public file. Use the operation's
        # supported changed-file mode inside the existing owner-only fixture.
        readme.chmod(0o644)
        need(readme.stat().st_mode & 0o777 == 0o644, "branch-synthetic-file-mode")
        need(git("status","--porcelain=v1")==b"" and main_bytes==readme.read_bytes() and original_head!=target_head,
             "branch-preconditions")
        original_files = file_map()
        index = project / ".git" / "index"
        need(index.is_file() and not index.is_symlink(), "original-fixture-index")
        original_index = file_hash(index)
        unchanged_rows = original_files.copy()
        del unchanged_rows[readme.relative_to(project)]
        original_refs = {start_branch: original_head, branch_ref(alternate): target_head}
        need(refs()==original_refs and git("remote")==b"", "branch-fixture-local-only")
        ui.qualification_step = "git-hub-page"
        ui.page("GitHub")
        ui.qualification_step = "git-original-connect-tab"
        navigation = {"label": "Local Git changes", "visible": True}
        if not ui.command("element.find", selector=navigation)["nodes"]:
            ui.click("Connect", region="GitHub tasks")
        ui.qualification_step = "git-original-branch-disclosure"
        if not any(row["name"]=="Read local branches" for row in ui.command("tree.snapshot",limit=800)["nodes"]):
            _, header=ui.reveal("Local branches",category="disclosuretriangle")
            box=header["bounds"]
            ui.command("pointer.click",x=box["x"]+min(28,box["width"]//2),y=box["y"]+box["height"]//2)
        ui.reveal("Read local branches",category="button")
        fact["observedOriginalLocalBranchControls"] = True
        save()
        record = results.setdefault("diagnosticStages", [])
        record.append("git-request-ref-observation")
        save()
        refresh("main")
        record.append("git-ref-observation-returned")
        save()
        need(git_has(alternate, "statictext", group) and git("symbolic-ref","HEAD")==start_branch and refs()==original_refs,
             "local-ref-list-changed-project")
        fact["twoOriginalLocalRefsObserved"] = True
        save()

        branch_case = os.environ.get("MRK_GIT_BRANCH_CASE")
        need(branch_case in {"create", "rename", "switch"}, "original-branch-test-mode")
        fact["originalBranchAction"] = branch_case
        expected_refs = original_refs.copy()
        save()
        if branch_case == "create":
            # Reveal the review button's form. Resolve both field IDs within
            # the same snapshot so snapshot churn cannot confuse their identities.
            results.setdefault("diagnosticStages", []).append("git-reveal-create")
            save()
            ui.reveal("Review new local branch", category="button", region=group)
            tree = ui.command("tree.snapshot", limit=800)
            rows = tree["nodes"]
            rename_regions = [row["id"] + "." for row in rows if row["role"] == "group"
                              and row["name"] == "Rename current local branch" and row["visible"]]
            need(len(rename_regions) <= 1, "branch-field-roster")
            create_fields = [row for row in rows if row["role"] == "textfield"
                             and row["name"] == "New local branch name" and row["visible"]
                             and not any(row["id"].startswith(prefix) for prefix in rename_regions)]
            need(len(create_fields) == 1, "branch-create-field")
            target = create_fields[0]
            need(target["enabled"] and target["bounds"] is not None, "branch-create-field-identity")
            ui.command("element.click", snapshot_id=tree["snapshot_id"], id=target["id"])
            ui.keys("command", "a")
            ui.command("text.insert", text=created)
            values = [row["text"] for row in ui.command("tree.snapshot", limit=800)["nodes"]
                      if row["role"] == "textfield" and row["name"] == "New local branch name"]
            need(values.count(created) == 1, "branch-create-field-value")
            results.setdefault("diagnosticStages", []).append("git-request-create-review")
            save()
            native_control("review", group, "Review new local branch", "pressed")
            apply("Review new local branch", "Create " + created + " locally", "Create this local branch",
                  "I reviewed this name and starting commit; keep my current branch and files unchanged.", "Local branch created")
            expected_refs = original_refs | {branch_ref(created): original_head}
            need(refs()==expected_refs and git("symbolic-ref","HEAD")==start_branch and file_map()==original_files
                 and git("status","--porcelain=v1")==b"", "branch-create-changed-checkout-files-or-unrelated-refs")
            need(file_hash(index) == original_index, "branch-create-changed-index-bytes")
            fact["createdExactBranchWithoutSwitching"] = True
            save()

            return
        if branch_case == "rename":
            results.setdefault("diagnosticStages", []).append("git-enter-rename")
            save()
            field("New local branch name", renamed, "Rename current local branch")
            native_control("review", "Rename current local branch", "Review branch rename", "pressed")
            apply("Review local branch rename", "Rename main to " + renamed, "Rename this local branch",
                  "I reviewed the old and new names. Rename only this local branch.", "Local branch renamed")
            del expected_refs[start_branch]
            expected_refs[branch_ref(renamed)] = original_head
            need(refs()==expected_refs and git("symbolic-ref","HEAD")==branch_ref(renamed) and file_map()==original_files
                 and git("status","--porcelain=v1")==b"", "branch-rename-changed-contents-tip-or-unrelated-refs")
            need(file_hash(index) == original_index, "branch-rename-changed-index-bytes")
            fact["renamedExactCurrentRefWithoutChangingFiles"] = True
            save()

            return
        if branch_case == "switch":
            switch_region = "Switch local branch"
            results.setdefault("diagnosticStages", []).append("git-select-switch-target")
            save()
            ui.reveal("Local branch", category="popupbutton", region=switch_region)
            ui.click("Local branch", category="popupbutton", region=switch_region)
            ui.keys("home")
            ui.keys("down")
            ui.keys("return")
            until(lambda: any(node["text"]==alternate for node in git_nodes(
                switch_region, "Local branch", "popupbutton")), 5, "branch-picker-exact-alternate")
            native_control("review", switch_region, "Review branch switch", "pressed")
            apply("Review local branch switch", "Switch to " + alternate, "Switch to this local branch",
                  "I reviewed the target branch and listed content changes. Switch this clean checkout only.", "Local branch switched")
            changed_rows = file_map()
            del changed_rows[readme.relative_to(project)]
            need(refs()==expected_refs and git("symbolic-ref","HEAD")==branch_ref(alternate)
                 and git("rev-parse","HEAD")==target_head and git("status","--porcelain=v1")==b""
                 and readme.read_bytes()==alternate_bytes and git("show",":README.md")==alternate_bytes.rstrip(b"\n")
                 and changed_rows==unchanged_rows and git("remote")==b"", "branch-switch-output-not-exact")
            fact["switchedToExactOriginalTarget"] = True
            return

    def git_initialize():
        ui.page("GitHub")
        ui.click("Connect", category="radiobutton", region="GitHub tasks")
        scope = "Set up local Git"
        preview = "Review local Git initialization"
        review = "Review Git setup"
        apply = "Create local repository"
        fact = results["gitInitialize"] = {}
        need(not os.path.lexists(project / ".git") and project.is_relative_to(work), "disposable-project-not-empty-of-git")
        status = "Local Git action status"

        def ready_for_review():
            ui.click("Check local Git actions", category="button", region=status)
            until(lambda: git_has(review, "button", scope, enabled=True), 10, "initialize-review-admission")

        def begin_review():
            ui.click(review, category="button", region=scope)
            wait_for_git_original("Create an empty local repository", preview, read=False)
            _, button = ui.node(apply, category="button", region=preview)
            need(not button["enabled"], "unreviewed-initialization-admitted")

        ready_for_review()
        begin_review()
        ui.click("Close review, keep draft", category="button", region=status)
        need(not os.path.lexists(project / ".git"), "cancel-created-git-owner")
        fact["cancelPreservedNoGitMetadata"] = True
        save()
        ready_for_review()
        begin_review()
        ui.click("I reviewed this folder. Create only its empty local Git repository.",
                 category="checkbox", region=preview)
        ui.click(apply, category="button", region=preview)
        wait_for_git_original("Local repository created", status, read=False)
        def git(*args, check=True):
            return call("/usr/bin/git","-C",str(project),*args,check=check)
        folder = project / ".git"
        need(folder.is_dir() and not folder.is_symlink() and folder.stat().st_uid==os.getuid()
             and git("symbolic-ref","HEAD").stdout.startswith(b"refs/heads/")
             and git("rev-parse","--verify","HEAD",check=False).returncode!=0
             and git("remote").stdout==b"" and git("ls-files").stdout==b"",
             "git-init-unexpected-remote-commit-or-index")
        expected={path.relative_to(project):file_hash(path) for path in project.rglob("*")
                  if path.is_file() and ".git" not in path.relative_to(project).parts}
        need(expected==original,"local-git-initialization-changed-project-bytes")
        fact["emptyOwnedRepositoryCreatedWithoutSourceChanges"] = True

    def cli_read_journey():
        receipts = results["installedCliReads"] = {}

        def request(command, *args, kind):
            process = call(str(CLI), command, *args, "--json", check=False)
            reply = json.loads(process.stdout)
            data = reply["response"]
            receipts[command] = {"return": process.returncode, "kind": data["kind"]}
            need(process.returncode == 0 and reply["version"] == 1 and data["kind"] == kind, f"cli-read-kind-{command}")
            return data["value"]

        def reject(command, *args, code, reason):
            process = call(str(CLI), command, *args, "--json", check=False)
            reply = json.loads(process.stdout)
            local = reply.get("ok") is False and reply.get("error") == reason
            remote = reply.get("response") == {"kind": "error", "value": reason}
            need(process.returncode == code and reply["version"] == 1 and (local or remote),
                 f"cli-refusal-{command}-{reason}")

        ui.page("Project settings")
        ui.click("Advanced · CLI / AI access", category="disclosuretriangle", contains=True)
        ui.click("Check access", category="button")
        ui.click("Allow selected project for 1 hour", category="button")
        ui.node("1 project was allowed at last check", category="statictext", contains=True)
        service = request("status", kind="info")
        # readOnly identifies the separate foreground history host. The live
        # Desktop host can service separately approved operations. This grant cannot.
        need(service["readOnly"] is False and service["cachedObservationsAreAuthority"] is False and
             service["readGrantAuthorizesExecution"] is False and service["localChecksRequireSeparateGrant"] is True and
             service["requiresRunningDesktop"] is True and
             0 < service["remainingAccessMs"] <= 3600000, "cli-session-read-only-contract")
        rows = request("projects", kind="projects")
        need(len(rows) == 1 and rows[0]["registeredInCurrentHost"] is True, "cli-only-current-project")
        project_id = rows[0]["projectId"]
        observation = request("observe", project_id, kind="observation")
        receipt = observation["observation"]["configuration"]
        need(observation["projectId"] == project_id and observation["registeredInCurrentHost"] is True and
             receipt == {"state": "format-valid", "bytes": (project / CONFIG_FILE).stat().st_size,
                         "sha256": original[CONFIG_FILE]}, "cli-saved-config-readback")
        journal = request("requests", project_id, kind="requests")
        need(journal["projectId"] == project_id and journal["doNotReplay"] is True and journal["requests"] == [],
             "cli-empty-request-discovery")
        tools = request("android-tools", project_id, kind="android-tools")
        need(tools["projectId"] == project_id and tools["projectCompatibility"] == "not-checked" and
             tools["freshness"] == "historical-not-revalidated", "cli-android-historical-labels")
        repository = request("repository", project_id, kind="repository")
        need(repository["projectId"] == project_id and repository["basis"] == "local-refs-no-fetch" and
             repository["freshness"] == "historical-not-revalidated", "cli-git-historical-labels")
        need(request("operations", project_id, kind="operations") == [], "cli-no-new-project-operations")
        reject("operation", project_id, "f" * 32, code=5, reason="conflict")
        reject("repository", project_id, "--fetch", code=2, reason="invalid_request")
        reject("observe", "not-a-project", code=2, reason="invalid_request")
        foreign = "f" * 32 if project_id != "f" * 32 else "e" * 32
        reject("observe", foreign, code=4, reason="access_denied")
        ui.click("Turn off access", category="button")
        ui.node("Off at last check", category="statictext", contains=True)
        for command in ("observe", "requests", "android-tools", "repository", "operations"):
            reject(command, project_id, code=4, reason="access_denied")
        need(all(file_hash(project / name) == digest for name, digest in original.items()), "cli-read-mutated-project")


    def vault_journey():
        vault = Path.home() / "Library/Application Support/dev.mobile-release-kit.desktop/credential-vault-v1"
        controls = {"vault-lock": 0, "initialization-reservation": 48, "vault-header": 104}

        def assert_no_header():
            need(not os.path.lexists(vault / "vault-header"), "vault-header-created-before-approval")

        def read_vault_state():
            info = vault.lstat()
            need(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
                 "new-vault-directory-custody")
            need({path.name for path in vault.iterdir()} == controls.keys(), "unexpected-empty-vault-roster")
            leaves = {}
            for name, length in controls.items():
                with os.fdopen(os.open(vault / name, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                    item = os.fstat(stream.fileno())
                    need(stat.S_ISREG(item.st_mode) and item.st_nlink == 1 and item.st_uid == os.getuid() and
                         item.st_dev == info.st_dev and stat.S_IMODE(item.st_mode) == 0o600 and item.st_size == length,
                         "vault-control-custody-" + name)
                    leaves[name] = (item.st_ino, hashlib.file_digest(stream, "sha256").hexdigest())
            return info.st_ino, leaves

        def await_status(label):
            def observed():
                rows = ui.command("tree.snapshot", limit=300)["nodes"]
                return any(label in (row["name"], row["text"]) for row in rows if row["visible"])
            until(observed, 45, "vault-state-" + label)

        need(not os.path.lexists(vault), "existing-vault-is-outside-test-scope")
        facts = results["vaultLifecycle"] = {}
        ui.page("Signing & accounts")
        ui.click("Open encrypted vault", category="button")
        await_status("Encrypted vault · uninitialized")
        ui.click("Review vault initialization…", category="button")
        await_status("Create a new encrypted vault?")
        assert_no_header()
        ui.click("Discard review", category="button", region="Explicit private-input review")
        await_status("Storage closed")
        ui.node("discard", category="statictext", region="Private-input operation action")
        ui.node("known", category="statictext", region="Private-input operation settlement")
        assert_no_header()
        facts["cancelDidNotInitialize"] = True
        ui.click("Open encrypted vault", category="button")
        await_status("Encrypted vault · uninitialized")
        ui.click("Review vault initialization…", category="button")
        ui.click("Create encrypted vault", category="button", region="Explicit private-input review")
        await_status("Encrypted vault · unlocked")
        initial = read_vault_state()
        facts["createdOwnedEmptyVault"] = True
        ui.click("Lock vault…", category="button")
        ui.click("Go back", category="button", region="Confirm private-input lock")
        await_status("Encrypted vault · unlocked")
        need(read_vault_state() == initial, "cancelled-lock-changed-vault")
        ui.click("Lock vault…", category="button")
        ui.click("Lock vault", category="button", region="Confirm private-input lock")
        await_status("Storage closed")
        need(read_vault_state() == initial, "lock-changed-vault-identity")
        facts["lockPreservedExactVault"] = True
        ui.click("Open encrypted vault", category="button")
        await_status("Encrypted vault · locked")
        ui.click("Unlock vault", category="button")
        await_status("Encrypted vault · unlocked")
        need(read_vault_state() == initial and all(file_hash(project / path) == digest for path, digest in original.items()),
             "reopen-changed-synthetic-vault-or-project")
        facts["sameVaultReopenedAndUnlocked"] = True


    def project_switch_and_isolation():
        secondary = work / "MRK Verification Secondary"
        primary_before = {name: file_hash(project / name) for name in original}
        secondary_original = {path: file_hash(path) for path in secondary.rglob("*") if path.is_file()}

        def granted_project():
            reply = json.loads(call(str(CLI), "projects", "--json").stdout)["response"]
            need(reply["kind"] == "projects" and len(reply["value"]) == 1
                 and reply["value"][0]["registeredInCurrentHost"] is True, "exact-cli-project-scope")
            identity = reply["value"][0]["projectId"]
            need(re.fullmatch(r"[0-9a-f]{32}", identity) and identity != "0" * 32, "exact-cli-project-identity")
            return identity

        def access_panel():
            ui.page("Project settings")
            panel = ui.command("tree.snapshot", limit=300)
            if not any(node["role"] == "button" and node["name"] == "Check access" and
                       node["visible"] for node in panel["nodes"]):
                ui.click("Advanced · CLI / AI access", category="disclosuretriangle", contains=True)

        def observe_pending_state(stage):
            rows = ui.command("tree.snapshot", limit=300)["nodes"]
            markers = {"Apple setup · original operation retained", "Request acknowledgement is pending.",
                       "The outcome or cleanup is unconfirmed. Do not repeat registration or reconnect to dismiss it.",
                       "A local release-history intent or operation is retained. Cancel or finish it before other work.",
                       "A local Store access-check intent or operation is retained. Cancel or finish it before other work."}
            results.setdefault("unsubmittedOperationMarkers", {})[stage] = sorted(
                markers.intersection({node["name"] for node in rows} | {node["text"] for node in rows}))
            save()

        def grant_selected():
            access_panel()
            ui.click("Check access", category="button")
            ui.click("Allow selected project for 1 hour", category="button")
            ui.node("1 project was allowed at last check", category="statictext", contains=True)

        def require_denied(identity):
            denied = call(str(CLI), "observe", identity, "--json", check=False)
            reply = json.loads(denied.stdout)
            remote_error = reply.get("response") == {"kind": "error", "value": "access_denied"}
            local_error = (set(reply) == {"version", "ok", "error", "message"} and
                           reply["ok"] is False and reply["error"] == "access_denied")
            need(denied.returncode == 4 and reply["version"] == 1 and (remote_error or local_error),
                 "ungranted-project-observation-was-not-denied")

        def read_version(expected):
            tree = ui.command("tree.snapshot", limit=300)
            buttons = [node for node in tree["nodes"] if node["role"] == "button" and
                       node["name"] == "Open saved version editor" and node["visible"]]
            if not buttons:
                ui.click("Edit version & build number")
            ui.click("Open saved version editor", category="button")
            ui.node(expected, category="statictext", contains=True)

        checks = results["projectSwitchIsolation"] = {}
        observe_pending_state("before-grant")
        grant_selected()
        primary_id = granted_project()
        ui.page("Overview")
        ui.pick(secondary, cancel=True)
        ui.pick(secondary)
        observe_pending_state("after-secondary-selection")
        # Saved observation fields can change as selection settles. The grant
        # must retain the original project ID until another explicit Allow.
        need(granted_project() == primary_id, "switch-expanded-cli-authority")
        checks["retainedPrimaryGrantOnSwitch"] = True
        read_version("Values: 2.1.0 · Build 41.")
        checks["secondarySavedVersion"] = True
        grant_selected()

        def replacement():
            candidate = granted_project()
            return candidate if candidate != primary_id else None

        secondary_id = until(replacement, 10, "secondary-consent-did-not-replace-the-grant")
        require_denied(primary_id)
        checks["secondaryGrantReplacedPrimary"] = True
        ui.page("Overview")
        ui.pick(project)
        observe_pending_state("after-primary-selection")
        need(granted_project() == secondary_id, "reopen-expanded-cli-authority")
        require_denied(primary_id)
        observe_pending_state("before-revocation")
        access_panel()
        ui.click("Turn off access", category="button")
        ui.node("Off at last check", category="statictext", contains=True)
        need(call(str(CLI), "status", "--json", check=False).returncode == 4, "switch-cli-grant-revocation")
        require_denied(secondary_id)
        checks["secondaryGrantRevokedAfterReturn"] = True
        save()
        ui.page("Overview")
        read_version("Values: 1.0.0 · Build 1.")
        checks["primarySavedVersionAndDenialOnReturn"] = True
        observe_pending_state("after-return-version-read")
        need(all(file_hash(path) == digest for path, digest in secondary_original.items())
             and all(file_hash(project / name) == digest for name, digest in primary_before.items()), "switch-changed-fixture")
        checks["bothFixturesPreservedAndGrantRevoked"] = True
        need(not any(results["unsubmittedOperationMarkers"].values()), "unsubmitted-operations-blocked-workspace")

    def versions():
        nonlocal connection
        ui.page("Overview")
        ui.node("Values: 1.0.0 · Build 1.", category="statictext", contains=True)
        ui.edit("Build number", "x")
        ui.node("Enter a marketing-version string", contains=True)
        _, refused = ui.node("Validate and review values", category="button")
        need(not refused["enabled"] and file_hash(project / VERSION_FILE) == original[VERSION_FILE],
             "invalid-build-input-was-admitted")
        ui.edit("Marketing version", "1.0.1")
        ui.edit("Build number", "2")
        ui.click("Validate and review values", category="button")
        ui.node("Edit only the two selected value spans", category="heading", contains=True)
        ui.click("Save version values…", category="button")
        ui.node("Save the new version?", category="heading", contains=True)
        ui.click("Keep reviewing", category="button")
        need(file_hash(project / VERSION_FILE) == original[VERSION_FILE], "cancelled-save-modified-version")
        ui.click("Save version values…", category="button")
        ui.click("I reviewed the change.", category="checkbox")
        ui.click("Save version values", category="button")
        ui.node("Submitted version values saved", category="statictext", contains=True)
        expected = b"VERSION_NAME=1.0.1\nBUILD_NUMBER=2\n"
        need((project / VERSION_FILE).read_bytes() == expected, "exact-saved-version")
        need(all(file_hash(project / name) == digest for name, digest in original.items() if name != VERSION_FILE),
             "save-touched-another-input")
        prior_pid = ui.payload_pid()
        ui.keys("command", "q")
        ui.node("Quit and discard unsaved drafts?", category="statictext", contains=True)
        ui.click("Quit", category="button")
        until(lambda: call("/usr/bin/pgrep", "-f", PAYLOAD_PATTERN, check=False).returncode == 1,
              18, "original-payload-did-not-quit")
        call("/usr/bin/open", "-a", str(APP))
        reopened_pid = until(lambda: ui.reopened_payload_pid(prior_pid), 12, "exact-reopened-payload-process")
        results["reopenedPayload"] = {"original": prior_pid, "reopened": reopened_pid}
        ui.image("before-reopened-driver")

        # The original action reported its original PID without a window after
        # Quit, even when the screen showed the newly opened app. Give the new
        # payload its own pinned session and rotate the local-only bearer.
        previous = {str(path) for path in Path(os.environ["RUNNER_TEMP"]).glob("ui-session-*/connection.json")}
        token = secrets.token_hex(32)
        (work / "reopen-token").write_text(token + "\n")
        request = work / "reopen-request.next"
        request.write_text(hashlib.sha256(token.encode("ascii")).hexdigest() + "\n")
        request.replace(work / "reopen-token-digest")
        (connection.parent / "stop").touch()
        connection, ui.client = open_session(work, action, previous=previous, token_name="reopen-token")

        end = time.monotonic() + 12
        need(ui.payload_pid() == reopened_pid, "reopened-payload-identity-changed")
        ui.click("Overview", category="button")
        empty = PAGE_HEADINGS["Overview"]
        def reopened_overview():
            snapshot = ui.command("tree.snapshot")
            matches = {value for node in snapshot["nodes"] if node["role"] == "heading" and node["visible"]
                       for value in (node.get("name"), node.get("text")) if value in (empty, project.name)}
            need(len(matches) <= 1, "ambiguous-reopened-overview")
            return matches.pop() if matches else None
        if until(reopened_overview, end - time.monotonic(), "reopened-overview-not-rendered") == empty:
            ui.project_name = None
            ui.pick(project)
        ui.click("Edit version & build number")
        editor = "Open saved version editor"
        pending = "An original saved-file check is still pending. Wait for it to settle before starting another task."
        recovery = "A saved-file check needs attention"
        reopened_read = results["reopenedSavedFileCheck"] = {"observedPending": False, "editorEnabled": False}
        started = time.monotonic()

        def editor_ready():
            rows = ui.command("tree.snapshot", limit=300)["nodes"]
            labels = {label for row in rows for label in (row["name"], row["text"])}
            reopened_read["observedPending"] |= pending in labels
            need(recovery not in labels, "reopened-original-saved-file-cleanup-unknown")
            buttons = [row for row in rows if row["role"] == "button" and row["name"] == editor and row["visible"]]
            need(len(buttons) <= 1, "reopened-version-editor-ambiguous")
            return len(buttons) == 1 and buttons[0]["enabled"]

        # The selected workspace's passive observer can own a snapshot and
        # then a saved-version read sequentially, each with 10 s work and
        # 2 s cleanup. Wait for native admission without clicking or retrying.
        try:
            reopened_read["editorEnabled"] = until(editor_ready, 30, "reopened-version-editor-did-not-enable")
        finally:
            reopened_read["waitSeconds"] = round(time.monotonic() - started, 2)
        ui.click(editor, category="button")
        ui.node("Values: 1.0.1 · Build 2.", category="statictext", contains=True)
        need((project / VERSION_FILE).read_bytes() == expected
             and file_hash(project / CONFIG_FILE) == original[CONFIG_FILE], "reopened-saved-values")

    def git_observation():
        readme = project / "README.md"
        initial = readme.read_bytes()
        marker = b"\nSynthetic signed candidate UI verification.\n"
        readme.write_bytes(initial + marker)
        def git(*args):
            return call("/usr/bin/git", "-C", str(project), *args).stdout

        def wait_for_original_read(matches, stage):
            started = time.monotonic()

            def observe():
                tree = ui.command("tree.snapshot", limit=300)
                nodes = tree["nodes"]
                need(not any(node["role"] == "heading" and node["name"] in (
                    "Local Git read needs attention", "Local Git read did not complete") for node in nodes),
                    "original-local-git-read-refused")
                return tree if matches(nodes) else None

            # The Git reader owns a 45-second work and a 55-second hard
            # deadline. Observe the original operation without sending Start again.
            tree = until(observe, 55, "original-local-git-" + stage)
            results.setdefault("gitLocalReadSeconds", {})[stage] = round(time.monotonic() - started, 2)
            return tree

        before = git("status", "--porcelain=v1")
        head = git("rev-parse", "HEAD")
        need(before == b" M README.md\n", "exact-synthetic-worktree-change")
        try:
            ui.page("GitHub")
            ui.click("Connect", category="radiobutton", region="GitHub tasks")
            ui.click("Check local Git access", category="button")
            ui.node("Local Git reader available", category="heading")
            ui.click("Refresh changes", category="button")
            wait_for_original_read(lambda nodes: any(node["role"] == "heading" and
                node["name"] == "Local Git read finished" for node in nodes), "observation")
            _, changes = ui.reveal("Source changes", category="heading")
            bounds = changes["bounds"]
            ui.command("pointer.scroll", x=bounds["x"] + bounds["width"] // 2,
                       y=bounds["y"] + bounds["height"] // 2, dy=6)
            tree = ui.command("tree.snapshot", limit=300)
            (evidence / "git-source-changes-tree.json").write_text(json.dumps(tree, indent=2) + "\n")
            nodes = tree["nodes"]
            pid = ui.payload_pid()
            need(nodes and nodes[0]["id"] == f"mac:{pid}:0" and nodes[0]["role"] == "window",
                 "exact-source-changes-window")
            table, = [node for node in nodes if node["role"] == "table" and
                      node["name"].startswith("Choose files to inspect.")]
            # WebKit exposes each cell under its row and again under its column.
            # Select the checkbox in the actual row for the one changed file.
            row, = [node for node in nodes if node["role"] == "row" and node["id"].startswith(table["id"] + ".") and
                    any(item["id"].startswith(node["id"] + ".") and "README.md" in (item["name"], item["text"])
                        for item in nodes)]
            select = [node for node in nodes if node["role"] == "checkbox" and node["visible"] and node["enabled"] and
                      node["id"].startswith(row["id"] + ".") and node["name"] == "Select README.md"]
            need(len(select) == 1 and select[0]["bounds"], "exact-readme-row-checkbox")
            box, window = select[0]["bounds"], nodes[0]["bounds"]
            x, y = box["x"] + box["width"] // 2, box["y"] + box["height"] // 2
            need(window["x"] < x < window["x"] + window["width"] and
                 window["y"] + 35 < y < min(window["y"] + window["height"] - 8, ui.screen["height"] - 65),
                 "readme-checkbox-outside-app-viewport")
            ui.command("element.click", snapshot_id=tree["snapshot_id"], id=select[0]["id"])
            ui.click("Working changes", category="button")
            added_line = "+" + marker.strip().decode()
            diff = wait_for_original_read(lambda nodes: any(added_line in node["text"].splitlines()
                or added_line in node["name"].splitlines() for node in nodes), "working-diff")
            (evidence / "git-working-diff-tree.json").write_text(json.dumps(diff, indent=2) + "\n")
            ui.reveal("Working-file changes", category="heading")
            need(git("status", "--porcelain=v1") == before and git("rev-parse", "HEAD") == head
                 and git("diff", "--cached", "--name-only") == b"", "git-read-affected-repository")
        finally:
            need(readme.read_bytes() == initial + marker, "git-read-changed-the-synthetic-input")
            readme.write_bytes(initial)

    def window_layouts():
        screen = json.loads(client.fetch("/v2/capabilities"))["screen"]
        # Leave room for the title bar position and the Dock's reserved area.
        width, height = min(screen["width"] - 32, 1180), min(screen["height"] - 120, 740)
        # The native payload enforces a minimum height of 640 points.
        if width < 980 or height < 648:
            raise Blocked("The synthetic console is too small for two readable window sizes")
        results["windowBounds"] = []
        for width, height in ((width - 40, max(640, height - 20)), (width, height)):
            results["windowBounds"].append(ui.resize(width, height))
            ui.page("Overview")
            ui.page("Project settings")
            ui.image(f"settings-{width}x{height}")

    try:
        independent_journeys = {
            "metadata": ("metadata-negative-cancel-save-readback", metadata_journey),
            "projects": ("project-switch-and-cli-isolation", project_switch_and_isolation),
            "cli-read": ("installed-cli-read-data-and-refusals", cli_read_journey),
            "local-git-diagnostic": ("independent-original-local-branch-action", git_branches),
            "initialization-diagnostic": ("initialize-exact-release-files-cancel-repeat-and-refuse-conflict", release_initialization),
            "vault-lifecycle": ("vault-cancel-lock-reopen", vault_journey),
        }
        if suite in independent_journeys:
            name, journey = independent_journeys[suite]
            if scenario("native-console-admission", lambda: ui.record_session("console-admission", start_observation)):
                if scenario("bound-native-project-selection", lambda: select_project(check_version=suite not in {"cli-read", "local-git-diagnostic", "initialization-diagnostic"})):
                    scenario(name, journey)
                else:
                    scenarios[name] = dict(status="Blocked", reason="Exact native project selection was not established")
                    save()
            return 0 if scenarios.keys() == SUITE_SCENARIOS[suite] and all(row["status"] == "Passed" for row in scenarios.values()) else 1
        if scenario("native-console-admission", lambda: ui.record_session("console-admission", start_observation)):
            scenario("cold-runtime-and-cli-denial", startup)
            scenario("cancel-native-project-picker", cancel_picker)
            selected = scenario("bound-native-project-selection", select_project)
            for label, page in NAVIGATION_SCENARIOS.items():
                scenario(label, lambda page=page: ui.page(page))
            if selected:
                scenario("cli-grant-and-revoke", permission_lifecycle)
                scenario("git-local-diff-and-no-side-effects", git_observation)
            else:
                scenarios["cli-grant-and-revoke"] = dict(status="Blocked", reason="Exact native project selection was not established")
                scenarios["version-cancel-save-quit-reopen"] = dict(status="Blocked", reason="Exact native project selection was not established")
                scenarios["git-local-diff-and-no-side-effects"] = dict(status="Blocked", reason="Exact native project selection was not established")
            scenario("window-layouts", window_layouts)
            if selected:
                scenario("version-cancel-save-quit-reopen", versions)
        else:
            for name in ("bound-native-project-selection", "cli-grant-and-revoke", "workspace-navigation",
                         "version-cancel-save-quit-reopen", "window-layouts", "git-local-diff-and-no-side-effects"):
                scenarios[name] = dict(status="Blocked", reason="Original UI session or initialization did not pass")
    finally:
        save()
        (connection.parent / "stop").touch()
    return 0 if scenarios and all(row["status"] == "Passed" for row in scenarios.values()) else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("install", "observe", "require"))
    parser.add_argument("media", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--action", type=Path)
    parser.add_argument("--suite", choices=SUITE_SCENARIOS, default="workspace")
    args = parser.parse_args()
    if args.mode == "install":
        install(args.media, args.work, args.suite)
        return 0
    if args.mode == "require":
        verify_observation(args.work, args.media, args.suite)
        return 0
    return observe(args.work, args.action, args.media, args.suite)


if __name__ == "__main__":
    raise SystemExit(main())
