"""Compare signed-app Git writes with an independent read-only Git tool."""

from pathlib import Path
import subprocess

from fixtures import git_index_commit_fixture, git_init_fixture, git_write_fixture, tree_inventory
from macos_release_ui import need, until


def create_branch_field(ui, selector):
    rename = ui.command("element.find", selector={**selector, "within": {"label": "Rename current local branch"}})
    excluded = {node["id"] for node in rename["nodes"]}
    fields = ui.command("element.find", selector=selector)
    fields["nodes"] = [node for node in fields["nodes"] if node["id"] not in excluded]
    return ui.original_node("create-branch-field", fields)


def initialize_local(ui, work, result, choose_project):
    variables = {}
    verify = git_init_fixture(work, variables, result)
    project = Path(variables["TEST_RUNNER_MRK_BATCH_GIT_INIT_PROJECT"])
    git = project / ".git"
    baseline = tree_inventory(project)
    setup = "Set up local Git"
    writer = "Local Git action status"
    changes = "Local Git changes"
    try:
        choose_project(ui, project)
        ui.page("GitHub")
        ui.click("Connect", category="radiobutton", region="GitHub tasks")
        def press(label, region):
            selector = ui.selector(label, category="button", enabled=True, region=region)
            ui.scroll_to(selector, None)
            ui.node(label, category="button", region=region, enabled=True, actionable=True)
            ui.click(label, category="button", region=region)

        press("Check local Git actions", writer)

        def review():
            press("Review Git setup", setup)
            try:
                button = ui.observe_label("Create local repository", role="button", timeout=12)
            except AssertionError:
                press("Check action", writer)
                button = ui.observe_label("Create local repository", role="button", timeout=26)
            need(not button["enabled"] and not git.exists() and tree_inventory(project) == baseline,
                 "initialization-changed-files-before-explicit-consent")

        review()
        press("Close review, keep draft", writer)
        until(lambda: not ui.command("element.find", selector={"label": "Create local repository", "role": "button"})["nodes"],
              18, "cancelled-original-git-review-still-visible")
        need(tree_inventory(project) == baseline and not git.exists(), "cancelled-git-setup-changed-files")
        result["cancelledEmptyRepositoryReviewWithoutMutation"] = True
        review()
        ui.check_review_box("I reviewed this folder. Create only its empty local Git repository.", contains=True)
        press("Create local repository", "Review local Git initialization")
        try:
            ui.observe_label("Local repository created", role="heading", timeout=14)
        except AssertionError:
            press("Check action", writer)
            ui.observe_label("Local repository created", role="heading", timeout=25)
        result["nativeEmptyRepositoryCreationConfirmed"] = True
        need((git / "HEAD").read_bytes() == b"ref: refs/heads/main\n" and not (git / "index").exists(),
             "git-init-changed-exact-head-or-created-index")
        ui.click("Check local Git access", category="button")
        press("Refresh changes", changes)
        ui.observe_label("Local Git read finished", role="heading")
        need(not ui.command("element.find", selector={"label": "Review Git setup", "role": "button", "enabled": True})["nodes"],
             "existing-repository-offered-repeat-initialization")
        result["originalRepositoryReadAndRepeatInitializationRefused"] = True
        result["passed"] = True
    finally:
        verify()


