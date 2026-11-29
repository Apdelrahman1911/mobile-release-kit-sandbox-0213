"""Run the original credential-free XCTest against the exact, installed candidate."""
import hashlib
import json
import os
import plistlib
from pathlib import Path
import re
import subprocess
import sys


CASES = {
    "initialization-native": ("testCurrentReleaseInitialization", "project-test", False),
    "git-create-native": ("testCurrentLocalBranchCreation", "project-test", False),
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
    fixture = work / "MRK Verification Android"
    assert fixture.resolve(strict=True) == fixture and fixture.is_dir() and not fixture.is_symlink()
    git = ["/usr/bin/git", "--no-optional-locks", "-C", str(fixture)]
    index = fixture / ".git/index"
    assert index.is_file() and not index.is_symlink()
    index_digest = hashlib.sha256(index.read_bytes()).hexdigest()
    def fixture_tree():
        return {file.relative_to(fixture).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
                for file in fixture.rglob("*") if file.is_file()
                and ".git" not in file.relative_to(fixture).parts}
    if scenario == "git-create-native":
        for action in (["config","--local","user.name","Fixture"], ["config","--local","user.email","fixture@example.invalid"],
                       ["branch","mrk-switch-fixture","HEAD"]):
            assert run(git+action, env=env, timeout=15).returncode==0
        original = fixture_tree()
        original_head = run(git+["rev-parse","HEAD"], env=env, timeout=15).stdout
        assert re.fullmatch(r"[0-9a-f]{40}\n",original_head)
    else:
        sys.path.insert(0, str(Path("src").resolve(strict=True)))
        from mobile_release.config_payloads import prepare_edit_ignore
        from mobile_release.initialization_targets import prepare_input
        draft = json.loads((fixture/"release/mobile-release.json").read_bytes())
        plan = prepare_input(draft, "Apdelrahman1911/mobile-release-kit", protected)
        expected_bytes = {path:(prepare_edit_ignore((fixture/".gitignore").read_bytes())[0] if index==1
                                else plan.desired(index)) for index,path in enumerate(plan.paths)}
    env_key = "MRK_CURRENT_INITIALIZATION_PROJECT" if scenario == "initialization-native" else "MRK_CURRENT_GIT_PROJECT"
    plan = plistlib.loads(bound.read_bytes())
    target = plan["MRKNormalAppUITests"]
    assert isinstance(target["EnvironmentVariables"], dict)
    target["EnvironmentVariables"][env_key] = str(fixture)
    env["TEST_RUNNER_" + env_key] = str(fixture)
    confined = bound.with_name("MRKNormalAppUI_qualification.xctestrun")
    with confined.open("xb") as stream:
        plistlib.dump(plan, stream)
    allowance = "300"
    checked = run([xcode, "test-without-building", "-xctestrun", str(confined), "-destination", "platform=macOS,arch=arm64",
                   "-destination-timeout", "15", "-resultBundlePath", str(work / (marker + ".xcresult")),
                   "-disableAutomaticPackageResolution", "-only-testing:MRKNormalAppUITests/NormalAppUITests/" + method,
                   "-parallel-testing-enabled", "NO", "-test-timeouts-enabled", "YES",
                   "-default-test-execution-time-allowance", allowance,
                   "-maximum-test-execution-time-allowance", allowance], env=env, timeout=int(allowance) + 280)
    text = checked.stdout + "\n" + checked.stderr
    result["xctestReturn"] = checked.returncode
    result["failureSourceLines"] = sorted({int(n) for n in re.findall(r"NormalAppUITests\.swift:(\d{1,5}):\s+(?:error|failed)", text)})[:12]
    result["terminalPrepareFacts"] = re.findall(r"(?m)^MRK_QUALIFIED_VERSION_TERMINAL=(effect=(?:not-started|unchanged|rolled-back|committed|none);journal=(?:not-created|clean|recovery-required|none);original=(?:true|false);checkout=(?:true|false);proposal=(?:true|false);cancelled=(?:true|false);submitted=(?:true|false);unchanged=true)$", text)[:1]
    result["boundedWaitCoordinates"] = re.findall(r"(?m)^MRK_NORMAL_WAIT=v1;line=(\d{1,5});waiter=(completed|timed-out|other);matches=([0-5]);failures=([0-5]);nonAtomic=1$", text)[:15]
    result["reportedLaunchStages"] = re.findall(r"(?m)^MRK_NORMAL_PROJECT_LAUNCH_STAGE=([a-z-]{1,24})$", text)[:32]
    result["observedStages"] = re.findall(r"(?m)^MRK_NORMAL_PROJECT_STAGE=([a-z0-9-]{1,70});result=(started|passed|failed)", text)[:100]
    result["explicitTestCasePassed"] = bool(re.search(r"(?m)^Test Case .*" + method + r"\]' passed ", text))
    result["originalGitIndexPreserved"] = index.is_file() and hashlib.sha256(index.read_bytes()).hexdigest()==index_digest
    if scenario == "git-create-native":
        refs = dict(line.split(" ",1) for line in
                    run(git+["for-each-ref","--format=%(refname) %(objectname)"],env=env,timeout=15).stdout.splitlines())
        tip = original_head.strip()
        result["originalRefsPreserved"] = refs.get("refs/heads/main")==refs.get("refs/heads/mrk-switch-fixture")==tip
        result["exactCreatedBranch"] = refs=={f"refs/heads/{name}":tip for name in
                                             ("main","mrk-switch-fixture","mrk-created-fixture")}
        result["originalProjectFilesPreserved"] = original == fixture_tree()
        result["workingTreeClean"] = run(git+["status","--porcelain=v1"],env=env,timeout=15).stdout==""
        result["checkoutStayedMain"] = run(git+["symbolic-ref","HEAD"],env=env,timeout=15).stdout=="refs/heads/main\n"
        invariant = all(result[key] for key in ("originalRefsPreserved","originalProjectFilesPreserved",
                        "workingTreeClean","checkoutStayedMain","exactCreatedBranch"))
    else:
        def observed(relative):
            file = fixture/relative
            if file.is_symlink() or not file.is_file():
                return None
            value = file.read_bytes()
            if relative==".github/workflows/mobile-preflight.yml":
                value = value.removesuffix(b"\n# Preserved disposable customization.\n")
            return value
        invariant = all(observed(relative)==body for relative,body in expected_bytes.items())
        result["exactPinnedConfigCallersMetadataAndIgnore"] = invariant
    result["passed"] = checked.returncode == 0 and result["explicitTestCasePassed"] and result["originalGitIndexPreserved"] and invariant


try:
    exercise()
except (OSError, ValueError, AssertionError, subprocess.TimeoutExpired) as error:
    result["errorKind"] = type(error).__name__
finally:
    (work / "NATIVE-XCTEST.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True), flush=True)
raise SystemExit(0 if result["passed"] else 1)
