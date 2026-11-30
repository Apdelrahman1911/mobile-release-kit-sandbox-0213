"""Review one published synthetic provisioning envelope in a fresh installed Vault."""

import base64
import json
import os
from pathlib import Path
import stat
import re
import tempfile

from fixtures import tree_inventory
from macos_release_ui import need, until


def exercise(ui, work, result, *, pick, select, native_pick, restart=None, denied_permissions=False):
    spec = Path("desktop/native/macos-normal-ui/MRKNormalAppUITests/Fixtures/normal-persistence-v1.json")
    data = json.loads(spec.read_bytes())["files"]
    with tempfile.TemporaryDirectory(prefix="mrk-normal-project-", dir="/private/tmp") as directory:
        root = Path(directory).resolve(strict=True)
        project = root / "project"
        os.chown(root, -1, os.getgid())
        selected = root / "sources/synthetic.mobileprovision"
        for name, fixture in data.items():
            if name.startswith("project/") or name == "sources/synthetic.mobileprovision":
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(base64.b64decode(fixture, validate=True))
        before = tree_inventory(project)
        original_profile = selected.read_bytes()
        vault = Path.home() / "Library/Application Support/dev.mobile-release-kit.desktop/credential-vault-v1"
        need(not os.path.lexists(vault), "fresh-vault-must-have-no-existing-records")
        pick(ui, project)
        ui.page("Signing & accounts")
        button = "Open encrypted vault"
        visible = ui.command("element.find", selector={"label": button, "role": "button"})["nodes"]
        if len(visible) != 1 or not visible[0]["enabled"]:
            ui.click("Check storage status", category="button")
        ui.click(button, category="button")
        ui.observe_label("Encrypted vault · uninitialized", contains=True)
        ui.click("Review vault initialization…", category="button")
        ui.observe_label("Create a new encrypted vault?", contains=True)
        ui.click("Create encrypted vault", category="button")
        ui.observe_label("Encrypted vault · unlocked", contains=True)
        previous = tree_inventory(vault)
        result["freshEmptyVaultInitialized"] = True

        def select_ready(label, value):
            def menu_state():
                selector = {"label": label, "role": "popupbutton"}
                nodes = ui.command("element.find", selector=selector)["nodes"]
                if len(nodes) != 1:
                    return None
                state = nodes[0]
                if state["enabled"] or value in (state.get("text"), state.get("value")):
                    return state
                return None
            if not menu_state():
                status = ui.observe_label("Check storage status", role="button", timeout=10)
                if status["enabled"]:
                    ui.click("Check storage status", category="button")
            state = until(menu_state, 25, "original-vault-menu-did-not-settle-" + label)
            if value not in (state.get("text"), state.get("value")):
                select(ui, label, value)
                until(lambda: (menu_state() or {}).get("text") == value or
                      (menu_state() or {}).get("value") == value, 15, "vault-menu-choice-did-not-settle-" + label)

        select_ready("Platform", "iOS")
        stage = ui.observe_label("Release stage", role="popupbutton")
        need("Candidate / internal testing" in (stage.get("text"), stage.get("value")),
             "disposable-scope-no-longer-original-candidate-stage")
        result["originalCandidateStageReadBack"] = True

        select_ready("Input purpose", "Build / signing only")
        select_ready("Where will Store operations run?", "This computer (local credentials)")
        ui.click("Submit current context", category="button")
        ui.observe_label("Context submitted · not yet policy-validated", contains=True)
        result["exactNewIOSInputContextSubmitted"] = True
        select_ready("What would you like to provide?", "Apple provisioning profile")
        select_ready("New or replacement copy?", "Save a new encrypted record")
        ui.click("Select file…", category="button", region="Where your keys are kept controls")
        native_pick(ui, "Choose a signing or iOS build-input file", selected)
        ui.edit("Vault label (optional)", "Synthetic profile check")
        ui.click("Prepare private review", category="button")
        ui.observe_label("Save this encrypted input?", contains=True)
        ui.observe_label("CMS envelope only", contains=True)
        need(tree_inventory(vault) == previous and tree_inventory(project) == before,
             "synthetic-profile-changed-files-before-consent")
        result["syntheticOriginalEnvelopeReviewedWithoutMutation"] = True
        ui.click("Save encrypted copy", category="button")
        result["oneExactEncryptedSaveSubmitted"] = True
        row = "Private input · Apple provisioning profile · item 1 · Synthetic profile check"
        try:
            ui.reveal(row, category="group")
        except Exception:
            if ui.ownership_conflict:
                raise
            ui.click("Check storage status", category="button")
            ui.reveal(row, category="group")
        ui.reveal("Not assigned to the current draft", contains=True, region=row)
        after = tree_inventory(vault)
        new_members = set(after) - set(previous)
        need(new_members and all(stat.S_IMODE((vault / entry).stat().st_mode) == 0o600 and
             original_profile not in (vault / entry).read_bytes() for entry in new_members),
             "fresh-profile-ciphertext-or-file-modes-not-proven")
        need(selected.read_bytes() == original_profile and tree_inventory(project) == before,
             "profile-save-changed-original-or-project")
        result["unassignedRevisionAndPrivateCiphertextObserved"] = True

        ui.click("Assess and assign…", category="button", region=row)
        ui.observe_label("Assign this record to the submitted context?", contains=True)
        need(tree_inventory(vault) == after, "new-profile-assigned-before-consent")
        ui.click("Assign to this context", category="button")
        try:
            ui.observe_label("Assigned to current submitted context", contains=True, timeout=15)
        except AssertionError:
            ui.click("Check storage status", category="button")
            ui.observe_label("Assigned to current submitted context", contains=True, timeout=25)
        need(tree_inventory(vault) == after and tree_inventory(project) == before,
             "assigning-synthetic-profile-changed-ciphertext-or-source")
        result["separateExactProfileAssignmentObserved"] = True
        ui.click("Lock vault…", category="button")
        ui.click("Lock vault", category="button", region="Confirm private-input lock")
        try:
            ui.observe_label("Storage closed", contains=True, timeout=15)
        except AssertionError:
            ui.click("Check storage status", category="button")
            ui.observe_label("Storage closed", contains=True, timeout=25)
        need(tree_inventory(vault) == after, "lock-changed-encrypted-record")
        result["closedOriginalVaultWithSameCiphertext"] = True
        ui.click("Open encrypted vault", category="button")
        ui.observe_label("Encrypted vault · locked", contains=True)
        ui.click("Unlock vault", category="button")
        ui.observe_label("Encrypted vault · unlocked", contains=True)
        ui.reveal(row, category="group")
        ui.reveal("Not assigned to the current draft", contains=True, region=row)
        need(tree_inventory(vault) == after and tree_inventory(project) == before,
             "same-reopened-fresh-vault-ciphertext-not-preserved")
        result["sameFreshEncryptedRevisionReopenedWithoutAssignment"] = True
        if denied_permissions:
            ui.click("Lock vault…", category="button")
            ui.click("Lock vault", category="button", region="Confirm private-input lock")
            try:
                ui.observe_label("Storage closed", contains=True, timeout=15)
            except AssertionError:
                ui.click("Check storage status", category="button")
                ui.observe_label("Storage closed", contains=True, timeout=25)
            records = [vault / name for name in new_members if re.fullmatch(r"record-[0-9a-f]{32}", name)]
            need(len(records) == 1 and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
                 and Path.home() == Path("/Users/runner"), "not-a-fresh-disposable-owned-vault")
            record = records[0]
            state = record.lstat()
            need(stat.S_ISREG(state.st_mode) and stat.S_IMODE(state.st_mode) == 0o600 and state.st_uid == os.getuid(),
                 "not-the-owned-original-synthetic-record")
            try:
                record.chmod(0)
                ui.click("Open encrypted vault", category="button")
                try:
                    ui.observe_label("Unlock vault", role="button", timeout=8)
                    ui.click("Unlock vault", category="button")
                except AssertionError:
                    pass
                ui.observe_label("vault’s original files or authenticated data could not be validated", contains=True)
                need(not ui.command("element.find", selector={"label": "Assess and assign…", "role": "button", "enabled": True})["nodes"],
                     "inaccessible-record-unexpectedly-became-assignable")
                result["inaccessibleSyntheticRecordRefusedWithoutFallback"] = True
            finally:
                record.chmod(0o600)
                need(tree_inventory(vault) == after and tree_inventory(project) == before,
                     "refused-open-replaced-or-mutated-synthetic-vault")
            ui.click("Check storage status", category="button")
            if not ui.command("element.find", selector={"label": "Unlock vault", "role": "button", "enabled": True})["nodes"]:
                ui.click("Open encrypted vault", category="button")
            ui.click("Unlock vault", category="button")
            ui.observe_label("Encrypted vault · unlocked", contains=True)
            ui.reveal(row, category="group")
            need(tree_inventory(vault) == after and tree_inventory(project) == before,
                 "original-synthetic-record-not-preserved-after-permissions-restored")
            result["restoredPermissionsReopenedExactOriginalSyntheticRecord"] = True
        if restart:
            select_ready("Platform", "iOS")
            select_ready("Input purpose", "Build / signing only")
            ui.click("Submit current context", category="button")
            ui.observe_label("Context submitted · not yet policy-validated", contains=True)
            ui.observe_label("Backup and restore are unavailable in this build", contains=True)
            need(not ui.observe_label("Back up…", role="button")["enabled"] and
                 not ui.observe_label("Restore a backup…", role="button")["enabled"] and
                 tree_inventory(vault) == after and tree_inventory(project) == before,
                 "unqualified-backup-exposed-action-or-changed-the-original")
            result["unqualifiedBackupAndRestoreRefusedWithoutMutation"] = True
            restart(result)
            if not ui.command("element.find", selector={"label": project.name, "role": "heading"})["nodes"]:
                pick(ui, project)
            ui.project_name = project.name
            ui.page("Signing & accounts")
            ui.click("Open encrypted vault", category="button")
            ui.observe_label("Encrypted vault · locked", contains=True)
            ui.click("Unlock vault", category="button")
            ui.observe_label("Encrypted vault · unlocked", contains=True)
            ui.reveal(row, category="group")
            need(tree_inventory(vault) == after and tree_inventory(project) == before,
                 "original-synthetic-record-did-not-survive-restart")
            result["freshProfileCiphertextSurvivedOrdinaryRestart"] = True
            select_ready("Platform", "iOS")
            select_ready("Input purpose", "Build / signing only")
            ui.click("Submit current context", category="button")
            ui.observe_label("Context submitted · not yet policy-validated", contains=True)
            ui.reveal("Not assigned to the current draft", contains=True, region=row)
            ui.click("Assess and assign…", category="button", region=row)
            ui.observe_label("Assign this record to the submitted context?", contains=True)
            need(tree_inventory(vault) == after and tree_inventory(project) == before,
                 "reassessing-reopened-profile-changed-original-files")
            ui.click("Discard review", category="button", region="Explicit private-input review")
            ui.reveal("Not assigned to the current draft", contains=True, region=row)
            need(tree_inventory(vault) == after and tree_inventory(project) == before,
                 "discarded-reassessment-changed-original-profile")
            result["reopenedOriginalProfileReassessedWithoutAssignment"] = True
        result["passed"] = True


