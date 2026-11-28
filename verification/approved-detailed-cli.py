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


CASES = {
    "cli-manual-prepare": ("testCurrentManualVersionPrepare", "project-test", False),
    "current-navigation": ("testCurrentWorkspaceNavigation", "project-test", False),
    "current-listing-copy": ("testCurrentListingImageCopy", "project-test", False),
    "local-edits-images": ("testSyntheticProjectLocalEditsAndImages", "project-test", False),
    "persistence": ("testSyntheticPersistentCredentials", "persistence-test", False),
    "saved-offline-checks": ("testSyntheticProjectSavedOfflineChecks", "saved-checks-test", False),
    "saved-release-evidence": ("testSyntheticProjectSavedReleaseEvidence", "release-evidence-test", False),
    "workflow-refusal": ("testSyntheticProjectManagedWorkflowRefusal", "workflow-refusal-test", False),
    "ios-unsigned-archive": ("testSyntheticProjectUnsignedIOSArchive", "ios-unsigned-archive-test", True),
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


def listing_fixture(env):
    def inventory(folder):
        return {entry.relative_to(folder).as_posix(): hashlib.sha256(entry.read_bytes()).hexdigest()
                for entry in folder.rglob('*') if entry.is_file() and '.git' not in entry.relative_to(folder).parts}

    project = work / 'MRK Verification Android'
    assert project.is_dir() and project.parent == work
    fixture = work / 'listing-source'
    fixture.mkdir(mode=0o700)
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    width, height = 1080, 1920
    pixels = (b'\x00' + b'\x24\x6a\xa8' * width) * height
    image = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
    image += chunk(b'IDAT', zlib.compress(pixels, level=6)) + chunk(b'IEND', b'')
    source = fixture / '01.png'
    source.write_bytes(image)
    target = 'public/store/android/fr-FR/images/phoneScreenshots/01.png'
    before = inventory(project)
    index = project / '.git/index'
    before_index = index.read_bytes()
    source_hash = hashlib.sha256(image).hexdigest()
    assert target not in before
    env['TEST_RUNNER_MRK_CURRENT_LISTING_PROJECT'] = str(project)

    def verify():
        after = inventory(project)
        result['originalProjectFilesPreserved'] = all(after.get(key) == value for key, value in before.items())
        result['originalGitIndexPreserved'] = index.read_bytes() == before_index
        result['originalSourceBytesPreserved'] = hashlib.sha256(source.read_bytes()).hexdigest() == source_hash
        result['copyByteIdentical'] = set(after) == set(before) | {target} and after.get(target) == source_hash
        if result['passed']:
            result['passed'] = all(result[key] for key in ('originalProjectFilesPreserved', 'originalGitIndexPreserved',
                                                            'originalSourceBytesPreserved', 'copyByteIdentical'))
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
    verify_listing = listing_fixture(env) if scenario == "current-listing-copy" else None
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
    pattern = r"(?m)^MRK_NORMAL_CLI_VERSION=cut=(status|projects|version-edit-prepare|version-edit-status);exit=([0-9]{1,3});kind=([a-z-]{1,32});phase=([a-z-]{1,16});error=([a-z_]{1,24})$"
    result["originalCliTransitions"] = list(dict.fromkeys(re.findall(pattern, text)))[:16]
    result["failureSourceLines"] = sorted({int(line) for line in re.findall(r"NormalAppUITests\.swift:(\d{1,5}):\s+(?:error|failed)", text)})[:12]
    result["observedStages"] = re.findall(r"(?m)^MRK_NORMAL_PROJECT_STAGE=([a-z0-9-]{1,70});result=(started|passed|failed)", text)[:100]
    result["explicitTestCasePassed"] = bool(re.search(r"(?m)^Test Case .*" + method + r"\]' passed ", text))
    result["passed"] = checked.returncode == 0 and result["explicitTestCasePassed"]
    if verify_listing:
        verify_listing()


try:
    exercise()
except (OSError, ValueError, AssertionError, subprocess.TimeoutExpired) as error:
    result["errorKind"] = type(error).__name__
finally:
    (work / "NATIVE-XCTEST.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True), flush=True)
raise SystemExit(0 if result["passed"] else 1)
