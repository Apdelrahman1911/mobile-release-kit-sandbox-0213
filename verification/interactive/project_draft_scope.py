"""Switch two actual projects without transferring drafts or CLI read authority."""

import json
from shutil import copytree
import subprocess

from fixtures import tree_inventory
from macos_release_ui import CLI, need


def exercise(ui, work, result, *, pick, select, restart):
    original = (work / "MRK Verification Android").resolve(strict=True)
    other = work / "MRK Verification Secondary"
    copytree(original, other)
    title_file = "public/store/android/en-US/title.txt"
    (other / title_file).write_text("Second fixture title")
    baselines = tuple(tree_inventory(p) for p in (original, other))
    original_title = (original / title_file).read_text()

    def preserved():
        return tuple(tree_inventory(p) for p in (original, other)) == baselines

    def access():
        ui.page("Project settings")
        if not ui.command("element.find", selector={"label": "Check access", "role": "button"})["nodes"]:
            ui.click("Advanced · CLI / AI access", category="disclosuretriangle", contains=True)
        ui.click("Check access", category="button")

    def permitted():
        cli = subprocess.run([str(CLI), "projects", "--json"], capture_output=True, check=True, timeout=15)
        rows = json.loads(cli.stdout)["response"]["value"]
        need(len(rows) == 1 and rows[0]["registeredInCurrentHost"], "unexpected-installed-read-grant-roster")
        return rows[0]["projectId"]

    def store_title(load=False):
        ui.page("Store listing")
        if load:
            ui.click("Load text", category="button")
        return ui.reveal("App title", category="textarea")[1]["text"]

    def draft(value):
        ui.click("App title", category="textarea")
        ui.keys("command", "a")
        ui.command("text.insert", text=value)
        need(ui.reveal("App title", category="textarea")[1]["text"] == value, "original-title-draft-did-not-update")

    def switch(project):
        select(ui, "Switch project", project.name)
        ui.project_name = project.name
        ui.page("Overview")

    pick(ui, original)
    access()
    ui.click("Allow selected project for 1 hour", category="button")
    ui.observe_label("1 project was allowed at last check", contains=True)
    initial = permitted()
    need(store_title(load=True) == original_title, "first-project-saved-title-differs")
    draft("Independent first draft")
    pick(ui, other)
    need(permitted() == initial and store_title(load=True) == "Second fixture title",
         "project-selection-transferred-grant-or-draft")
    result["newProjectDidNotAcquireExistingReadGrant"] = True
    draft("Independent second draft")
    switch(original)
    need(store_title() == "Independent first draft" and preserved(), "switch-lost-first-project-draft")
    result["firstProjectDraftSurvivedSwitch"] = True
    ui.click("Discard text changes", category="button")
    ui.observe_label("Discard text draft changes?", role="heading")
    ui.click("Keep draft", category="button")
    need(store_title() == "Independent first draft", "cancelled-discard-lost-first-project-draft")
    ui.click("Discard text changes", category="button")
    ui.click("Discard text draft changes", category="button")
    need(store_title() == original_title and preserved(), "discard-changed-or-replaced-first-project-files")
    switch(other)
    need(store_title() == "Independent second draft" and preserved(), "discard-affected-the-other-project-draft")
    result["discardWasExplicitAndScopedToOneDraft"] = True
    access()
    ui.click("Allow selected project for 1 hour", category="button")
    ui.observe_label("1 project was allowed at last check", contains=True)
    need(permitted() != initial and preserved(), "replacement-explicit-grant-did-not-narrow-to-second-project")
    result["newGrantReplacedOriginalOnlyAfterExplicitApproval"] = True
    restart(result)
    if not ui.command("element.find", selector={"label": other.name, "role": "heading"})["nodes"]:
        pick(ui, other)
    ui.project_name = other.name
    need(store_title(load=True) == "Second fixture title" and preserved(), "quit-saved-or-retained-unapproved-second-draft")
    result["normalQuitLeftSavedProjectFilesAndDiscardedRemainingDraft"] = True
    result["passed"] = True
