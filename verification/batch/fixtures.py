"""Only synthetic disposable hosted projects. Verify on-disk effects independently of XCTest."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import zlib

def ignored_rule_fixture(work, env, result):
    original = work / "MRK Verification Android"
    temporary = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp", delete=False)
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


def rollback_fixture(work, env, result):
    checkout = Path.cwd().resolve(strict=True)
    source = checkout / "tests/desktop/test_configuration_crash_recovery.py"
    body = source.read_text().replace('"mrk-config-crash-"', '"mrk-normal-project-"')
    scope = {"__name__": "desktop_configuration_crash_fixture"}
    sys.path.insert(0, str(checkout / "src"))
    exec(compile(body, str(source), "exec"), scope)
    temporary = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp", delete=False)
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
    killed = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", child, str(source), str(project)],
                 env=env, timeout=35, capture_output=True)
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


def listing_fixture(work, env, result):
    def inventory(folder):
        return {entry.relative_to(folder).as_posix(): hashlib.sha256(entry.read_bytes()).hexdigest()
                for entry in folder.rglob('*') if entry.is_file() and '.git' not in entry.relative_to(folder).parts}

    original = work / 'MRK Verification Android'
    assert original.is_dir() and original.parent == work
    temporary = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp", delete=False)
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


def git_fixture(work, env, result):
    original = work / "MRK Verification Android"
    temporary = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp", delete=False)
    owned = Path(temporary.name).resolve(strict=True)
    assert owned.parent == Path("/private/tmp")
    os.chown(owned, -1, os.getgid())
    project = owned / "project"
    shutil.copytree(original, project)
    version = project / "public/version.properties"
    assert version.read_bytes() == b"VERSION_NAME=1.0.0\nBUILD_NUMBER=1\n"
    version.write_bytes(b"VERSION_NAME=1.0.1\nBUILD_NUMBER=1\n")
    (project / "qa-untracked.txt").write_bytes(b"PRIVATE-TEST-FIXTURE-CONTENT-WITHHELD\n")
    expected_ref = (project / ".git" / "refs" / "heads" / "main").read_text().strip()
    assert re.fullmatch(r"[a-f0-9]{40}", expected_ref)
    env["TEST_RUNNER_MRK_READ_ONLY_GIT_PROJECT"] = str(project)
    env["TEST_RUNNER_MRK_READ_ONLY_GIT_HEAD"] = expected_ref[:12]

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


def workspace_fixture(work, env, result, *, blank):
    original = work / "MRK Verification Android"
    temporary = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp", delete=False)
    owned = Path(temporary.name).resolve(strict=True)
    os.chown(owned, -1, os.getgid())
    projects = [owned / "MRK Qualification Alpha", owned / "MRK Qualification Beta"]
    for path in projects:
        shutil.copytree(original, path)
        if blank:
            (path / "release/mobile-release.json").unlink()

    def snapshot(path):
        return {item.relative_to(path).as_posix(): (item.lstat().st_ino, item.lstat().st_mode,
                hashlib.sha256(item.read_bytes()).hexdigest() if item.is_file() and not item.is_symlink() else None)
                for item in path.rglob("*")}

    before = [snapshot(path) for path in projects]
    env["TEST_RUNNER_MRK_QUALIFICATION_WORKSPACE_ALPHA"] = str(projects[0])
    env["TEST_RUNNER_MRK_QUALIFICATION_WORKSPACE_BETA"] = str(projects[1])

    def verify(owned_fixture=temporary):
        result["exactProjectFilesUnchanged"] = [snapshot(path) for path in projects] == before
        result["passed"] = result["passed"] and result["exactProjectFilesUnchanged"]
        owned_fixture.cleanup()

    return verify
