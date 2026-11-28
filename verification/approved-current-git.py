"""Run the original credential-free XCTest against the exact, installed candidate."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import zlib
import sys


CASES = {"current-git-create": ("testCurrentLocalBranchCreation", "project-test", False)}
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


def git_fixture(env):
    project = work / "MRK Verification Android"
    assert project.is_dir() and project.parent == work and (project / ".git").is_dir()
    git_env = {"PATH": "/usr/bin:/bin", "HOME": str(work), "GIT_OPTIONAL_LOCKS": "0",
               "GIT_CONFIG_NOSYSTEM": "1", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}

    def git(*args):
        return subprocess.check_output(["/usr/bin/git", "-C", str(project), *args], env=git_env, timeout=15).rstrip(b"\n")

    def refs():
        lines = git("for-each-ref", "--format=%(refname) %(objectname)").splitlines()
        return dict(row.split(b" ", 1) for row in lines)

    def files():
        return {entry.relative_to(project).as_posix(): hashlib.sha256(entry.read_bytes()).hexdigest()
                for entry in project.rglob("*") if entry.is_file() and ".git" not in entry.relative_to(project).parts}

    git("config", "--local", "user.name", "Fixture")
    git("config", "--local", "user.email", "fixture@example.invalid")
    assert git("remote") == b"" and git("symbolic-ref", "HEAD") == b"refs/heads/main"
    git("branch", "mrk-switch-fixture")
    original_head = git("rev-parse", "HEAD")
    before = refs()
    assert before == {b"refs/heads/main": original_head, b"refs/heads/mrk-switch-fixture": original_head}
    index = project / ".git/index"
    original_index = index.read_bytes()
    original_files = files()
    env["TEST_RUNNER_MRK_CURRENT_GIT_PROJECT"] = str(project)

    def verify():
        after = refs()
        result["originalProjectFilesPreserved"] = files() == original_files
        result["originalGitIndexPreserved"] = index.read_bytes() == original_index
        result["checkoutStayedMain"] = git("symbolic-ref", "HEAD") == b"refs/heads/main"
        result["workingTreeClean"] = git("status", "--porcelain=v1") == b""
        result["exactCreatedBranch"] = after == before | {b"refs/heads/mrk-created-fixture": original_head}
        result["originalRefsPreserved"] = all(after.get(name) == value for name, value in before.items())
        result["passed"] = result["passed"] and all(result[k] for k in (
            "originalProjectFilesPreserved", "originalGitIndexPreserved", "checkoutStayedMain",
            "workingTreeClean", "exactCreatedBranch", "originalRefsPreserved"))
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
    verify_git = git_fixture(env)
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
    result["failureSourceLines"] = sorted({int(line) for line in re.findall(r"NormalAppUITests\.swift:(\d{1,5}):\s+(?:error|failed)", text)})[:12]
    result["observedStages"] = re.findall(r"(?m)^MRK_NORMAL_PROJECT_STAGE=([a-z0-9-]{1,70});result=(started|passed|failed)", text)[:100]
    result["explicitTestCasePassed"] = bool(re.search(r"(?m)^Test Case .*" + method + r"\]' passed ", text))
    result["passed"] = checked.returncode == 0 and result["explicitTestCasePassed"]
    verify_git()


try:
    exercise()
except (OSError, ValueError, AssertionError, subprocess.TimeoutExpired) as error:
    result["errorKind"] = type(error).__name__
finally:
    (work / "NATIVE-XCTEST.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True), flush=True)
raise SystemExit(0 if result["passed"] else 1)
