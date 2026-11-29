"""Run the original credential-free XCTest against the exact, installed candidate."""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import shutil
import tempfile
import subprocess
import sys


CASES = {
    "fresh-config-ignore-conflict": ("testQualificationOriginalConfigurationIgnoreConflict", "project-test", False),
    "fresh-config-rollback": ("testQualificationOriginalConfigurationRollback", "project-test", False),
}
work = Path(os.environ["MRK_XCTEST_WORK"])
media = Path(sys.argv[1])
scenario = os.environ["MRK_XCTEST_CASE"]
method, marker, ios_tools = CASES[scenario]
protected = os.environ["MRK_SOURCE"]
harness = os.environ["GITHUB_SHA"]
assert re.fullmatch(r"[0-9a-f]{40}", harness) and protected != harness
manifest_bytes = (media / "RELEASE-MANIFEST.json").read_bytes()
manifest = json.loads(manifest_bytes)
assert (manifest["sourceCommit"], manifest["sourceTree"], manifest["buildRun"], manifest["carrierRun"], manifest["carrierAttempt"]) == (
    protected, os.environ["MRK_TREE"], os.environ["MRK_BUILD"], os.environ["MRK_CARRIER"], os.environ["MRK_CARRIER_ATTEMPT"])
result = {key: manifest[key] for key in ("sourceCommit", "sourceTree", "buildRun", "carrierRun")}
result.update(manifestSha256=hashlib.sha256(manifest_bytes).hexdigest(),
              packageSha256=manifest["packages"]["Install.pkg"]["sha256"],
              removeSha256=manifest["packages"]["Remove.pkg"]["sha256"], harnessCommit=harness,
              case=scenario, originalMethod=method, passed=False)


def run(arguments, *, env=None, timeout=600):
    return subprocess.run(arguments, env=env, capture_output=True, text=True, timeout=timeout)


def ignored_rule_fixture(env):
    original = work / "MRK Verification Android"
    temporary = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp")
    owned = Path(temporary.name).resolve(strict=True)
    assert owned.parent == Path("/private/tmp")
    os.chown(owned, -1, os.getgid())
    project = owned / "project"
    shutil.copytree(original, project)
    (project / ".gitignore").write_bytes(b"!/.mobile-release/\n")
    env["TEST_RUNNER_MRK_CONFIG_IGNORE_PROJECT"] = str(project)

    def facts():
        return {file.relative_to(project).as_posix(): (file.stat().st_ino, file.stat().st_mode,
                hashlib.sha256(file.read_bytes()).hexdigest())
                for file in project.rglob("*") if file.is_file()}

    before = facts()
    assert ".git/index" in before and ".git/HEAD" in before and ".git/refs/heads/main" in before
    def verify(owned_fixture=temporary):
        result["originalAllProjectBytesAndFileIdentitiesPreserved"] = facts() == before
        result["passed"] = result["passed"] and result["originalAllProjectBytesAndFileIdentitiesPreserved"]
        owned_fixture.cleanup()
    return verify


