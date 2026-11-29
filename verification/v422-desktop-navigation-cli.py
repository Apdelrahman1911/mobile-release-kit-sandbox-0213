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
    "cli-authority-diagnostic": {"native-console-admission", "bound-native-project-selection", "cli-version-review-separate-consent-and-one-exact-save"},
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

    def cli_version_journey():
        facts = results["cliVersion"] = {}
        version_path = project / VERSION_FILE
        old = version_path.read_bytes()
        new = b"VERSION_NAME=1.4.9\nBUILD_NUMBER=29\n"
        need(old == b"VERSION_NAME=1.0.0\nBUILD_NUMBER=1\n" and project.is_relative_to(work),
             "exact-disposable-version-fixture")

        def command(*args, expected=None):
            process=call(str(CLI),*args,"--json",timeout=12,check=False)
            proof=json.loads(process.stdout)
            need(proof["version"]==1, "original-cli-protocol")
            if expected is not None:
                need(process.returncode==0 and proof.get("response",{}).get("kind")==expected,
                     "original-cli-command-" + args[0] + "-" + str(process.returncode))
            return process.returncode,proof

        def ident(value):
            need(type(value)==str and re.fullmatch(r"[0-9a-f]{32}",value) and value!="0"*32,
                 "original-issued-cli-identity")
            return value

        def denied(*args):
            rc, proof=command(*args)
            error=proof.get("error",proof.get("response",{}).get("value"))
            refusal = rc in {2,4,5} and error in {"invalid_request","access_denied","conflict"}
            unconfirmed = (rc==6 and proof.get("doNotReplay") is True and proof.get("ok") is False
                           and error in {"state_unknown","conflict","access_denied","expired"}
                           and isinstance(proof.get("request"),dict))
            facts.setdefault("negativeResults",[]).append({"command":args[0],"return":rc,"state":error if isinstance(error,str) else None})
            save()
            need(refusal or unconfirmed,"cli-command-unexpected-outcome-" + args[0])
            if unconfirmed:
                need(proof["request"]["projectId"]==args[1] and proof["request"]["serviceInstance"]==args[2],
                     "unconfirmed-reply-not-bound-to-original")
            return error

        ui.qualification_step = "cli-original-settings"
        ui.page("Project settings")
        ui.qualification_step = "cli-original-access-disclosure"
        ui.click("Advanced · CLI / AI access",category="disclosuretriangle",contains=True)
        ui.qualification_step = "cli-original-check-access"
        ui.click("Check access",category="button")
        ui.qualification_step = "cli-explicit-selected-project-read-consent"
        ui.click("Allow selected project for 1 hour",category="button")
        ui.node("1 project was allowed at last check",category="statictext",contains=True)
        ui.qualification_step = "cli-original-scoped-status"
        _, service=command("status",expected="info")
        instance=ident(service["serviceInstance"])
        _, projects=command("projects",expected="projects")
        project_row,=projects["response"]["value"]
        project_id=ident(project_row["projectId"])
        need(project_row["registeredInCurrentHost"] is True,"original-cli-project-is-not-registered")
        absent="e"*32 if instance!="e"*32 else "f"*32
        need(version_path.read_bytes() == old, "version-changed-before-first-original")
        facts["directCleanBreakdown"] = True
        save()

        ui.page("Overview")
        # A queued CLI preparation owns its own native Open. Do not open
        # any version drawer or request a parallel ordinary seed operation.
        baseline_pid=ui.payload_pid()
        launched = time.time()
        start_log=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(launched))
        def heartbeat():
            code, reply=command("status")
            value=reply.get("response") or {}
            return {"generalCliCode":code,"generalCliKind":value.get("kind"),
                    "generalCliError":reply.get("error"),"sameService":reply.get("serviceInstance")==instance,
                    "samePayload":ui.payload_pid()==baseline_pid}
        def children():
            process=call("/bin/ps","-eo","pid=,ppid=,comm=",timeout=5).stdout.decode().splitlines()
            owned=[]
            webcontent=[]
            for line in process:
                pid,parent,path=line.strip().split(None,2)
                name=Path(path).name
                if int(parent)==baseline_pid:
                    owned.append({"pid":int(pid),"kind":name if name in {"python3.14","mrk-apple","mrk-android"} else "other"})
                if name=="com.apple.WebKit.WebContent":
                    webcontent.append(int(pid))
            return {"ownedChildren":owned,"hostWebContentPids":webcontent}

        def diagnostic():
            # Classify exact-window lifecycle and guard events by fixed
            # phrases only. Never upload raw macOS messages.
            event=call("/usr/bin/log","show","--start",start_log,"--style","ndjson","--info",
                "--predicate",f'processIdentifier == {baseline_pid} OR process == "com.apple.WebKit.WebContent"',
                timeout=22,check=False)
            lines=[json.loads(line) for line in event.stdout.splitlines() if line.startswith(b"{")]
            markers={"document-lost":"document lost","terminated":"terminat","panic":"panicked",
                     "access-denied":"access denied","invalid-owner":"invalid_edit_owner",
                     "resource-uncertainty":"cleanup_unknown","assertion":"assertion","signal":"signal"}
            rows=[]
            for row in lines:
                message=row.get("eventMessage","").lower()
                found=sorted(key for key,value in markers.items() if value in message)
                if found:
                    rows.append({"time":row.get("timestamp"),"source":"payload" if row.get("processIdentifier")==baseline_pid else "web-content",
                                 "allowedMarkers":found})
            crash_root = Path.home() / "Library/Logs/DiagnosticReports"
            reports = ("mobile-release-kit-desktop", "com.apple.WebKit.WebContent", "Python", "mrk")
            crashes = sorted({name for name in reports if any(
                p.is_file() and p.stat().st_mtime >= launched for p in crash_root.glob(name + "*")
            )})
            return {"return":event.returncode,"events":len(lines),"classified":rows[-35:],
                    "newCrashReportKinds":crashes}
        facts["initialHeartbeat"]=heartbeat()
        facts["initialProcesses"]=children()
        before = time.monotonic()
        def semantic_keypoints():
            roster = {
                "Edit only the two selected value spans", "No saved version result confirmed",
                "Version preparation is unconfirmed", "Check request", "Version operation settled",
                "Original edit status needs attention", "Editing is not available on this platform in this release",
                "Recovery in progress", "Saved-version edit ownership is unverified",
                "Finality or status integrity is unknown", "Artifact inspection owner retained",
                "Offline-check ownership or finality is unverified",
                "Android-build ownership or finality is unverified",
                "iOS-archive ownership or finality is unverified",
                "Version task in progress", "A saved-version edit is still owned",
                "View saved values", "Native local service unavailable",
                "Version outcome or cleanup is unverified",
                "The original Open response is unconfirmed",
                "The original Prepare response is unconfirmed",
                "The actual saved version or original draft differs from this preparation",
                "Invalid preparation comparison",
                "The original preparation comparison changed",
                "Reason: protocol_error.", "Reason: caller_lost.", "Reason: cleanup_unknown.",
                "Reason: runtime_unavailable.", "Reason: document_lost.",
                "Reason: user_cancelled.", "Reason: invalid_params.", "Reason: io.",
                "Reason: output_limit.", "Reason: active_timeout.", "Reason: io_error.",
                "Reason: window_lost.", "Reason: spawn_failed.", "Reason: cancelled.",
                "native finality: unknown.", "native finality: settled.",
            }
            rows=ui.command("tree.snapshot",limit=800)["nodes"]
            observed={value for row in rows if row["visible"] for value in (row["name"], row["text"])}
            return sorted(key for key in roster if any(key in field for field in observed))

        results.setdefault("diagnosticStages", []).append("cli-grant-intact-before-prepare")
        save()
        ui.snapshot("before-cli-only-prepare")
        _, reply=command("version-edit-prepare",project_id,instance,"--manual","1.4.9","29",
                         expected="version-edit-preparation")
        request=ident(reply["response"]["value"]["origin"]["requestId"])
        facts["pollMode"] = os.environ.get("MRK_CLI_POLL_MODE", "immediate")
        need(facts["pollMode"] in {"immediate", "quiet-first-ten-seconds"}, "unknown-panel-observer-poll-mode")
        save()
        if facts["pollMode"] == "quiet-first-ten-seconds":
            # No service, native UI, or process query competes with the
            # original Open/Prepare during this window. Never reissue Prepare.
            time.sleep(10)
        ui.qualification_step = "cli-original-prepare-readback"
        def read_prepare():
            code, proof=command("version-edit-status",project_id,instance,request)
            parsed=proof.get("response") or {}
            row=parsed.get("value") if parsed.get("kind")=="version-edit-preparation" else None
            query=proof.get("request") or (row or {}).get("origin") or {}
            need(query.get("requestId")==request and query.get("projectId")==project_id
                 and query.get("serviceInstance")==instance and (proof.get("doNotReplay") or (row or {}).get("doNotReplay")),
                 "superseded-preparation-result")
            state={"return":code,"kind":parsed.get("kind"),"phase":(row or {}).get("phase"),
                   "settlement":(row or {}).get("settlement"),"error":proof.get("error"),
                   "result":(row or {}).get("result")}
            history=facts.setdefault("prepareStatusTransitions",[])
            if not history or any(history[-1].get(key)!=value for key,value in state.items()):
                state.update(heartbeat())
                state["processes"]=children()
                state["elapsedMilliseconds"]=round((time.monotonic()-before)*1000)
                state["publicUiMarkers"]=semantic_keypoints()

                if code == 6:
                    state["systemWindowProcessEvents"] = diagnostic()
                history.append(state)
                save()
                ui.snapshot("original-cli-prepare-status-" + str(len(history)))
                if code == 6 and proof.get("error") == "access_denied":
                    # Expose the originally retained projection after denial;
                    # this disclosure never invokes Open or reissues a CLI command.
                    try:
                        ui.click("Edit version & build number", category="disclosuretriangle", contains=True)
                        state["postDenialVersionEditorMarkers"] = semantic_keypoints()
                    except Exception:
                        state["postDenialVersionEditorMarkers"] = []
                    save()
            if code==0 and row and row["review"] is not None:
                return row
            if row and row["phase"]=="final":
                raise AssertionError("original-cli-prepare-final-without-review")
            need(code in {0,5,6},"unrecognized-original-prepare-status")
            if code == 6 and proof.get("error") == "access_denied":
                raise AssertionError("cli-native-original-preparation")
            # Diagnostic status reads use the same original request. No
            # preparation is reissued when its outcome is unconfirmed.
            time.sleep(0.15)
            return None
        try:
            reviewed=until(read_prepare,50,"cli-native-original-preparation")
        except AssertionError:
            need(version_path.read_bytes()==old and all(file_hash(project / name)==digest for name,digest in original.items()),
                 "uncertain-original-prepare-wrote-project")
            facts["unconfirmedOriginalPrepareLeftProjectUnchanged"]=True
            save()
            raise
        results.setdefault("diagnosticStages", []).append("cli-review-received")
        save()
        preview=reviewed["review"]
        need(preview["name"]=="1.4.9" and preview["build"]=="29" and preview["source"]==VERSION_FILE.as_posix()
             and preview["beforeSha256"]==hashlib.sha256(old).hexdigest() and preview["afterSha256"]==hashlib.sha256(new).hexdigest()
             and version_path.read_bytes()==old, "cli-review-preview-not-bound-to-the-exact-bytes")
        facts["nativeOpenAndPrepareReadbackUnchangedBeforeConsent"] = True
        save()
        ui.click("Edit version & build number", category="disclosuretriangle", contains=True)
        ui.node("Edit only the two selected value spans",category="heading",contains=True)
        ui.click("Advanced: allow installed CLI to save this review",category="disclosuretriangle")
        ui.click("I reviewed the complete original/after file",category="checkbox",contains=True)
        ui.click("Allow this version Save once",category="button")
        command_rx=re.compile(r"mrk version-edit-submit ([0-9a-f]{32}) ([0-9a-f]{32}) ([0-9a-f]{32}) ([0-9a-f]{32}) ([0-9a-f]{32}) --reviewed --json")
        def allowed():
            rows=ui.command("tree.snapshot",limit=800)["nodes"]
            commands={match.groups() for row in rows if row["visible"]
                      for value in (row["text"],row["name"])
                      for match in (command_rx.search(value),) if match is not None}
            need(len(commands)<=1,"ambiguous-reviewed-cli-grant")
            return next(iter(commands)) if commands else None
        grant_args=until(allowed,20,"native-allowed-command-missing")
        need(grant_args[:2]==(project_id,instance) and all(ident(value) for value in grant_args[2:]),
             "native-approval-owned-by-another-project")
        _, applied=command("version-edit-submit",*grant_args,"--reviewed",expected="version-edit-request")
        apply_request=ident(applied["response"]["value"]["origin"]["requestId"])
        def settle_apply():
            _, item=command("version-edit-status",project_id,instance,apply_request,expected="version-edit-request")
            value=item["response"]["value"]
            need(value["origin"]["requestId"]==apply_request and value["grantId"]==grant_args[2] and value["doNotReplay"],
                 "submitted-receipt-did-not-belong-to-the-original-approval")
            return value if value["phase"]=="final" and value["settlement"]=="settled" else None
        actual=until(settle_apply,60,"exact-cli-original-save-uncertain")
        need(actual["result"]=={"effect":"committed","journal":"clean","cancelled":False,"applySubmitted":True}
             and version_path.read_bytes()==new and
             all(file_hash(project / name)==digest for name,digest in original.items() if name!=VERSION_FILE),
             "cli-commit-receipt-or-file-outcome-mismatch")
        facts["onlyReviewedVersionSavedAndOriginalJournalClean"] = True
        save()
        ui.node("Submitted version values saved",category="statictext",contains=True)
        after=(file_hash(version_path),version_path.stat().st_ino)
        facts["spentExactApprovalDidNotRepeat"] = denied("version-edit-submit",*grant_args,"--reviewed")
        need((file_hash(version_path),version_path.stat().st_ino)==after,"spent-approval-mutated-version")
        ui.page("Project settings")
        rows=ui.command("tree.snapshot",limit=800)["nodes"]
        if not any(row["name"]=="Turn off access" and row["visible"] for row in rows):
            ui.click("Advanced · CLI / AI access",category="disclosuretriangle",contains=True)
        ui.click("Turn off access",category="button")
        ui.node("Off at last check",category="statictext",contains=True)
        facts["postRevocationObservationDenied"] = denied("observe",project_id)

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
            "cli-authority-diagnostic": ("cli-version-review-separate-consent-and-one-exact-save", cli_version_journey),
            "vault-lifecycle": ("vault-cancel-lock-reopen", vault_journey),
        }
        if suite in independent_journeys:
            name, journey = independent_journeys[suite]
            if scenario("native-console-admission", lambda: ui.record_session("console-admission", start_observation)):
                if scenario("bound-native-project-selection", lambda: select_project(check_version=suite not in {"cli-read", "cli-authority-diagnostic"})):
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
