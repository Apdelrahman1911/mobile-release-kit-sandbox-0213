"""Verify preconditions for a shared version and local Store CLI approval."""

from fixtures import tree_inventory
from macos_release_ui import need


def original_store_permission(ui, project, result):
    baseline = tree_inventory(project)
    ui.page("Automation")
    label = "Allow this Store step once"
    permission = ui.observe_label(label, role="button")
    need(not permission["enabled"], "unreviewed-store-step-exposed-authority")
    learner = "I allow one local CLI submission of this exact Store mode and its displayed effects."
    need(not ui.observe_label(learner, role="checkbox", contains=True)["enabled"],
         "local-store-consent-available-without-native-review")
    need(tree_inventory(project) == baseline, "displaying-local-store-scope-changed-fixture")
    result["localStoreGrantRequiresOriginalNativeReview"] = True
    result["passed"] = True


def original_version_reservation(ui, project, result):
    baseline = tree_inventory(project)
    ui.page("Overview")
    ui.click("Edit version & build number", category="disclosuretriangle", contains=True)
    ui.observe_label("Automatic version · optional", contains=True)
    ui.check_review_box("Use a shared reservation for this version", contains=True)
    ui.edit("Checked-out branch", "refs/heads/main")
    ui.check_review_box("Select this version policy for a future tag", contains=True)
    ui.edit("Future tag · full name", "refs/tags/mrk-disposable-unsent-preview")
    need(not ui.observe_label("Reserve this candidate", role="button")["enabled"] and
         not ui.observe_label("Open reserved version for review", role="button")["enabled"],
         "unreviewed-source-exposed-version-reservation")
    ui.observe_label("No current usable reservation", contains=True)
    need(tree_inventory(project) == baseline, "future-version-draft-changed-source-or-refs")
    result["noVersionReservationWithoutStoreAndCounterContext"] = True
    result["localFutureTagDraftChangedNoFilesOrRefs"] = True
    result["passed"] = True