def rollback_fixture(env):
    checkout = Path.cwd().resolve(strict=True)
    source = checkout / "tests/desktop/test_configuration_crash_recovery.py"
    body = source.read_text().replace('"mrk-config-crash-"', '"mrk-normal-project-"')
    scope = {"__name__": "desktop_configuration_crash_fixture"}
    sys.path.insert(0, str(checkout / "src"))
    exec(compile(body, str(source), "exec"), scope)
    temporary = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp")
    owned = Path(temporary.name).resolve(strict=True)
    assert owned.parent == Path("/private/tmp")
    os.chown(owned, -1, os.getgid())
    project = owned / "configuration-replacement"
    originals = scope["_fixture"](project, "configuration")
    def facts(name):
        path = project / name
        item = path.stat()
        return path.read_bytes(), item.st_ino, item.st_mode
    before = {name: facts(name) for name in originals}
    child = '''import sys
from pathlib import Path
source = Path(sys.argv[1])
sys.path.insert(0, str(source.parents[2] / "src"))
body = source.read_text().replace('"mrk-config-crash-"', '"mrk-normal-project-"')
scope = {"__name__":"desktop_configuration_crash_fixture"}
exec(compile(body, str(source), "exec"), scope)
scope["_child"](Path(sys.argv[2]), "configuration", "crash-replacement")
'''
    killed = run([sys.executable, "-I", "-S", "-B", "-c", child, str(source), str(project)],
                 env=env, timeout=35)
    assert killed.returncode == -signal.SIGKILL
    assert (project / ".mobile-release-init/plan.json").is_file()
    assert any(facts(name)[0] != value[0] for name, value in before.items())
    result["realOriginalWriterCrashObserved"] = True
    env["TEST_RUNNER_MRK_CONFIG_RECOVERY_PROJECT"] = str(project)

    def verify(owned_fixture=temporary):
        private = [p for p in project.glob(".mobile-release-init*")]
        files = {p.relative_to(project).as_posix() for p in project.rglob("*") if p.is_file()}
        restored = files == set(before) and all(facts(name) == value for name, value in before.items())
        result["originalConfigurationIdentitiesRestored"] = restored
        result["configurationJournalRetired"] = not private
        result["passed"] = result["passed"] and restored and not private
        owned_fixture.cleanup()
    return verify


