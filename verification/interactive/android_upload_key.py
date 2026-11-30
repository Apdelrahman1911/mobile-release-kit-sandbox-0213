"""Use the signed app to generate a never-published disposable Android upload key."""

from pathlib import Path
import stat

from fixtures import tree_inventory
from macos_release_ui import need


def exercise(ui, work, result, *, pick, select):
    project = (work / "MRK Verification Android").resolve(strict=True)
    before = tree_inventory(project)
    vault = Path.home() / "Library/Application Support/dev.mobile-release-kit.desktop/credential-vault-v1"
    need(not vault.exists(), "fresh-upload-key-journey-requires-an-unused-vault")
    pick(ui, project)
    ui.page("Signing & accounts")
    if not ui.observe_label("Open encrypted vault", role="button")["enabled"]:
        ui.click("Check storage status", category="button")
    ui.click("Open encrypted vault", category="button")
    ui.observe_label("Encrypted vault · uninitialized", contains=True)
    ui.click("Review vault initialization…", category="button")
    ui.observe_label("Create a new encrypted vault?", contains=True)
    ui.click("Create encrypted vault", category="button")
    ui.observe_label("Encrypted vault · unlocked", contains=True)
    baseline = tree_inventory(vault)
    result["freshDisposableVaultOpened"] = True
    select(ui, "Platform", "Android")
    select(ui, "Input purpose", "Build / signing only")
    ui.click("Submit current context", category="button")
    ui.observe_label("Context submitted · not yet policy-validated", contains=True)
    result["exactAndroidContextSubmitted"] = True
    ui.click("Check status", category="button", region="Android app signing")
    setup = ui.observe_label("Set up Android signing", role="button")
    if not setup["enabled"]:
        nodes = ui.command("tree.snapshot", format="full", limit=450)["nodes"]
        facts = {row.get('text') for row in nodes}
        result["creationRefusedAsUnavailable"] = any(
            fact and "Creating a key is unavailable in this build" in fact for fact in facts)
        need(tree_inventory(vault) == baseline and tree_inventory(project) == before,
             "unavailable-setup-changed-project-or-vault")
        raise AssertionError("installed-android-key-creation-prerequisites-unmet")
    ui.click("Set up Android signing", category="button")
    declaration = "This is a new app and I have never used an upload key for it."
    ui.observe_label(declaration, contains=True)
    need(not ui.observe_label("Create and save upload key", role="button")["enabled"] and
         tree_inventory(vault) == baseline and tree_inventory(project) == before,
         "android-key-created-before-explicit-new-application-declaration")
    result["keyGenerationBlockedBeforeExplicitConsent"] = True
    ui.check_review_box(declaration, contains=True)
    ui.click("Create and save upload key", category="button")
    try:
        ui.observe_label("Upload key saved.", contains=True, timeout=25)
    except AssertionError:
        ui.click("Check status", category="button", region="Android app signing")
        ui.observe_label("Upload key saved.", contains=True, timeout=30)
    after = tree_inventory(vault)
    records = [vault / name for name in set(after) - set(baseline) if name.startswith("record-")]
    need(len(records) == 1 and stat.S_IMODE(records[0].stat().st_mode) == 0o600 and
         tree_inventory(project) == before, "generated-android-key-was-not-a-single-private-record")
    ui.observe_label("new, unassigned item", contains=True)
    result["nativeCompletionAndSinglePrivateUnassignedAndroidKey"] = True
    ui.click("Assess and assign…", category="button")
    ui.observe_label("Assign this record to the submitted context?", contains=True)
    need(tree_inventory(vault) == after, "android-key-assign-review-changed-ciphertext")
    ui.click("Assign to this context", category="button")
    ui.observe_label("Assigned to current submitted context", contains=True)
    need(tree_inventory(vault) == after and tree_inventory(project) == before,
         "assigning-disposable-android-key-replaced-original")
    result["exactAndroidKeySeparatelyAssigned"] = True
    result["passed"] = True
