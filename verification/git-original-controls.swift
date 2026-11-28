import AppKit
import ApplicationServices

func attribute(_ node: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(node, name as CFString, &value) == .success ? value : nil
}
func nodes(_ root: AXUIElement, limit: Int) -> [AXUIElement]? {
    var pending = [root]
    var seen = [AXUIElement]()
    while let node = pending.popLast() {
        if seen.contains(where: { CFEqual($0, node) }) { continue }
        guard seen.count + pending.count < limit else { return nil }
        seen.append(node)
        pending.append(contentsOf: attribute(node, kAXChildrenAttribute) as? [AXUIElement] ?? [])
    }
    return seen
}
func named(_ node: AXUIElement, _ name: String) -> Bool {
    [kAXTitleAttribute, kAXDescriptionAttribute].contains { (attribute(node, $0) as? String) == name }
}
func invoke() -> String {
    let argv = CommandLine.arguments
    guard argv.count == 5, let pid = Int32(argv[1]), pid > 0, AXIsProcessTrusted(),
          NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else { return "admission" }
    let action = argv[2], regionName = argv[3], title = argv[4]
    guard ["review", "proof", "consent", "apply"].contains(action) else { return "admission" }
    let app = AXUIElementCreateApplication(pid)
    guard AXUIElementSetMessagingTimeout(app, 2) == .success,
          let windows = attribute(app, kAXWindowsAttribute) as? [AXUIElement], windows.count == 1,
          let all = nodes(windows[0], limit: 1700) else { return "window" }
    let roots = all.filter { named($0, regionName) &&
        ["AXGroup", "AXLandmarkRegion"].contains(attribute($0, kAXRoleAttribute) as? String ?? "") }
    guard roots.count == 1, let region = nodes(roots[0], limit: 360) else { return "group" }
    let checkbox = action == "consent"
    let role = checkbox ? "AXCheckBox" : "AXButton"
    let controls = region.filter { control in
        guard attribute(control, kAXRoleAttribute) as? String == role else { return false }
        if named(control, title) { return true }
        guard let element = attribute(control, kAXTitleUIElementAttribute),
              CFGetTypeID(element) == AXUIElementGetTypeID() else { return false }
        let label = unsafeDowncast(element, to: AXUIElement.self)
        return (attribute(label, kAXValueAttribute) as? String)?
            .split(whereSeparator: \.isWhitespace).joined(separator: " ") == title
    }
    guard controls.count == 1 else { return "control" }
    let control = controls[0]
    guard let enabled = (attribute(control, kAXEnabledAttribute) as? NSNumber)?.boolValue else {
        return "unknown-enabled"
    }
    if action == "proof" { return enabled ? "enabled-before-consent" : "disabled-before-consent" }
    guard enabled, NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else { return "disabled" }
    if checkbox, (attribute(control, kAXValueAttribute) as? NSNumber)?.intValue != 0 { return "not-unchecked" }
    guard AXUIElementPerformAction(control, kAXPressAction as CFString) == .success else { return "refused" }
    if !checkbox { return "pressed" }
    for _ in 0..<20 {
        if (attribute(control, kAXValueAttribute) as? NSNumber)?.intValue == 1 { return "checked" }
        Thread.sleep(forTimeInterval: 0.2)
    }
    return "not-checked"
}
print(invoke())
