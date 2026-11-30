"""Use the original macOS controls, then verify maintenance Quit and reopen."""

import json
import subprocess

from macos_release_ui import APP, PAYLOAD_PATTERN, need, until
from macos_update_check import android_helper_status, fixed_app_trace, window_count


WINDOW = """function run(argv) {
  const se = Application('System Events');
  const proc = se.processes.whose({unixId: Number(argv[0])});
  if (proc.length !== 1) return JSON.stringify({error: 'original-process-unavailable'});
  const wins = proc[0].windows();
  if (wins.length !== 1) return JSON.stringify({error: 'original-window-unavailable'});
  const w = wins[0];
  function boolAttr(name) {
    try { return w.attributes.byName(name).value() === true; }
    catch (_) { return null; }
  }
  const mode = argv[1];
  if (mode !== 'read') {
    const subrole = mode === 'minimize' ? 'AXMinimizeButton' : 'AXZoomButton';
    const buttons = w.buttons().filter(b => b.subrole() === subrole);
    if (buttons.length !== 1 || !buttons[0].enabled())
      return JSON.stringify({error: 'exact-native-title-button-unavailable'});
    buttons[0].click();
  }
  return JSON.stringify({minimized: boolAttr('AXMinimized'), fullscreen: boolAttr('AXFullScreen')});
}
"""


def window(ui, work, result):
    script = work / "owned-window-state.js"
    script.write_text(WINDOW)
    pid = ui.payload_pid()

    def apply(mode="read"):
        out = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", str(script), str(pid), mode],
                             capture_output=True, timeout=10)
        need(out.returncode == 0, "native-titlebar-system-events-unavailable")
        return json.loads(out.stdout)
    initial = apply()
    need(initial.get("minimized") is False and initial.get("fullscreen") is False,
         "native-titlebar-initial-state-unavailable")
    need("error" not in apply("minimize"), "owned-native-minimize-button-unavailable")
    until(lambda: apply().get("minimized") is True, 12, "native-window-did-not-minimize")
    result["originalWindowMinimized"] = True
    subprocess.run(["/usr/bin/open", "-a", str(APP)], check=True, capture_output=True, timeout=12)
    until(lambda: apply().get("minimized") is False, 15, "ordinary-reopen-did-not-deminiaturize-window")
    need(ui.payload_pid() == pid, "ordinary-window-reopen-replaced-original-process")
    ui.page("Build tools")
    result["originalWindowRestoredAndUsable"] = True
    need("error" not in apply("fullscreen"), "owned-native-fullscreen-button-unavailable")
    until(lambda: apply().get("fullscreen") is True, 20, "native-window-did-not-enter-fullscreen")
    result["nativeFullScreenEnabled"] = True
    need("error" not in apply("fullscreen"), "owned-native-fullscreen-exit-button-unavailable")
    until(lambda: apply().get("fullscreen") is False, 20, "native-window-did-not-exit-fullscreen")
    ui.page("Project settings")
    result["nativeFullScreenExitedAndOriginalWindowUsable"] = True
    result["passed"] = True


def maintenance(ui, work, result):
    ui.page("Build tools")
    need(android_helper_status() == 113, "fixture-started-with-registered-helper")
    ui.click("About this installation", category="disclosuretriangle")
    ui.click("Refresh preparation status", category="button")
    need(not ui.observe_label("Prepare and quit", role="button")["enabled"], "prepare-enabled-without-consent")
    ui.check_review_box("I want to stop the installed Android helper and prepare this application to quit.", contains=True)
    old_pid = ui.payload_pid()
    ui.click("Prepare and quit", category="button")
    result["explicitPrepareRequestSubmitted"] = True
    ui.node("Quit and discard unsaved drafts?", category="statictext", contains=True)
    ui.click("Quit", category="button")
    until(lambda: subprocess.run(["/usr/bin/pgrep", "-f", PAYLOAD_PATTERN], capture_output=True,
          check=False, timeout=5).returncode == 1, 24, "original-prepared-process-did-not-exit")
    result["originalMaintenanceReturnedAndQuit"] = True
    trace = fixed_app_trace(work / "evidence", "standalone-maintenance")
    need(any("app maintenance-worker=settled route=prepare branch=ObservedAbsent" in line for line in trace),
         "original-maintenance-absent-settlement-not-proven")
    subprocess.run(["/usr/bin/open", "-a", str(APP)], check=True, capture_output=True, timeout=12)
    new_pid = until(lambda: ui.reopened_payload_pid(old_pid), 18, "independent-maintenance-reopen-process")
    until(lambda: window_count(new_pid, work) == 1, 30, "normal-maintenance-reopen-lacked-original-window")
    need(android_helper_status() == 113, "maintenance-reopen-changed-helper-registration")
    result["freshOriginalProcessAndWindowReopened"] = True
    result["helperStayedAbsent"] = True
    result["passed"] = True


def fullscreen_shortcut(ui, work, result):
    script = work / "owned-fullscreen-state.js"
    script.write_text(WINDOW)
    pid = ui.payload_pid()

    def full():
        out = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", str(script), str(pid), "read"],
                             capture_output=True, timeout=10)
        need(out.returncode == 0, "original-fullscreen-state-unavailable")
        return json.loads(out.stdout).get("fullscreen")
    need(full() is False, "original-window-was-already-fullscreen")
    ui.keys("control", "command", "f")
    until(lambda: full() is True, 20, "ordinary-shortcut-did-not-open-fullscreen")
    result["originalWindowEnteredNativeFullscreen"] = True
    ui.page("Project settings")
    ui.keys("control", "command", "f")
    until(lambda: full() is False, 20, "ordinary-shortcut-did-not-close-fullscreen")
    need(ui.payload_pid() == pid, "fullscreen-changed-original-process")
    result["originalWindowExitedNativeFullscreen"] = True
    result["passed"] = True


def integrity(ui, work, result):
    from macos_release_ui import PRODUCT, file_hash
    state = PRODUCT / "installation-v2.json"
    fingerprint = file_hash(state)
    ui.page("Build tools")
    ui.click("About this installation", category="disclosuretriangle")
    if not ui.observe_label("Check installation", role="button")["enabled"]:
        ui.click("Refresh status", category="button")
    ui.click("Check installation", category="button")
    result["originalApplicationInstallationCheckSubmitted"] = True
    try:
        ui.observe_label("Read-only correspondence observed", contains=True, timeout=18)
    except AssertionError:
        ui.click("Refresh status", category="button")
        ui.observe_label("Read-only correspondence observed", contains=True, timeout=25)
    (ui.observe_label("bytes matched their protected inventory.", contains=True))
    need(file_hash(state) == fingerprint, "readonly-installation-check-changed-installation-state")
    result["originalRuntimeInventoryMatchedAndRecordUnchanged"] = True
    result["passed"] = True
