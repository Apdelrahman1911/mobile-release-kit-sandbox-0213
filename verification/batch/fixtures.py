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
    source = fixture / 'لقطة.png'
    source.write_bytes(image)
    invalid = fixture / 'invalid.png'
    invalid_bytes = b'MRK disposable invalid PNG fixture'
    invalid.write_bytes(invalid_bytes)
    before = inventory(project)
    index = project / '.git/index'
    before_index = index.read_bytes()
    source_hash = hashlib.sha256(image).hexdigest()
    target = f'public/store/android/fr-FR/images/phoneScreenshots/image-01-{source_hash[:12]}.png'
    assert target not in before
    env['TEST_RUNNER_MRK_CURRENT_LISTING_PROJECT'] = str(project)
    env['TEST_RUNNER_MRK_CURRENT_LISTING_TARGET'] = target

    def verify(owned_fixture=temporary):
        after = inventory(project)
        result['originalProjectFilesPreserved'] = all(after.get(key) == value for key, value in before.items())
        result['originalGitIndexPreserved'] = index.read_bytes() == before_index
        result['originalSourceBytesPreserved'] = (hashlib.sha256(source.read_bytes()).hexdigest() == source_hash
                                                 and invalid.read_bytes() == invalid_bytes)
        result['copyByteIdentical'] = set(after) == set(before) | {target} and after.get(target) == source_hash
        if result['case'] == 'listing-invalid':
            result['passed'] = result['passed'] and after == before and result['originalGitIndexPreserved'] \
                and result['originalSourceBytesPreserved']
        elif result['passed']:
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
    if blank:
        unsupported = owned / "MRK Qualification Unsupported"
        unsupported.mkdir(mode=0o700)
        (unsupported / "README.md").write_text("This fixture has no mobile toolchain hints.\n")
        projects.append(unsupported)
        env["TEST_RUNNER_MRK_QUALIFICATION_WORKSPACE_UNSUPPORTED"] = str(unsupported)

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


def normalized_project(work):
    owned_fixture = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp", delete=False)
    path = Path(owned_fixture.name)
    assert path.parent == Path("/private/tmp") and path.resolve(strict=True) == path
    os.chown(path, -1, os.getgid())
    project = path / "project"
    shutil.copytree(work / "MRK Verification Android", project)
    return owned_fixture, project


def tree_inventory(project):
    return {entry.relative_to(project).as_posix(): (entry.stat().st_ino, entry.stat().st_mode,
            hashlib.sha256(entry.read_bytes()).hexdigest())
            for entry in project.rglob("*") if entry.is_file()}


def artifact_fixture(work, env, result):
    owned, project = normalized_project(work)
    source = Path("../sandbox/verification/signed-byte-inspection.aab").read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    assert 0 < len(source) < 128 * 1024 - 32
    assert digest == "8fbfde1d12213a8e92e4d014204bc46724c3978ff2c0029886ec411d14e070ac"
    inputs = project.parent / "artifact-sources"
    inputs.mkdir(mode=0o700)
    for name, value in (("signed", source), ("truncated", source[:128]), ("trailing", source + b"not an AAB entry")):
        (inputs / f"fixture-{name}.aab").write_bytes(value)
    before = tree_inventory(project), tree_inventory(inputs)
    result["genuineArtifactSha256"] = digest
    env["TEST_RUNNER_MRK_CURRENT_ARTIFACT_PROJECT"] = str(project)

    def verify():
        result["originalInputsAndProjectPreserved"] = (tree_inventory(project), tree_inventory(inputs)) == before
        result["passed"] = result["passed"] and result["originalInputsAndProjectPreserved"]
        owned.cleanup()
    return verify


