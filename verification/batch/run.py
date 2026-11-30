"""Verify one install and build, then collect independent exact native journey receipts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixtures import (artifact_fixture, git_fixture, git_index_commit_fixture, git_init_fixture, git_write_fixture, ignored_rule_fixture, initialization_fixture,
                      interrupted_version_fixture, listing_fixture, rollback_fixture, workspace_fixture)

GROUPS = {
    "native-review-diagnosis": [
        ("cli-prepare", "testCurrentManualVersionPrepare", ["C14"]),
        ("workflow-refusal", "testSyntheticProjectManagedWorkflowRefusal", ["G13", "G14"]),
    ],
    "git-branches": [
        ("git-recover", "testBatchedLocalGitWrites", ["G06"]),
    ],
    "workspace": [
        ("picker", "testQualificationPickerCancelThenOpen", ["W05"]),
        ("navigation", "testQualificationFreshTenRouteReadback", ["W01"]),
        ("config-save", "testQualificationFreshReviewedConfigurationApply", ["W11", "W12"]),
        ("config-ignore", "testQualificationOriginalConfigurationIgnoreConflict", ["W12"]),
        ("config-rollback", "testQualificationOriginalConfigurationRollback", ["W12", "R02"]),
        ("switch-drafts", "testQualifiedWorkspaceDrafts", ["W07", "W08"]),
        ("new-draft", "testQualifiedWorkspaceStartDraft", ["W09"]),
        ("metadata-title", "testBatchedAndroidTitleSave", ["M02"]),
        ("listing-copy", "testCurrentListingImageCopy", ["M04"]),
        ("initialization-pins", "testQualifiedInitializationInvalidPins", ["W10"]),
        ("initialization", "testCurrentReleaseInitialization", ["W10"]),
        ("project-paths", "testSyntheticProjectPathFields", ["W06", "W13", "M01"]),
    ],
    "local-operations": [
        ("window-lifecycle", "testQualifiedOriginalWindowLifecycle", ["W02"]),
        ("menus", "testQualifiedShellMenus", ["W04"]),
        ("guidance", "testQualifiedCurrentGuidance", ["W03", "W17"]),
        ("inventory", "testQualificationInstallationInventory", ["I16"]),
        ("offline", "testQualificationSavedOfflineOriginal", ["T05"]),
        ("idle-recovery", "testQualificationIdleRecoveryOriginal", ["R02", "R05"]),
        ("cli-grant", "testCurrentGuidedWorkspaceAndCli", ["C02", "C03", "C04"]),
        ("cli-prepare", "testCurrentManualVersionPrepare", ["C14"]),
        ("cli-prepare-save", "testCurrentApprovedCliVersionSave", ["C14"]),
        ("local-git", "testQualificationOriginalLocalGitRead", ["G01", "G05"]),
        ("git-init", "testQualifiedEmptyLocalRepository", ["G05"]),
        ("git-writes", "testBatchedLocalGitWrites", ["G06"]),
        ("git-index-commit", "testBatchedGitIndexAndCommit", ["G02", "G04"]),
        ("workflow-refusal", "testSyntheticProjectManagedWorkflowRefusal", ["G13", "G14"]),
        ("artifact-inspection", "testCurrentArtifactByteInspection", ["T14"]),
        ("saved-release-evidence", "testSyntheticProjectSavedReleaseEvidence", ["T14", "T15"]),
        ("version-recovery", "testBatchedSavedVersionRecovery", ["R01"]),
        ("store-missing-credentials", "testTargetedStoreAccessWithoutCredentials", []),
    ],
    "mobile-builds": [
        ("tools", "testQualificationXcodeDiagnostics", ["T01", "T04"]),
        ("ios-archive", "testSyntheticProjectUnsignedIOSArchive", ["T09"]),
        ("android-sources", "testSyntheticProjectAndroidSourceSelection", ["T02"]),
    ],
    "vault-discard": [
        ("vault-discard", "testQualifiedVaultDiscardReadback", ["V01", "V02"]),
    ],
    "isolated-vault": [
        ("vault-records", "testQualifiedVaultRecordReadback", ["V01", "V02", "V03", "V04", "V08"]),
    ],
}

FIXTURES = {
    "config-ignore": ignored_rule_fixture,
    "config-rollback": rollback_fixture,
    "listing-copy": listing_fixture,
    "local-git": git_fixture,
    "git-init": git_init_fixture,
    "git-writes": git_write_fixture,
    "git-recover": git_write_fixture,
    "git-index-commit": git_index_commit_fixture,
    "initialization-pins": initialization_fixture,
    "initialization": initialization_fixture,
    "artifact-inspection": artifact_fixture,
    "version-recovery": interrupted_version_fixture,
}

EXTENSION_CASES = {
    "native-review-diagnosis": {"cli-prepare", "workflow-refusal"},
    "git-branches": {"git-recover"},
    "workspace": {"navigation", "config-save", "config-ignore", "config-rollback",
                  "switch-drafts", "new-draft", "metadata-title", "project-paths"},
    "local-operations": {"window-lifecycle", "menus", "guidance", "offline",
                         "git-index-commit", "workflow-refusal", "saved-release-evidence"},
    "mobile-builds": {"tools", "ios-archive", "android-sources"},
    "vault-discard": {"vault-discard"},
    "isolated-vault": {"vault-records"},
}

SYNC_FAILURES = {
    "consent-native-ack-missing": "native consent acknowledgement did not change after the original checkbox action",
    "appkit-unavailable": "original AppKit accessibility action is unavailable",
    "appkit-focus-lost": "the original app must have foreground for an accessibility action",
    "appkit-window-unavailable": "no original AppKit focused window",
    "appkit-control-missing": "the exact original AppKit control is missing, disabled, or ambiguous",
    "appkit-press-refused": "the original AppKit control did not accept AXPress",
    "synthetic-paste-clipboard-busy": "disposable synthetic paste requires an empty clipboard",
    "synthetic-paste-not-settled": "the exact synthetic paste did not settle",
    "source-invalid-picker-not-retained": "native invalid folder probe did not retain its Cancel",
    "original-expectation-not-met": "typed synthetic field did not retain its exact value",
    "heading-absent": "XCTest could not read the expected native heading",
    "heading-multiple": "XCTest native heading multiplicity is unexpected",
    "heading-description": "XCTest could not read the expected heading description",
    "original-owner-changed": "original native heading changed before bound readback",
    "original-sidebar-not-hittable": "original sidebar item did not become hit-testable",
    "original-project-readback": "selected project did not become visible in the original renderer",
    "consent-not-observed": "original checkbox selection did not settle",
    "version-status-origin": "Prepare status escaped its original request",
    "version-status-refused": "original manual Prepare became unknown",
    "version-status-timed-out": "original manual Prepare remained pending without a review",
    "version-status-no-review": "original manual Prepare settled without a review",
    "version-native-save-refused": "original approved Save did not provide a request",
    "version-save-handoff-missing": "signed app did not supply the exact one-Use CLI Save",
    "consent-action-not-enabled": "original action did not settle after verified consent",
}

XCODE = "/usr/bin/xcodebuild"
TEST_PREFIX = "MRKNormalAppUITests/NormalAppUITests/"
PRODUCT_PROCESSES = r"[/](mrk-macos-entry|mobile-release-kit-desktop|mrk-desktop-core)( |$)"
CONTROL_STAGES = re.compile(r"(?m)^MRK_BATCH_CONTROL=([a-z-]{1,36})$")
STAGES = re.compile(r"(?m)^MRK_NORMAL_PROJECT_STAGE=([a-z0-9-]{1,70});result=(started|passed|failed)")
CHECKS = re.compile(r"(?m)^MRK_NORMAL_WAIT=v1;line=(\d{1,5});waiter=(completed|timed-out|other);matches=([0-5]);failures=([0-5]);nonAtomic=1$")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def run(arguments, *, env, timeout):
    return subprocess.run(arguments, env=env, timeout=timeout, capture_output=True, text=True)


def closed_application(env, *, settle_seconds=0):
    deadline = time.monotonic() + settle_seconds
    while True:
        observed = run(["/usr/bin/pgrep", "-f", PRODUCT_PROCESSES], env=env, timeout=10)
        check(observed.returncode in (0, 1), "process-inventory-unavailable")
        if observed.returncode == 1:
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.25, remaining))


def bounded_trace(content, method, returncode):
    passed = bool(re.search(r"(?m)^Test Case .*" + re.escape(method) + r"\]' passed ", content))
    return {
        "xctestReturn": returncode,
        "boundedFailureReasons": [code for code, text in SYNC_FAILURES.items() if text in content],
        "explicitTestCasePassed": passed,
        "observedStages": STAGES.findall(content)[:160],
        "controlObservations": CONTROL_STAGES.findall(content)[:64],
        "nativeWaits": CHECKS.findall(content)[:40],
        "assertionSites": re.findall(
            r"(?m)^MRK_BATCH_ASSERTION=line=(\d{1,5});check=([A-Za-z0-9-]{1,35})$", content
        )[:16],
        "initializationTerminal": re.findall(
            r"(?m)^MRK_BATCH_INITIALIZATION=(effect|reason)=([a-z_]{1,24})$", content
        )[:10],
        "launchStages": re.findall(r"(?m)^MRK_NORMAL_PROJECT_LAUNCH_STAGE=([a-z-]{1,24})$", content)[:32],
        "cliVersion": re.findall(
            r"(?m)^MRK_NORMAL_CLI_VERSION=cut=(status|projects|version-edit-prepare|version-edit-status|version-edit-cancel|version-edit-submit);exit=(\d{1,3});kind=([a-z-]{1,32});phase=([a-z-]{1,12});error=([a-z_]{1,24})$",
            content,
        )[-30:],
        "nativeVersionReasons": re.findall(r"(?m)^MRK_BATCH_VERSION_REASON=([a-z_]{1,24})$", content)[:8],
        "versionDenialReadback": re.findall(
            r"(?m)^MRK_BATCH_VERSION_DENIAL=instance=(true|false);read=(true|false);project=(true|false);observation=(true|false);discovery=(true|false);unchanged=true$",
            content,
        )[:4],
        "prepareMilestones": re.findall(
            r"(?m)^MRK_QUALIFIED_VERSION_MILESTONE=phase=([a-z-]{1,12});native=(true|false);checkout=(true|false);proposal=(true|false)$",
            content,
        )[:16],
        "prepareTerminal": re.findall(
            r"(?m)^MRK_QUALIFIED_VERSION_TERMINAL=effect=([a-z-]{1,12});journal=([a-z-]{1,20});original=(true|false);checkout=(true|false);proposal=(true|false);cancelled=(true|false);submitted=(true|false);unchanged=true$",
            content,
        )[:8],
        "failureSourceLines": sorted(set(map(int, re.findall(
            r"NormalAppUITests\.swift:(\d{1,5}):\s+(?:error|failed)", content))))[:15],
    }


VISUALS = {"initialization": "MRK-BATCH-initialization",
           "artifact-inspection": "MRK-BATCH-artifact-structure",
           "listing-copy": "MRK-BATCH-listing-consent"}


def export_visual(case, album, work, result_dir, env):
    label = VISUALS[case]
    stage = work / f"{case}-attachments"
    stage.mkdir(mode=0o700)
    output = run(["/usr/bin/xcrun", "xcresulttool", "export", "attachments", "--path", str(album),
                  "--output-path", str(stage), "--filter", label + "*"], env=env, timeout=25)
    if output.returncode != 0:
        return {"state": "export-failed", "returnCode": output.returncode}
    usable = [p for p in stage.glob("*.png") if p.is_file() and not p.is_symlink()]
    if len(usable) != 1 or usable[0].stat().st_size > 8 * 1024 * 1024:
        return {"state": "missing-or-ambiguous"}
    raw = usable[0].read_bytes()
    if not raw.startswith(bytes.fromhex("89504e470d0a1a0a")):
        return {"state": "invalid-image"}
    file = result_dir / (case + ".png")
    file.write_bytes(raw)
    return {"state": "present", "file": file.name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def execute_case(case, env, xctestrun, work, result_dir, identity):
    ident, method, rows = case
    result = dict(identity, case=ident, method=method, ledgerRows=rows, passed=False)
    start = time.monotonic()
    env = env.copy()
    verify = None
    try:
        if ident in FIXTURES:
            verify = FIXTURES[ident](work, env, result)
        elif ident in ("switch-drafts", "new-draft"):
            verify = workspace_fixture(work, env, result, blank=ident == "new-draft")
        album = work / f"{ident}.xcresult"
        limit = 300
        if ident == "ios-archive":
            env.pop("TEST_RUNNER_MRK_NORMAL_UI_CURRENT_ORDINARY")
            env["TEST_RUNNER_MRK_NORMAL_UI_CURRENT_IOS_TOOLS"] = "current-candidate-ios-tools-only-v1"
            limit = 900
        test = run([XCODE, "test-without-building", "-xctestrun", str(xctestrun), "-destination",
                    "platform=macOS,arch=arm64", "-destination-timeout", "15", "-resultBundlePath", str(album),
                    "-only-testing:" + TEST_PREFIX + method, "-parallel-testing-enabled", "NO",
                    "-test-timeouts-enabled", "YES", "-default-test-execution-time-allowance", str(limit),
                    "-maximum-test-execution-time-allowance", str(limit)], env=env, timeout=limit + 180)
        result.update(bounded_trace(test.stdout + "\n" + test.stderr, method, test.returncode))
        result["passed"] = test.returncode == 0 and result["explicitTestCasePassed"]
        if ident in VISUALS and album.is_dir():
            result["visualEvidence"] = export_visual(ident, album, work, result_dir, env)
        result["originalApplicationClosed"] = closed_application(env, settle_seconds=12)
        if not result["originalApplicationClosed"]:
            result["passed"] = False
        elif verify is not None:
            verify()
    except (OSError, ValueError, AssertionError, ImportError, subprocess.TimeoutExpired) as error:
        result["errorClass"] = type(error).__name__
        result["passed"] = False
    finally:
        result["elapsedSeconds"] = round(time.monotonic() - start, 1)
        (result_dir / f"{ident}.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
        print(f"{ident} {'pass' if result['passed'] else 'unverified'} {result['elapsedSeconds']}s", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binding", type=Path)
    parser.add_argument("media", type=Path)
    parser.add_argument("group", choices=GROUPS)
    opts = parser.parse_args()
    work = Path(os.environ["MRK_BATCH_WORK"]).resolve(strict=True)
    result_dir = work / "results"
    result_dir.mkdir(mode=0o700)
    (work / "evidence").mkdir(mode=0o700)
    temp = work / "xctest-tmp"
    temp.mkdir(mode=0o700)
    binding = json.loads(opts.binding.read_bytes())
    cases = GROUPS[opts.group]
    if binding["batchScope"] == "extension":
        cases = [case for case in cases if case[0] in EXTENSION_CASES[opts.group]]
    check(bool(cases), "test-group-empty")

    manifest_bytes = (opts.media / "RELEASE-MANIFEST.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    check(all(manifest.get(key) == binding[key] for key in
              ("sourceCommit", "sourceTree", "buildRun", "carrierRun", "carrierAttempt")), "media-binding")
    identity = {key: binding[key] for key in ("sourceCommit", "sourceTree", "buildRun", "carrierRun", "carrierAttempt")}
    identity.update(manifestSha256=hashlib.sha256(manifest_bytes).hexdigest(),
                    installPackageSha256=manifest["packages"]["Install.pkg"]["sha256"],
                    removePackageSha256=manifest["packages"]["Remove.pkg"]["sha256"],
                    harnessCommit=os.environ["GITHUB_SHA"], githubRun=os.environ["GITHUB_RUN_ID"],
                    githubAttempt=os.environ["GITHUB_RUN_ATTEMPT"], group=opts.group)
    summary = dict(identity, installInvocations=0, buildInvocations=0, outcomes={}, pending=[])
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": "/Users/runner", "USER": "runner",
           "LOGNAME": "runner", "TMPDIR": str(temp) + "/", "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8",
           "TZ": "UTC", "DEVELOPER_DIR": "/Applications/Xcode.app/Contents/Developer",
           "TEST_RUNNER_MRK_NORMAL_UI_HOSTED_JOB": "github-hosted-macos26-arm64",
           "TEST_RUNNER_MRK_NORMAL_UI_APPLICATION_SOURCE": binding["sourceCommit"],
           "TEST_RUNNER_MRK_NORMAL_UI_HARNESS_SOURCE": identity["harnessCommit"],
           "TEST_RUNNER_MRK_NORMAL_UI_CURRENT_ORDINARY": "current-candidate-ordinary-only-v1"}
    product = Path.cwd().resolve(strict=True)
    sys.path[:0] = [str(product / "src"), str(product)]
    try:
        check(closed_application(env), "occupied-app-before-install")
        if opts.group == "mobile-builds":
            version = run([XCODE, "-version"], env=env, timeout=15)
            sdk = run(["/usr/bin/xcrun", "--sdk", "iphoneos", "--show-sdk-version"], env=env, timeout=15)
            summary["verifiedAppleTools"] = {
                "xcode": version.stdout.splitlines()[:2],
                "iphoneosSdk": sdk.stdout.strip(),
            }
            check(version.returncode == sdk.returncode == 0 and
                  version.stdout.splitlines() == ["Xcode 26.3", "Build version 17C529"] and
                  sdk.stdout.strip() == "26.2", "required-apple-toolchain-unavailable")
        summary["installInvocations"] += 1
        install = run([sys.executable, "-I", "-B", "desktop/tools/macos_release_ui.py", "install",
                       str(opts.media), str(work), "--suite", "workspace"], env=env, timeout=260)
        summary["installReturn"] = install.returncode
        check(install.returncode == 0, "signed-install-required")
        installed = json.loads((work / "evidence/INSTALLED.json").read_bytes())
        check(installed["sourceCommit"] == identity["sourceCommit"]
              and installed["packageSha256"] == identity["installPackageSha256"]
              and installed["nativeSignaturesVerified"] is True, "installed-signature-required")
        summary["installedNativeSignaturesVerified"] = True
        summary["buildInvocations"] += 1
        project = Path("desktop/native/macos-normal-ui/MRKNormalAppUI.xcodeproj").resolve(strict=True)
        derived = work / "DerivedData"
        build = run([XCODE, "-project", str(project), "-scheme", "MRKNormalAppUI", "-configuration", "Debug",
                     "-destination", "platform=macOS,arch=arm64", "-destination-timeout", "15",
                     "-derivedDataPath", str(derived), "-jobs", "2", "-disableAutomaticPackageResolution",
                     "COMPILER_INDEX_STORE_ENABLE=NO", "build-for-testing"], env=env, timeout=240)
        summary["buildReturn"] = build.returncode
        if build.returncode:
            diagnostics = build.stdout + "\n" + build.stderr
            summary["buildDiagnostics"] = [
                {"line": int(line), "column": int(column), "message": message[:180]}
                for line, column, message in re.findall(
                    r"(?m)NormalAppUITests\.swift:(\d+):(\d+): error: ([^\r\n]+)", diagnostics
                )[:12]
            ]
            summary["buildMessages"] = [
                message[:180] for message in re.findall(r"(?m)^(?:xcodebuild: )?error: ([^\r\n]+)", diagnostics)[:6]
            ]
            summary["buildHost"] = run([XCODE, "-version"], env=env, timeout=12).stdout.splitlines()[:2]
        check(build.returncode == 0, "native-test-build-required")
        xctestrun, = (derived / "Build/Products").glob("MRKNormalAppUI_*.xctestrun")
        check(xctestrun.is_file() and not xctestrun.is_symlink(), "native-test-build-custody")
        for case in cases:
            check(closed_application(env), "retained-application-prevents-next-case")
            result = execute_case(case, env, xctestrun, work, result_dir, identity)
            summary["outcomes"][case[0]] = result["passed"]
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        summary["batchError"] = str(error) if type(error) is ValueError else type(error).__name__
    finally:
        summary["pending"] = [name for name, _, _ in cases if name not in summary["outcomes"]]
        (result_dir / "BATCH.json").write_text(json.dumps(summary, sort_keys=True, indent=2) + "\n")
        print(json.dumps(summary, sort_keys=True), flush=True)
    return int(bool(summary["pending"]) or not all(summary["outcomes"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
