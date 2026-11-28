import AppKit
import ApplicationServices

func attribute(_ node: AXUIElement, _ key: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(node, key as CFString, &value) == .success ? value : nil
}
func enabled(_ node: AXUIElement, _ key: String) -> Bool? {
    (attribute(node, key) as? NSNumber)?.boolValue
}
func until(_ condition: () -> Bool) -> Bool {
    for _ in 0..<40 {
        if condition() { return true }
        Thread.sleep(forTimeInterval: 0.2)
    }
    return false
}

func observe() -> String {
    guard CommandLine.arguments.count == 2, let pid = Int32(CommandLine.arguments[1]), pid > 1,
          AXIsProcessTrusted(), NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
          let running = NSRunningApplication(processIdentifier: pid) else { return "admission" }
    let app = AXUIElementCreateApplication(pid)
    guard AXUIElementSetMessagingTimeout(app, 2) == .success,
          let windows = attribute(app, kAXWindowsAttribute) as? [AXUIElement], windows.count == 1,
          let window = windows.first, attribute(window, kAXTitleAttribute) as? String == "Mobile Release Kit",
          let raw = attribute(window, kAXMinimizeButtonAttribute), CFGetTypeID(raw) == AXUIElementGetTypeID(),
          enabled(window, kAXMinimizedAttribute) == false else { return "window" }
    let minimize = unsafeDowncast(raw, to: AXUIElement.self)
    guard AXUIElementPerformAction(minimize, kAXPressAction as CFString) == .success,
          until({ enabled(window, kAXMinimizedAttribute) == true }) else { return "minimize" }
    guard AXUIElementSetAttributeValue(window, kAXMinimizedAttribute as CFString, kCFBooleanFalse) == .success,
          until({ enabled(window, kAXMinimizedAttribute) == false }) else { return "reopen" }
    _ = running.activate(options: [])
    guard until({ NSWorkspace.shared.frontmostApplication?.processIdentifier == pid }),
          let restored = attribute(app, kAXWindowsAttribute) as? [AXUIElement], restored.count == 1,
          CFEqual(window, restored[0]) else { return "changed-window" }

    let role = "AXFullScreen"
    var settable = DarwinBoolean(false)
    guard AXUIElementIsAttributeSettable(window, role as CFString, &settable) == .success,
          settable.boolValue, enabled(window, role) == false else { return "minimize-reopen-no-fullscreen" }
    guard AXUIElementSetAttributeValue(window, role as CFString, kCFBooleanTrue) == .success,
          until({ enabled(window, role) == true }) else { return "fullscreen" }
    guard AXUIElementSetAttributeValue(window, role as CFString, kCFBooleanFalse) == .success,
          until({ enabled(window, role) == false }) else { return "fullscreen-exit" }
    return "minimize-reopen-fullscreen"
}
print(observe())