def initialization_fixture(work, env, result):
    import json
    from mobile_release.config_payloads import prepare_edit_ignore
    from mobile_release.initialization_targets import prepare_input

    owned, project = normalized_project(work)
    pin = env["TEST_RUNNER_MRK_NORMAL_UI_APPLICATION_SOURCE"]
    draft = json.loads((project / "release/mobile-release.json").read_bytes())
    plan = prepare_input(draft, "Apdelrahman1911/mobile-release-kit", pin)
    expected = {path: (prepare_edit_ignore((project / ".gitignore").read_bytes())[0]
                       if index == 1 else plan.desired(index))
                for index, path in enumerate(plan.paths)}
    before = tree_inventory(project)
    unchanged = {key: value for key, value in before.items() if key not in expected}
    env["TEST_RUNNER_MRK_CURRENT_INITIALIZATION_PROJECT"] = str(project)

    def verify():
        if result["case"] == "initialization-pins":
            config = "release/mobile-release.json"
            parked = project.parent / "original-initialization-config.json"
            preserved = tree_inventory(project) == {name: facts for name, facts in before.items() if name != config}
            parked_original = parked.is_file() and not parked.is_symlink() and (
                parked.stat().st_ino, parked.stat().st_mode, hashlib.sha256(parked.read_bytes()).hexdigest()
            ) == before[config]
            result["noInvalidPinMutation"] = preserved and parked_original
            result["passed"] = result["passed"] and result["noInvalidPinMutation"]
            owned.cleanup()
            return

        def bytes_at(relative):
            path = project / relative
            if path.is_symlink() or not path.is_file():
                return None
            data = path.read_bytes()
            if relative == ".github/workflows/mobile-preflight.yml":
                return data.removesuffix(b"\n# Preserved disposable customization.\n")
            return data
        after = tree_inventory(project)
        result["exactPinnedConfigCallersMetadataAndIgnore"] = all(bytes_at(path) == value
                                                               for path, value in expected.items())
        result["onlyReviewedTargetsChanged"] = {key: value for key, value in after.items()
                                                if key not in expected} == unchanged
        exact_applied_plan = result["exactPinnedConfigCallersMetadataAndIgnore"]
        if result.get("sameParsedConfiguration") and result.get("pinnedToolkitSchema"):
            # The interactive review compares the exact JSON fields. Formatting
            # may differ, and every other target still requires exact bytes.
            exact_applied_plan = all(bytes_at(path) == value for path, value in expected.items()
                                     if path != "release/mobile-release.json")
        result["passed"] = result["passed"] and exact_applied_plan and result["onlyReviewedTargetsChanged"]
        owned.cleanup()
    return verify


def interrupted_version_fixture(work, env, result):
    import json
    from tests.desktop import test_saved_text_recovery as saved_text

    owned = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp", delete=False)
    parent = Path(owned.name)
    assert parent.parent == Path("/private/tmp") and parent.resolve(strict=True) == parent
    os.chown(parent, -1, os.getgid())
    project = saved_text._init_project(parent / "project", "version")
    before = tree_inventory(project)
    version_file = "public/version.properties"
    worker = Path(saved_text.__file__).resolve(strict=True)
    child = subprocess.run([sys.executable, "-I", "-S", "-B", str(worker), "--restart-child", str(project),
                            "release_version", "crash-replacement"], env=env, timeout=35, capture_output=True)
    assert child.returncode == -signal.SIGKILL and not child.stderr
    assert len(child.stdout) <= 65536
    assert [json.loads(line)["kind"] for line in child.stdout.splitlines()] == ["opened", "prepared"]
    journal = project / ".mobile-release-version"
    original = journal / "old-0"
    assert original.stat().st_ino == before[version_file][0]
    assert hashlib.sha256(original.read_bytes()).hexdigest() == before[version_file][2]
    assert hashlib.sha256((project / version_file).read_bytes()).hexdigest() != before[version_file][2]
    result["realWriterInterruptedAfterPublicReplacement"] = True
    env["TEST_RUNNER_MRK_RELEASE_RECOVERY_PROJECT"] = str(project)

    def verify():
        result["originalFileBytesModesAndIdentitiesRestored"] = tree_inventory(project) == before
        result["privateVersionJournalRetired"] = not any(project.glob(".mobile-release-version*"))
        result["passed"] = result["passed"] and result["originalFileBytesModesAndIdentitiesRestored"] \
            and result["privateVersionJournalRetired"]
        owned.cleanup()
    return verify