def empty_lifecycle(ui, work, result, *, pick, restart):
    project = (work / "MRK Verification Android").resolve(strict=True)
    before = tree_inventory(project)
    vault = Path.home() / "Library/Application Support/dev.mobile-release-kit.desktop/credential-vault-v1"
    need(not os.path.lexists(vault), "empty-vault-fixture-already-exists")

    def open_vault():
        ui.page("Signing & accounts")
        button = "Open encrypted vault"
        if not ui.observe_label(button, role="button")["enabled"]:
            ui.click("Check storage status", category="button")
        ui.click(button, category="button")

    pick(ui, project)
    open_vault()
    ui.observe_label("Encrypted vault · uninitialized", contains=True)
    ui.click("Review vault initialization…", category="button")
    ui.observe_label("Create a new encrypted vault?", contains=True)
    ui.click("Discard review", category="button", region="Explicit private-input review")
    ui.observe_label("Storage closed", contains=True)
    need(not os.path.lexists(vault / "vault-header") and tree_inventory(project) == before,
         "declined-empty-vault-initialization-changed-files")
    result["discardPreservedUninitializedVault"] = True
    open_vault()
    ui.observe_label("Encrypted vault · uninitialized", contains=True)
    ui.click("Review vault initialization…", category="button")
    ui.observe_label("Create a new encrypted vault?", contains=True)
    ui.click("Create encrypted vault", category="button")
    ui.observe_label("Encrypted vault · unlocked", contains=True)

    def owned_empty_state():
        controls = {"vault-lock": 0, "initialization-reservation": 48, "vault-header": 104}
        folder = vault.lstat()
        need(stat.S_ISDIR(folder.st_mode) and stat.S_IMODE(folder.st_mode) == 0o700
             and folder.st_uid == os.getuid(), "empty-vault-directory-not-owned")
        need({path.name for path in vault.iterdir()} == controls.keys(), "unexpected-empty-vault-roster")
        records = {}
        for name, length in controls.items():
            with os.fdopen(os.open(vault / name, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                info = os.fstat(stream.fileno())
                need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
                     and info.st_dev == folder.st_dev and stat.S_IMODE(info.st_mode) == 0o600
                     and info.st_size == length, "empty-vault-file-custody-" + name)
                records[name] = (info.st_ino, stream.read(length + 1))
        return folder.st_ino, records

    original = owned_empty_state()
    result["createdExactOwnedEmptyVault"] = True
    ui.click("Lock vault…", category="button")
    ui.click("Lock vault", category="button", region="Confirm private-input lock")
    ui.observe_label("Storage closed", contains=True)
    need(owned_empty_state() == original, "empty-vault-lock-changed-inventory")
    restart(result)
    if not ui.command("element.find", selector={"label": project.name, "role": "heading"})["nodes"]:
        pick(ui, project)
    ui.project_name = project.name
    open_vault()
    ui.observe_label("Encrypted vault · locked", contains=True)
    ui.click("Unlock vault", category="button")
    ui.observe_label("Encrypted vault · unlocked", contains=True)
    need(owned_empty_state() == original and tree_inventory(project) == before,
         "empty-vault-restart-and-unlock-changed-original-files")
    result["originalEmptyVaultInodesAndBytesSurvivedQuitAndUnlock"] = True
    result["passed"] = True
