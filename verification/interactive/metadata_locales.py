"""Check real public text locale selection and validation on disposable files."""

import json
from pathlib import Path
import sys


IOS_FIELDS = {
    "description.txt": "Read public fixture copy for the reversible metadata check.",
    "keywords.txt": "fixture,localization,releasing",
    "privacy_url.txt": "https://example.invalid/privacy",
    "support_url.txt": "https://example.invalid/help",
    "release_notes.txt": "Verify the language selector in the installed application.",
}
ANDROID_FIELDS = {
    "title.txt": "Public fixture title",
    "short_description.txt": "Public fixture short description.",
    "full_description.txt": "Public fixture full description for metadata qualification.",
}


def prepare(work):
    project = work / "MRK Verification Android"
    config = project / "release/mobile-release.json"
    data = json.loads(config.read_bytes())
    data["ios"] = {"enabled": True, "bundleId": "org.mrk.fixture.ios", "identityStatus": "unverified"}
    config.write_text(json.dumps(data, indent=2) + "\n")
    for platform, locale, fields in (
        ("android", "en-US", ANDROID_FIELDS),
        ("android", "fr-FR", {key: "Français · " + value for key, value in ANDROID_FIELDS.items()}),
        ("ios", "en-US", IOS_FIELDS),
    ):
        root = project / "public/store" / platform / locale
        root.mkdir(parents=True, exist_ok=True)
        for name, value in fields.items():
            (root / name).write_text(value)


def exercise(ui, work, result, *, need, pick, select, inventory):
    project = work / "MRK Verification Android"
    baseline = inventory(project)
    pick(ui, project)
    ui.page("Store listing")

    def get(label):
        return ui.reveal(label, category="textarea", contains=True)[1]["text"]

    def set_value(label, value):
        ui.click(label, category="textarea", contains=True)
        ui.keys("command", "a")
        ui.command("text.insert", text=value)
        need(get(label) == value, "locale-specific-field-did-not-update")

    ui.click("Load text", category="button")
    need(get("Short description") == ANDROID_FIELDS["short_description.txt"], "english-original-short-description")
    draft = "Scoped, unsaved English copy"
    set_value("Short description", draft)
    select(ui, "Language", "android / fr-FR")
    ui.click("Load text", category="button")
    need(get("Short description") == "Français · " + ANDROID_FIELDS["short_description.txt"],
         "french-original-short-description")
    select(ui, "Language", "android / en-US")
    need(get("Short description") == draft and inventory(project) == baseline, "android-draft-crossed-locale-or-saved")
    result["androidLocaleAndUnsavedDraftIsolation"] = True

    select(ui, "Language", "ios / en-US")
    ui.click("Load text", category="button")
    for file, label in zip(IOS_FIELDS, ("App description", "Keywords", "Privacy policy URL", "Support URL", "Public release notes")):
        need(get(label) == IOS_FIELDS[file], "ios-original-fields-did-not-match")
    result["readAllFiveIOSFields"] = True
    set_value("Support URL", "http://example.invalid/help")
    ui.click("Check text", category="button")
    ui.observe_label("Needs changes", contains=True)
    need(not ui.observe_label("Review changes", role="button")["enabled"], "invalid-ios-url-could-be-reviewed")
    result["nonHTTPSRefused"] = True
    set_value("Support URL", "https://example.invalid/updated-help")
    ui.click("Check text", category="button")
    ui.observe_label("Text looks good", contains=True)
    need(inventory(project) == baseline, "validation-changed-project-files")
    result["validIOSFormatAndNoChanges"] = True
    result["passed"] = True


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(strict=True))