def git_init_fixture(work, env, result):
    owned = tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp", delete=False)
    directory = Path(owned.name)
    assert directory.parent == Path("/private/tmp") and directory.resolve(strict=True) == directory
    os.chown(directory, -1, os.getgid())
    project = directory / "project"
    shutil.copytree(work / "MRK Verification Android", project, ignore=shutil.ignore_patterns(".git"))
    assert not (project / ".git").exists()
    originals = tree_inventory(project)
    root_names = {entry.name for entry in project.iterdir()}
    env["TEST_RUNNER_MRK_BATCH_GIT_INIT_PROJECT"] = str(project)

    def verify():
        local = project / ".git"
        after = {name: row for name, row in tree_inventory(project).items() if not name.startswith(".git/")}
        result["originalUntrackedFilesPreserved"] = after == originals
        result["onlyExactEmptyGitMetadataCreated"] = (
            local.is_dir() and not local.is_symlink()
            and {entry.name for entry in project.iterdir()} == root_names | {".git"}
            and {entry.relative_to(local).as_posix() for entry in local.rglob("*")} ==
                {"HEAD", "config", "objects", "objects/info", "objects/pack", "refs", "refs/heads", "refs/tags"}
            and (local / "HEAD").read_bytes() == b"ref: refs/heads/main\n"
        )
        if result["onlyExactEmptyGitMetadataCreated"]:
            raw = subprocess.check_output(
                ["/usr/bin/git", "--no-optional-locks", "-C", str(project), "config", "--local", "--null", "--list"],
                env=env, timeout=15,
            )
            settings = dict(row.split(b"\n", 1) for row in raw.split(b"\0") if row)
            required = {b"core.repositoryformatversion": b"0", b"core.bare": b"false", b"core.logallrefupdates": b"true"}
            allowed = set(required) | {b"core.filemode", b"core.ignorecase", b"core.precomposeunicode"}
            result["onlyExactEmptyGitMetadataCreated"] = (
                set(settings) <= allowed and all(settings.get(key) == value for key, value in required.items())
            )
        result["passed"] = (result["passed"] and result["originalUntrackedFilesPreserved"]
                            and result["onlyExactEmptyGitMetadataCreated"])
        owned.cleanup()
    return verify