def local_commit(ui, work, result, choose_project):
    variables = {}
    verify = git_index_commit_fixture(work, variables, result)
    project = Path(variables["TEST_RUNNER_MRK_BATCH_GIT_INDEX_PROJECT"])
    relative = "public/version.properties"
    command = ["/usr/bin/git", "--no-optional-locks", "-C", str(project)]

    def read(*args):
        return subprocess.check_output([*command, *args], timeout=12)

    path = project / relative
    index = project / ".git/index"
    original = path.read_bytes()
    before = read("rev-parse", "HEAD")
    original_refs = read("for-each-ref", "refs/heads")
    action = "Create this local commit"
    changes = "Local Git changes"
    writer = "Local Git action status"
    try:
        # Prepare only a disposable test input. The actual commit goes through
        # the ordinary signed app's review and separate consent.
        read("add", "--", relative)
        staged_bytes = index.read_bytes()
        need(read("show", ":" + relative) == original, "local-commit-fixture-index")
        choose_project(ui, project)
        ui.page("GitHub")
        ui.click("Connect", category="radiobutton", region="GitHub tasks")
        ui.click("Check local Git access", category="button")
        ui.observe_label("Local Git reader available", role="heading")
        ui.click("Refresh changes", category="button", region=changes)
        ui.observe_label("Local Git read finished", role="heading")
        ui.click("Check local Git actions", category="button", region=changes)

        if not ui.command("element.find", selector={"label": "Commit message", "role": "textarea"})["nodes"]:
            ui.click("Create a local commit", category="disclosuretriangle", contains=True, region=changes)
        ui.click("Commit message", category="textarea", region=changes)
        ui.keys("command", "a")
        ui.command("text.insert", text="Disposable verified commit")
        ui.edit("Author name", "Release Fixture", region=changes)
        ui.edit("Author email", "fixture@example.invalid", region=changes)

        def review():
            ui.click("Review complete commit", category="button", region=changes)
            try:
                ready = ui.observe_label(action, role="button", timeout=15)
            except AssertionError:
                ui.click("Check action", category="button", region=writer)
                ready = ui.observe_label(action, role="button", timeout=30)
            need(not ready["enabled"], "local-commit-enabled-without-consent")

        review()
        ui.click("Close review, keep draft", category="button", region=writer)
        need(read("rev-parse", "HEAD") == before and read("for-each-ref", "refs/heads") == original_refs
             and index.read_bytes() == staged_bytes and path.read_bytes() == original,
             "denied-local-commit-changed-original")
        result["cancelPreservedOriginal"] = True
        review()
        ui.check_review_box("I reviewed all listed files", contains=True)
        ui.click(action, category="button")
        try:
            ui.observe_label("Local commit created", role="heading", timeout=18)
        except AssertionError:
            ui.click("Check action", category="button", region=writer)
            ui.observe_label("Local commit created", role="heading", timeout=25)
        result["passed"] = True
    finally:
        result["originalCheckoutPreserved"] = read("symbolic-ref", "HEAD") == b"refs/heads/main\n"
        result["workingBytesPreserved"] = path.read_bytes() == original
        verify()


