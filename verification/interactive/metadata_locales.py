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
    from macos_release_ui import until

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

    def press_check():
        # WebKit can move AX child indices while the scroll updates the text
        # help rows. Reacquire the visible original control after scrolling.
        selector = {"label": "Check text", "role": "button", "enabled": True}
        ui.scroll_to(selector, None)
        def current_button():
            response = ui.command("element.find", selector=selector)
            rows = response["nodes"]
            if len(rows) == 1 and rows[0]["visible"] and rows[0].get("bounds"):
                return ui.original_node("Check text", response)[1]
            return None

        button = until(current_button, 12, "enabled-current-text-check-not-observed")
        bounds = button["bounds"]
        need(bounds["width"] >= 16 and bounds["height"] >= 12, "clipped-current-text-check")
        root = ui.command("tree.snapshot", format="compact", limit=3)["nodes"][0]
        need(root["id"] == f"mac:{ui.payload_pid()}:0" and root["role"] == "window",
             "text-check-owner-changed-before-input")
        ui.command("pointer.click", x=bounds["x"] + bounds["width"] // 2,
                   y=bounds["y"] + bounds["height"] // 2, settle="fast",
                   settle_timeout_ms=2000, return_diff=True)

    def save_fields(platform, fields, prior):
        ui.click("Review changes", category="button")
        ui.observe_label("Save text…", role="button")
        ui.click("Save text…", category="button")
        ui.observe_label("Save your Store text?", contains=True)
        need(not ui.observe_label("Save text", role="button")["enabled"], "text-save-enabled-before-consent")
        ui.click("Keep reviewing", category="button")
        need(inventory(project) == prior, "cancelled-locale-save-changed-files")
        ui.click("Save text…", category="button")
        ui.check_review_box("I reviewed the changes.", contains=True)
        ui.click("Save text", category="button")
        try:
            ui.observe_label("Text saved", role="heading", timeout=12)
        except AssertionError:
            ui.click("Check save status", category="button")
            ui.observe_label("Text saved", role="heading", timeout=25)
        actual = inventory(project)
        expected = {f"public/store/{platform}/en-US/{filename}": value.encode()
                    for filename, (_, value) in fields.items()}
        need(all((project / relative).read_bytes() == value for relative, value in expected.items()) and
             {k: v for k, v in actual.items() if k not in expected} ==
             {k: v for k, v in prior.items() if k not in expected},
             "locale-save-changed-unreviewed-files")
        ui.click("Refresh text", category="button")
        for label, value in fields.values():
            need(get(label) == value, "saved-locale-did-not-read-back-" + label)
        return actual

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
    press_check()
    ui.observe_label("Needs changes", contains=True)
    need(not ui.observe_label("Review changes", role="button")["enabled"], "invalid-ios-url-could-be-reviewed")
    result["nonHTTPSRefused"] = True
    ios_draft = {
        "description.txt": ("App description", "Edited public fixture copy."),
        "keywords.txt": ("Keywords", "fixtures,release,locales"),
        "privacy_url.txt": ("Privacy policy URL", "https://example.invalid/new-policy"),
        "support_url.txt": ("Support URL", "https://example.invalid/updated-help"),
        "release_notes.txt": ("Public release notes", "Updated public release notes."),
    }
    for label, value in ios_draft.values():
        set_value(label, value)
    press_check()
    ui.observe_label("Text looks good", contains=True)
    need(inventory(project) == baseline, "validation-changed-project-files")
    result["validIOSFormatAndNoChanges"] = True
    current = save_fields("ios", ios_draft, baseline)
    result["iOSExactSaveAndRefreshedReadback"] = True
    select(ui, "Language", "android / en-US")
    need(get("Short description") == draft, "ios-save-lost-android-draft")
    android_draft = {
        "title.txt": ("App title", "Updated public fixture"),
        "short_description.txt": ("Short description", draft),
        "full_description.txt": ("Full description", "Updated full public description."),
    }
    for label, value in android_draft.values():
        set_value(label, value)
    press_check()
    ui.observe_label("Text looks good", contains=True)
    save_fields("android", android_draft, current)
    result["androidExactSaveAndRefreshedReadback"] = True
    result["passed"] = True


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(strict=True))
