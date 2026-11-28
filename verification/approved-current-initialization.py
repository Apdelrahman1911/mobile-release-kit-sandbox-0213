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


CASES = {"current-initialization": ("testCurrentReleaseInitialization", "project-test", False)}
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


def initialization_fixture(env):
    sys.path.insert(0, str(Path("src").resolve(strict=True)))
    from mobile_release.initialization_targets import prepare_input
    from mobile_release.config_payloads import prepare_edit_ignore

    project = work / "MRK Verification Android"
    config_path = "release/mobile-release.json"
    caller = ".github/workflows/mobile-preflight.yml"
    assert project.is_dir() and project.parent == work and not (project / ".github").exists()
    initial_config = (project / config_path).read_bytes()
    plan = prepare_input(json.loads(initial_config), "Apdelrahman1911/mobile-release-kit", protected)
    planned = {path: (prepare_edit_ignore((project / ".gitignore").read_bytes())[0] if at == 1 else plan.desired(at))
               for at, path in enumerate(plan.paths)}
    assert caller in planned and sum(path.startswith(".github/workflows/") for path in planned) == 4 and config_path in planned
    saved = work / "original-initialization-config.json"
    assert not saved.exists()

    def inventory():
        return {entry.relative_to(project).as_posix(): (hashlib.sha256(entry.read_bytes()).hexdigest(), entry.stat().st_ino)
                for entry in project.rglob("*") if entry.is_file() and ".git" not in entry.relative_to(project).parts}

    original = inventory()
    index = (project / ".git/index").read_bytes()
    env["TEST_RUNNER_MRK_CURRENT_INITIALIZATION_PROJECT"] = str(project)

    def verify():
        after = inventory()
        result["originalProjectFilesPreserved"] = all(after.get(path) == fact for path, fact in original.items() if path not in planned)
        result["originalGitIndexPreserved"] = (project / ".git/index").read_bytes() == index
        result["originalMovedConfigPreserved"] = saved.is_file() and saved.read_bytes() == initial_config
        result["expectedCreatedFiles"] = len(planned)
        customized = planned[caller] + b"\n# Preserved disposable customization.\n"
        facts = {**planned, caller: customized}
        result["exactPinnedConfigCallersMetadataAndIgnore"] = set(after) == set(original) | set(planned) and all(
            after[path][0] == hashlib.sha256(body).hexdigest() for path, body in facts.items())
        result["passed"] = result["passed"] and all(result[key] for key in (
            "originalProjectFilesPreserved", "originalGitIndexPreserved", "originalMovedConfigPreserved",
            "exactPinnedConfigCallersMetadataAndIgnore"))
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
    verify_initialization = initialization_fixture(env)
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
    verify_initialization()


try:
    exercise()
except (OSError, ValueError, AssertionError, subprocess.TimeoutExpired) as error:
    result["errorKind"] = type(error).__name__
finally:
    (work / "NATIVE-XCTEST.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True), flush=True)
raise SystemExit(0 if result["passed"] else 1)
