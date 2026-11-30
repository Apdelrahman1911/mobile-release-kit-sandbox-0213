"""Verify one Store-root save keeps public files and an unsaved text draft isolated."""

import json

from fixtures import tree_inventory
from macos_release_ui import CONFIG_FILE, need, until
from metadata_locales import ANDROID_FIELDS, prepare


def exercise(ui, work, result, *, pick):
    prepare(work)
    project = work / "MRK Verification Android"
    config = project / CONFIG_FILE
    expected = json.loads(config.read_bytes())
    target_root = "public/alternate-store"
    for language in ("en-US", "fr-FR"):
        dest = project / target_root / "android" / language
        dest.mkdir(parents=True)
        for fname, text in ANDROID_FIELDS.items():
            (dest / fname).write_text("Alternate " + language + " " + text)
    originals = tree_inventory(project)
    pick(ui, project)
    ui.page("Store listing")
    ui.click("Load text", category="button")
    field = "Short description"
    ui.click(field, category="textarea", contains=True)
    ui.keys("command", "a")
    draft = "Independent unsaved Store description"
    ui.command("text.insert", text=draft)
    _, observed = ui.reveal(field, category="textarea", contains=True)
    need(observed["text"] == draft and tree_inventory(project) == originals, "store-text-draft-not-local-or-isolated")
    result["originalTextDraftStayedInMemory"] = True
    ui.edit("Store metadata folder", target_root)
    ui.click("Review & save…", category="button")
    review = "Apply reviewed save"
    try:
        ui.observe_label(review, role="button", timeout=16)
    except AssertionError:
        ui.click("Check native status", category="button")
        ui.observe_label(review, role="button", timeout=25)
    ui.click(review, category="button")
    title = "Apply this configuration save?"
    ui.observe_label(title, contains=True)
    need(tree_inventory(project) == originals, "metadata-root-changed-files-before-consent")
    ui.click("Keep reviewing", category="button")
    need(tree_inventory(project) == originals, "metadata-root-cancel-changed-any-files")
    result["rootConfigurationConfirmationCancellationPreservedExactFiles"] = True
    ui.click(review, category="button")
    ui.check_review_box("I reviewed this exact inventory and understand that cancellation may be too late after Apply.", contains=True)
    ui.click(review, category="button")
    expected["metadata"]["root"] = target_root
    config_relative = CONFIG_FILE.as_posix()
    try:
        until(lambda: json.loads(config.read_bytes()) == expected, 15, "reviewed-root-not-persisted")
    except AssertionError:
        ui.click("Check native status", category="button")
        until(lambda: json.loads(config.read_bytes()) == expected, 25, "original-reviewed-root-not-persisted")
    actual = tree_inventory(project)
    need({key: value for key, value in actual.items() if key != config_relative} ==
         {key: value for key, value in originals.items() if key != config_relative}, "reviewed-root-save-changed-public-files")
    result["exactRootOnlyConfigurationPersisted"] = True
    ui.page("Store listing")
    ui.observe_label("earlier configuration", contains=True)
    need((project / "public/store/android/en-US/short_description.txt").read_text() ==
         ANDROID_FIELDS["short_description.txt"], "original-metadata-text-was-overwritten")
    result["oldRootDraftRetainedSeparatelyAfterConfigChange"] = True
    result["passed"] = True