def git_write_fixture(work, env, result):
    owned, project = normalized_project(work)
    git = ["/usr/bin/git", "--no-optional-locks", "-C", str(project)]

    def read(*args):
        return subprocess.check_output([*git, *args], env=env, timeout=20)

    read("config", "--local", "user.name", "Release Fixture")
    read("config", "--local", "user.email", "fixture@example.invalid")
    version = "public/version.properties"
    same_tip = result["case"] == "git-switch-same-tip"
    initial_tip = read("rev-parse", "HEAD").strip()
    if same_tip:
        read("branch", "mrk-switch-fixture")
        expected_tip, expected_new = initial_tip, (project / version).read_bytes()
    else:
        read("switch", "-c", "mrk-switch-fixture")
        expected_new = b"VERSION_NAME=1.0.2\nBUILD_NUMBER=2\n"
        (project / version).write_bytes(expected_new)
        read("add", "--", version)
        read("commit", "-m", "Disposable target version")
        expected_tip = read("rev-parse", "HEAD").strip()
        # Keep the tracked file's ordinary mode inside the private parent.
        subprocess.check_output([*git, "switch", "main"], env=env, timeout=20, umask=0o022)
        assert (project / version).stat().st_mode & 0o777 == 0o644 and expected_tip != initial_tip
    assert read("status", "--porcelain=v1") == b""
    result["targetHasSameCommitBeforeSwitch"] = same_tip
    tracked = read("ls-files", "-z").decode().rstrip("\x00").split("\x00")
    initial_files = {name: (project / name).read_bytes() for name in tracked}
    initial_index = (project / ".git/index").read_bytes()
    expected_files = {**initial_files, version: expected_new}
    env["TEST_RUNNER_MRK_BATCH_GIT_WRITE_PROJECT"] = str(project)
    mode = {"git-recover": "recover", "git-branches": "recover", "git-rename": "rename", "git-switch": "switch", "git-switch-same-tip": "switch"}.get(result["case"], "all")
    env["TEST_RUNNER_MRK_BATCH_GIT_WRITE_MODE"] = mode
    end_refs = {b"refs/heads/mrk-switch-fixture": expected_tip}
    if mode == "recover":
        end_refs.update({b"refs/heads/main": initial_tip, b"refs/heads/mrk-created-fixture": initial_tip})
        end_head = b"refs/heads/main"
        expected_files = initial_files
    elif mode == "rename":
        end_refs[b"refs/heads/mrk-renamed-fixture"] = initial_tip
        end_head = b"refs/heads/mrk-renamed-fixture"
        expected_files = initial_files
    elif mode == "switch":
        end_refs[b"refs/heads/main"] = initial_tip
        end_head = b"refs/heads/mrk-switch-fixture"
    else:
        end_refs.update({b"refs/heads/mrk-created-fixture": initial_tip, b"refs/heads/mrk-renamed-fixture": initial_tip})
        end_head = b"refs/heads/mrk-switch-fixture"

    def verify():
        observed_refs = dict(row.split(maxsplit=1) for row in read("for-each-ref",
                             "--format=%(refname) %(objectname)", "refs/heads").splitlines())
        result["originalBranchAndIndexPreservedIfUnchanged"] = (
            read("symbolic-ref", "HEAD") == b"refs/heads/main\n"
            and observed_refs == {b"refs/heads/main": initial_tip, b"refs/heads/mrk-switch-fixture": expected_tip}
            and (project / ".git/index").read_bytes() == initial_index
            and {name: (project / name).read_bytes() for name in tracked} == initial_files
        )
        result["exactCurrentAndBranchReferences"] = (
            read("symbolic-ref", "HEAD").strip() == end_head and observed_refs == end_refs)
        result["exactTrackedBytesAndCleanIndex"] = (
            read("status", "--porcelain=v1") == b"" and read("diff", "--cached", "HEAD") == b""
            and tracked == read("ls-files", "-z").decode().rstrip("\x00").split("\x00")
            and {name: (project / name).read_bytes() for name in tracked} == expected_files)
        result["retainedFixedGitLockNames"] = sorted(path.relative_to(project / ".git").as_posix()
                                                        for path in (project / ".git").rglob("*.lock"))
        result["passed"] = (result["passed"] and result["exactCurrentAndBranchReferences"]
                            and result["exactTrackedBytesAndCleanIndex"])
        owned.cleanup()
    return verify


def git_index_commit_fixture(work, env, result):
    owned, project = normalized_project(work)
    git = ["/usr/bin/git", "--no-optional-locks", "-C", str(project)]

    def read(*args):
        return subprocess.check_output([*git, *args], env=env, timeout=20)

    relative = "public/version.properties"
    before = read("rev-parse", "HEAD").strip()
    assert read("status", "--porcelain=v1") == b""
    expected = b"VERSION_NAME=1.0.3\nBUILD_NUMBER=3\n"
    (project / relative).write_bytes(expected)
    env["TEST_RUNNER_MRK_BATCH_GIT_INDEX_PROJECT"] = str(project)

    def verify():
        result["exactCleanLocalCommit"] = (
            read("symbolic-ref", "HEAD") == b"refs/heads/main\n"
            and read("log", "-1", "--format=%P").strip() == before
            and read("log", "-1", "--format=%an|%ae|%s").strip()
            == b"Release Fixture|fixture@example.invalid|Disposable verified commit"
            and read("diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").strip() == relative.encode()
            and read("show", "HEAD:" + relative) == (project / relative).read_bytes() == expected
            and read("status", "--porcelain=v1") == b"" and read("remote") == b""
        )
        result["passed"] = result["passed"] and result["exactCleanLocalCommit"]
        owned.cleanup()
    return verify
