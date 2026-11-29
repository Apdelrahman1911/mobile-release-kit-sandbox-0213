"""Run the original credential-free XCTest against the exact, installed candidate."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import struct
import shutil
import tempfile
import zlib


CASES = {
    "current-listing-copy": ("testCurrentListingImageCopy", "project-test", False),
    "saved-offline": ("testQualificationSavedOfflineOriginal", "project-test", False),
    "installed-inventory": ("testQualificationInstallationInventory", "project-test", False),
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

    original = work / 'MRK Verification Android'
    assert original.is_dir() and original.parent == work
    temporary = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp")
    owned = Path(temporary.name).resolve(strict=True)
    assert owned.parent == Path("/private/tmp") and owned.name.startswith("mrk-normal-project-")
    os.chown(owned, -1, os.getgid())
    project = owned / "project"
    shutil.copytree(original, project)
    fixture = owned / 'listing-source'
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

    def verify(owned_fixture=temporary):
        after = inventory(project)
        result['originalProjectFilesPreserved'] = all(after.get(key) == value for key, value in before.items())
        result['originalGitIndexPreserved'] = index.read_bytes() == before_index
        result['originalSourceBytesPreserved'] = hashlib.sha256(source.read_bytes()).hexdigest() == source_hash
        result['copyByteIdentical'] = set(after) == set(before) | {target} and after.get(target) == source_hash
        if result['passed']:
            result['passed'] = all(result[key] for key in ('originalProjectFilesPreserved', 'originalGitIndexPreserved',
                                                            'originalSourceBytesPreserved', 'copyByteIdentical'))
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
