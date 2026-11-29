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

from fixtures import git_fixture, ignored_rule_fixture, listing_fixture, rollback_fixture, workspace_fixture

GROUPS = {
    "workspace": [
        ("picker", "testQualificationPickerCancelThenOpen", ["W05"]),
        ("navigation", "testQualificationFreshTenRouteReadback", ["W01"]),
        ("config-save", "testQualificationFreshReviewedConfigurationApply", ["W11", "W12"]),
        ("config-ignore", "testQualificationOriginalConfigurationIgnoreConflict", ["W12"]),
        ("config-rollback", "testQualificationOriginalConfigurationRollback", ["W12", "R02"]),
        ("switch-drafts", "testQualifiedWorkspaceDrafts", ["W07", "W08"]),
        ("new-draft", "testQualifiedWorkspaceStartDraft", ["W09"]),
        ("listing-copy", "testCurrentListingImageCopy", ["M04"]),
    ],
    "local-operations": [
        ("menus", "testQualifiedShellMenus", ["W04"]),
        ("guidance", "testQualifiedCurrentGuidance", ["W03", "W17"]),
        ("inventory", "testQualificationInstallationInventory", ["I16"]),
        ("tools", "testQualificationXcodeDiagnostics", ["T01", "T04"]),
        ("offline", "testQualificationSavedOfflineOriginal", ["T05"]),
        ("cli-grant", "testCurrentGuidedWorkspaceAndCli", ["C02", "C03", "C04"]),
        ("cli-prepare", "testCurrentManualVersionPrepare", ["C14"]),
        ("local-git", "testQualificationOriginalLocalGitRead", ["G01", "G05"]),
        ("workflow-refusal", "testSyntheticProjectManagedWorkflowRefusal", ["G13", "G14"]),
    ],
    "isolated-vault": [
        ("idle-recovery", "testQualificationIdleRecoveryOriginal", ["R02", "R05"]),
        ("vault-records", "testQualifiedVaultRecordReadback", ["V01", "V02", "V03", "V04", "V08"]),
    ],
}

FIXTURES = {
    "config-ignore": ignored_rule_fixture,
    "config-rollback": rollback_fixture,
    "listing-copy": listing_fixture,
    "local-git": git_fixture,
}

XCODE = "/usr/bin/xcodebuild"
TEST_PREFIX = "MRKNormalAppUITests/NormalAppUITests/"
PRODUCT_PROCESSES = r"[/](mrk-macos-entry|mobile-release-kit-desktop|mrk-desktop-core)( |$)"
CONTROL_STAGES = re.compile(r"(?m)^MRK_BATCH_CONTROL=([a-z-]{1,32})$")
STAGES = re.compile(r"(?m)^MRK_NORMAL_PROJECT_STAGE=([a-z0-9-]{1,70});result=(started|passed|failed)")
CHECKS = re.compile(r"(?m)^MRK_NORMAL_WAIT=v1;line=(\d{1,5});waiter=(completed|timed-out|other);matches=([0-5]);failures=([0-5]);nonAtomic=1$")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def run(arguments, *, env, timeout):
    return subprocess.run(arguments, env=env, timeout=timeout, capture_output=True, text=True)


def closed_application(env):
    observed = run(["/usr/bin/pgrep", "-f", PRODUCT_PROCESSES], env=env, timeout=10)
    check(observed.returncode in (0, 1), "process-inventory-unavailable")
    return observed.returncode == 1


def bounded_trace(content, method, returncode):
    passed = bool(re.search(r"(?m)^Test Case .*" + re.escape(method) + r"\]' passed ", content))
    return {
        "xctestReturn": returncode,
        "explicitTestCasePassed": passed,
        "observedStages": STAGES.findall(content)[:160],
        "controlObservations": CONTROL_STAGES.findall(content)[:64],
        "nativeWaits": CHECKS.findall(content)[:40],
        "launchStages": re.findall(r"(?m)^MRK_NORMAL_PROJECT_LAUNCH_STAGE=([a-z-]{1,24})$", content)[:32],
        "failureSourceLines": sorted(set(map(int, re.findall(
            r"NormalAppUITests\.swift:(\d{1,5}):\s+(?:error|failed)", content))))[:15],
    }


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
        test = run([XCODE, "test-without-building", "-xctestrun", str(xctestrun), "-destination",
                    "platform=macOS,arch=arm64", "-destination-timeout", "15", "-resultBundlePath", str(album),
                    "-only-testing:" + TEST_PREFIX + method, "-parallel-testing-enabled", "NO",
                    "-test-timeouts-enabled", "YES", "-default-test-execution-time-allowance", "300",
                    "-maximum-test-execution-time-allowance", "300"], env=env, timeout=480)
        result.update(bounded_trace(test.stdout + "\n" + test.stderr, method, test.returncode))
        result["passed"] = test.returncode == 0 and result["explicitTestCasePassed"]
        result["originalApplicationClosed"] = closed_application(env)
        if not result["originalApplicationClosed"]:
            result["passed"] = False
        elif verify is not None:
            verify()
    except (OSError, ValueError, AssertionError, subprocess.TimeoutExpired) as error:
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
    try:
        check(closed_application(env), "occupied-app-before-install")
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
        check(build.returncode == 0, "native-test-build-required")
        xctestrun, = (derived / "Build/Products").glob("MRKNormalAppUI_*.xctestrun")
        check(xctestrun.is_file() and not xctestrun.is_symlink(), "native-test-build-custody")
        for case in GROUPS[opts.group]:
            check(closed_application(env), "retained-application-prevents-next-case")
            result = execute_case(case, env, xctestrun, work, result_dir, identity)
            summary["outcomes"][case[0]] = result["passed"]
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        summary["batchError"] = str(error) if type(error) is ValueError else type(error).__name__
    finally:
        summary["pending"] = [name for name, _, _ in GROUPS[opts.group] if name not in summary["outcomes"]]
        (result_dir / "BATCH.json").write_text(json.dumps(summary, sort_keys=True, indent=2) + "\n")
        print(json.dumps(summary, sort_keys=True), flush=True)
    return int(bool(summary["pending"]) or not all(summary["outcomes"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