def branch_mutations(ui, work, result, choose_project, menu, lane="all"):
    variables = {}
    verify = git_write_fixture(work, variables, result)
    project = Path(variables["TEST_RUNNER_MRK_BATCH_GIT_WRITE_PROJECT"])
    version = project / "public/version.properties"
    index = project / ".git/index"
    original_bytes = version.read_bytes()
    original_index = index.read_bytes()

    def observe_git(*args):
        return subprocess.check_output(["/usr/bin/git", "--no-optional-locks", "-C", str(project), *args], timeout=12)

    original_head = observe_git("rev-parse", "HEAD")
    original_refs = observe_git("for-each-ref", "refs/heads")
    target = "mrk-switch-fixture"
    created = "mrk-created-fixture"
    renamed = "mrk-renamed-fixture"
    changes = "Local Git changes"

    def check_original():
        need(observe_git("symbolic-ref", "HEAD") == b"refs/heads/main\n", "original-git-checkout-changed")
        need(observe_git("for-each-ref", "refs/heads") == original_refs, "original-git-refs-changed")
        need(index.read_bytes() == original_index and version.read_bytes() == original_bytes, "original-git-bytes-changed")

    def go_git():
        choose_project(ui, project)
        ui.page("GitHub")
        ui.click("Connect", category="radiobutton", region="GitHub tasks")
        ui.click("Check local Git access", category="button")
        ui.node("Local Git reader available", category="heading")
        ui.click("Check local Git actions", category="button", region=changes)

    def reload():
        ui.click("Refresh changes", category="button", region=changes)
        ui.observe_label("Local Git read finished", role="heading", timeout=55)
        selector = {"label": "Read local branches", "role": "button"}
        if not ui.command("element.find", selector=selector)["nodes"]:
            ui.click("Local branches", category="disclosuretriangle", contains=True, region=changes)
        ui.click("Read local branches", category="button")
        ui.observe_label(target, contains=True)


    def review(button, action, region=None):
        ui.click(button, category="button", region=region)
        # Native preparation may remain in flight, and its eventual disabled
        # Apply can be outside the visible WebKit viewport. Read the complete
        # original window until the exact Apply is mounted. No action is sent.
        try:
            node = ui.observe_label(action, role="button", timeout=20)
        except AssertionError:
            pending = ui.observe_label("Check action", role="button", timeout=10)
            need(pending["enabled"], "original-git-status-control-disabled")
            ui.click("Check action", category="button", region="Local Git action status")
            result["originalReviewStatusChecked"] = True
            node = ui.observe_label(action, role="button", timeout=35)
        need(not node["enabled"], "git-action-enabled-before-original-consent")

    def approve(checkbox, action, outcome, *, verify_index=None):
        ui.check_review_box(checkbox, contains=True)
        if lane in {"git-rename", "git-switch", "git-switch-same-tip"}:
            selector = {"label": action, "role": "button", "enabled": True}
            ui.scroll_to(selector, None)
            nodes = ui.command("element.find", selector=selector)
            _, target = ui.original_node(action, nodes)
            bounds = target.get("bounds") or {}
            need(target["visible"] and bounds.get("width", 0) >= 20 and bounds.get("height", 0) >= 12,
                 "confirmed-git-action-is-not-actionable")
            ui.command("pointer.click", x=bounds["x"] + bounds["width"] // 2,
                       y=bounds["y"] + bounds["height"] // 2, settle="fast",
                       settle_timeout_ms=2000, return_diff=True)
            result["confirmedOriginalWriteControlInvoked"] = True
        else:
            ui.click(action, category="button")
        if verify_index is not None:
            # Check the real Git bytes independently of renderer settlement.
            # A pending status cannot turn this into a repeated Apply.
            until(verify_index, 18, "approved-index-effect-not-observed")
        try:
            ui.observe_label(outcome, role="heading", timeout=18)
        except AssertionError:
            pending = ui.observe_label("Check action", role="button", timeout=10)
            need(pending["enabled"], "original-git-status-control-disabled")
            ui.click("Check action", category="button", region="Local Git action status")
            result["originalApplyStatusChecked"] = True
            try:
                ui.observe_label(outcome, role="heading", timeout=30)
            except AssertionError:
                if lane in {"git-rename", "git-switch", "git-switch-same-tip"}:
                    try:
                        details = ui.command("element.find", selector={"label": "Action details", "role": "disclosuretriangle",
                                                                         "within": {"label": "Local Git action status"}})["nodes"]
                        if len(details) == 1 and details[0].get("text") != "True":
                            ui.click("Action details", category="disclosuretriangle", region="Local Git action status")
                    except Exception:
                        if ui.ownership_conflict:
                            raise
                    original = ui.command("tree.snapshot", format="full", limit=800)["nodes"]
                    owners = [n["id"] for n in original if n.get("name") == "Local Git action status"]
                    if len(owners) == 1:
                        prefix = owners[0] + "."
                        result["retainedOriginalGitWriteReceipt"] = [
                            {"role": n["role"], "text": n["text"] or n["name"]}
                            for n in original if n["id"].startswith(prefix) and
                            n["role"] in ("heading", "statictext") and (n["text"] or n["name"])
                        ][:35]
                raise

    def refresh_changes():
        until(lambda: ui.observe_label("Refresh changes", role="button", timeout=5)["enabled"],
              22, "original-git-refresh-never-became-enabled")
        ui.click("Refresh changes", category="button", region=changes)
        ui.observe_label("Local Git read finished", role="heading", timeout=55)

    check_original()
    result["originalRefsAndIndexReadBack"] = True
    modified = original_bytes.replace(b"BUILD_NUMBER=1", b"BUILD_NUMBER=3")
    need(modified != original_bytes, "fixture-staging-version-unchanged")
    if lane == "unstage":
        # This is fixture setup before opening Desktop's selected project. The
        # resulting unstage remains a real, explicitly approved Desktop write.
        version.write_bytes(modified)
        observe_git("add", "--", "public/version.properties")
        need(observe_git("show", ":public/version.properties") == modified, "prestaged-fixture-content-differs")
        result["exactPreStagedFixture"] = True
    try:
        go_git()
        if lane == "all":
            version.write_bytes(modified)
            refresh_changes()
            ui.check_review_box("Select public/version.properties")
            review("Review files to stage", "Stage these files", changes)
            result["stageDisabledBeforeConsent"] = True
            ui.click("Close review, keep draft", category="button", region=changes)
            need(observe_git("diff", "--cached", "--name-only") == b"" and version.read_bytes() == modified,
                 "cancelled-stage-changed-index")
            result["stageCancelPreservedIndex"] = True
            review("Review files to stage", "Stage these files", changes)
            def staged_bytes():
                verified = (observe_git("diff", "--cached", "--name-only") == b"public/version.properties\n" and
                            observe_git("show", ":public/version.properties") == modified and version.read_bytes() == modified)
                if verified:
                    result["exactStage"] = True
                return verified

            approve("I reviewed all listed files, including any contents not shown here.", "Stage these files",
                    "Selected files staged", verify_index=staged_bytes)
            result["stageTerminalObserved"] = True
        if lane in {"all", "unstage"}:
            refresh_changes()
            _, unstage = ui.node("Review files to unstage", category="button", region=changes)
            if not unstage["enabled"]:
                ui.check_review_box("Select public/version.properties")
            review("Review files to unstage", "Unstage these files", changes)
            def unstaged_bytes():
                verified = (observe_git("diff", "--cached", "--name-only") == b"" and version.read_bytes() == modified
                            and observe_git("rev-parse", "HEAD") == original_head)
                if verified:
                    result["exactUnstage"] = True
                return verified

            approve("I reviewed all listed files, including any contents not shown here.", "Unstage these files",
                    "Selected files unstaged", verify_index=unstaged_bytes)
            result["unstageTerminalObserved"] = True
            version.write_bytes(original_bytes)
            need(observe_git("status", "--porcelain=v1") == b"", "switch-fixture-not-clean")
            if lane == "unstage":
                return

        reload()
        need(observe_git("for-each-ref", "refs/heads") == original_refs, "read-changed-original-ref-roster")
        result["refsReadWithoutChanges"] = True
        if lane == "git-rename":
            ui.edit("New local branch name", renamed, region="Rename current local branch")
            review("Review branch rename", "Rename this local branch", "Rename current local branch")
            approve("I reviewed the old and new names.", "Rename this local branch", "Local branch renamed")
            result["passed"] = True
            return
        if lane in {"git-switch", "git-switch-same-tip"}:
            menu(ui, "Local branch", target)
            selected = ui.observe_label(target, contains=True)
            need(selected is not None, "selected-branch-not-observed")
            review("Review branch switch", "Switch to this local branch", "Switch local branch")
            approve("I reviewed the target branch and listed content changes.", "Switch to this local branch",
                    "Local branch switched")
            result["passed"] = True
            return
        # The create field is the only same-named input outside the rename section.
        selector = {"label": "New local branch name", "role": "textfield"}
        _, anchor = ui.reveal("Read local branches", category="button", enabled=True)
        position = anchor["bounds"]
        x = position["x"] + position["width"] // 2
        y = position["y"] + position["height"] // 2
        for _ in range(12):
            snapshot, field = create_branch_field(ui, selector)
            if field["visible"]:
                break
            raw_bounds = field.get("raw_bounds")
            delta = -5 if raw_bounds and raw_bounds["y"] < y else 5
            ui.command("pointer.scroll", x=x, y=y, dy=delta)
        need(field["visible"] and field["enabled"], "original-create-field-not-actionable")
        ui.command("element.click", snapshot_id=snapshot, id=field["id"])
        ui.keys("command", "a")
        ui.command("text.insert", text=created)
        review("Review new local branch", "Create this local branch", changes)
        ui.click("Close review, keep draft", category="button", region=changes)
        need(observe_git("for-each-ref", "refs/heads") == original_refs, "cancel-created-a-ref")
        result["branchCancelPreservedRefs"] = True
        review("Review new local branch", "Create this local branch", changes)
        approve("I reviewed this name and starting commit", "Create this local branch", "Local branch created")
        need(observe_git("symbolic-ref", "HEAD") == b"refs/heads/main\n" and
             observe_git("rev-parse", "refs/heads/" + created) == original_head and version.read_bytes() == original_bytes,
             "branch-create-changed-checkout")
        result["exactBranchCreate"] = True
        if lane == "branches":
            result["passed"] = True
            return
        reload()
        ui.edit("New local branch name", renamed, region="Rename current local branch")
        review("Review branch rename", "Rename this local branch", "Rename current local branch")
        approve("I reviewed the old and new names.", "Rename this local branch", "Local branch renamed")
        need(observe_git("symbolic-ref", "HEAD") == b"refs/heads/mrk-renamed-fixture\n" and
             observe_git("rev-parse", "HEAD") == original_head and version.read_bytes() == original_bytes,
             "branch-rename-changed-commit-or-files")
        result["exactBranchRename"] = True
        reload()
        menu(ui, "Local branch", target)
        review("Review branch switch", "Switch to this local branch", "Switch local branch")
        approve("I reviewed the target branch and listed content changes.", "Switch to this local branch", "Local branch switched")
        until(lambda: version.read_bytes() == b"VERSION_NAME=1.0.2\nBUILD_NUMBER=2\n", 8, "branch-target-bytes-not-installed")
        result["passed"] = True
    finally:
        result["checkedOutRefAtEnd"] = observe_git("symbolic-ref", "HEAD").decode().strip()
        result["originalIndexBytesPreserved"] = index.read_bytes() == original_index
        result["originalRefsPreserved"] = observe_git("for-each-ref", "refs/heads") == original_refs
        verify()
        if lane == "unstage":
            result["passed"] = bool(result.get("unstageTerminalObserved") and result["originalRefsPreserved"]
                                    and result["checkedOutRefAtEnd"] == "refs/heads/main")