def exercise():
    (work / "evidence").mkdir(mode=0o700)
    install = run([sys.executable, "-I", "-B", "desktop/tools/macos_release_ui.py", "install", str(media), str(work), "--suite", "workspace"], timeout=260)
    result["installReturn"] = install.returncode
    if install.returncode:
        return
    installed = json.loads((work / "evidence/INSTALLED.json").read_bytes())
    assert installed["sourceCommit"] == protected and installed["packageSha256"] == result["packageSha256"]
    assert installed["nativeSignaturesVerified"] is True
    result["installedNativeSignaturesVerified"] = True
    temp = work / "xctest-tmp"
    temp.mkdir(mode=0o700)
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": "/Users/runner", "USER": "runner",
           "LOGNAME": "runner", "TMPDIR": str(temp) + "/", "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8",
           "TZ": "UTC", "DEVELOPER_DIR": "/Applications/Xcode.app/Contents/Developer",
           "TEST_RUNNER_MRK_NORMAL_UI_HOSTED_JOB": "github-hosted-macos26-arm64",
           "TEST_RUNNER_MRK_NORMAL_UI_APPLICATION_SOURCE": protected, "TEST_RUNNER_MRK_NORMAL_UI_HARNESS_SOURCE": harness}
    if ios_tools:
        env["TEST_RUNNER_MRK_NORMAL_UI_CURRENT_IOS_TOOLS"] = "current-candidate-ios-tools-only-v1"
    else:
        env["TEST_RUNNER_MRK_NORMAL_UI_CURRENT_ORDINARY"] = "current-candidate-ordinary-only-v1"
    verify_fixture = rollback_fixture(env) if scenario == "fresh-config-rollback" else ignored_rule_fixture(env)
    project = Path("desktop/native/macos-normal-ui/MRKNormalAppUI.xcodeproj").resolve(strict=True)
    derived = work / "DerivedData"
    xcode = "/usr/bin/xcodebuild"
    built = run([xcode, "-project", str(project), "-scheme", "MRKNormalAppUI", "-configuration", "Debug",
                 "-destination", "platform=macOS,arch=arm64", "-destination-timeout", "15",
                 "-derivedDataPath", str(derived), "-jobs", "2", "-disableAutomaticPackageResolution",
                 "COMPILER_INDEX_STORE_ENABLE=NO", "build-for-testing"], env=env)
    result["xctestBuildReturn"] = built.returncode
    if built.returncode:
        return
    bound, = list((derived / "Build/Products").glob("MRKNormalAppUI_*.xctestrun"))
    assert bound.is_file() and not bound.is_symlink()
    allowance = "900" if ios_tools else "300"
    checked = run([xcode, "test-without-building", "-xctestrun", str(bound), "-destination", "platform=macOS,arch=arm64",
                   "-destination-timeout", "15", "-resultBundlePath", str(work / (marker + ".xcresult")),
                   "-disableAutomaticPackageResolution", "-only-testing:MRKNormalAppUITests/NormalAppUITests/" + method,
                   "-parallel-testing-enabled", "NO", "-test-timeouts-enabled", "YES",
                   "-default-test-execution-time-allowance", allowance,
                   "-maximum-test-execution-time-allowance", allowance], env=env, timeout=int(allowance) + 280)
    text = checked.stdout + "\n" + checked.stderr
    result["xctestReturn"] = checked.returncode
    known_refusals = {"unable to scroll": "xctest-scroll", "no hittable point": "xctest-hit-test",
                      "unavailable main window": "original-window", "original case or stage deadline": "bound-deadline",
                      "window is not usable": "window-not-usable", "original sidebar item did not become": "sidebar-out-of-view",
                      "native service is unavailable": "native-service-unavailable", "app did not enter the foreground": "foreground-admission"}
    known_refusals.update({"lacks native entitlement": "ax-trust-missing", "lost its foreground process": "ax-owner-lost",
                           "original ax focused window unavailable": "ax-window-missing", "window title differed": "ax-window-title",
                           "heading identity is ambiguous": "ax-heading-ambiguous", "ax window scan exceeds": "ax-size-bound"})
    known_refusals.update({
        "expected native heading": "xctest-heading-missing",
        "native heading multiplicity": "xctest-heading-ambiguous",
        "expected heading description": "xctest-heading-caption-missing",
        "heading changed before bound readback": "xctest-heading-replaced",
    })
    result["xctestExactHeadingReads"] = len(re.findall(r"(?m)^MRK_QUALIFICATION_XCTEST_HEADING=exact$", text))
    result["nativeUniqueHeadingReads"] = len(re.findall(r"(?m)^MRK_QUALIFICATION_AX_HEADING=unique$", text))
    lowered = text.lower()
    result["boundedRefusalClasses"] = sorted({label for match, label in known_refusals.items() if match in lowered})
    result["failureSourceLines"] = sorted({int(n) for n in re.findall(r"NormalAppUITests\.swift:(\d{1,5}):\s+(?:error|failed)", text)})[:12]
    result["terminalPrepareFacts"] = re.findall(r"(?m)^MRK_QUALIFIED_VERSION_TERMINAL=(effect=(?:not-started|unchanged|rolled-back|committed|none);journal=(?:not-created|clean|recovery-required|none);original=(?:true|false);checkout=(?:true|false);proposal=(?:true|false);cancelled=(?:true|false);submitted=(?:true|false);unchanged=true)$", text)[:1]
    result["boundedWaitCoordinates"] = re.findall(r"(?m)^MRK_NORMAL_WAIT=v1;line=(\d{1,5});waiter=(completed|timed-out|other);matches=([0-5]);failures=([0-5]);nonAtomic=1$", text)[:15]
    result["reportedLaunchStages"] = re.findall(r"(?m)^MRK_NORMAL_PROJECT_LAUNCH_STAGE=([a-z-]{1,24})$", text)[:32]
    result["observedStages"] = re.findall(r"(?m)^MRK_NORMAL_PROJECT_STAGE=([a-z0-9-]{1,70});result=(started|passed|failed)", text)[:100]
    result["explicitTestCasePassed"] = bool(re.search(r"(?m)^Test Case .*" + method + r"\]' passed ", text))
    result["passed"] = checked.returncode == 0 and result["explicitTestCasePassed"]
    verify_fixture()


try:
    exercise()
except (OSError, ValueError, AssertionError, subprocess.TimeoutExpired) as error:
    result["errorKind"] = type(error).__name__
finally:
    (work / "NATIVE-XCTEST.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True), flush=True)
raise SystemExit(0 if result["passed"] else 1)
