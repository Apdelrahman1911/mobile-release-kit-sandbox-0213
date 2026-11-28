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
    if action == "apply" {
        guard let rawPosition = attribute(control, kAXPositionAttribute), CFGetTypeID(rawPosition) == AXValueGetTypeID(),
              let rawSize = attribute(control, kAXSizeAttribute), CFGetTypeID(rawSize) == AXValueGetTypeID()
        else { return "pointer-geometry" }
        var position = CGPoint.zero
        var size = CGSize.zero
        guard AXValueGetValue(unsafeDowncast(rawPosition, to: AXValue.self), .cgPoint, &position),
              AXValueGetValue(unsafeDowncast(rawSize, to: AXValue.self), .cgSize, &size),
              position.x.isFinite && position.y.isFinite && size.width.isFinite && size.height.isFinite,
              size.width > 5 && size.height > 5 else { return "pointer-geometry" }
        let point = CGPoint(x: position.x + size.width / 2, y: position.y + size.height / 2)
        var target: AXUIElement?
        guard AXUIElementCopyElementAtPosition(app, Float(point.x), Float(point.y), &target) == .success,
              let target, let original = nodes(control, limit: 15),
              original.contains(where: { CFEqual($0, target) }),
              NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else { return "pointer-hit" }
        guard let down = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown,
                                 mouseCursorPosition: point, mouseButton: .left),
              let up = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp,
                               mouseCursorPosition: point, mouseButton: .left)
        else { return "pointer-geometry" }
        down.post(tap: .cghidEventTap)
        up.post(tap: .cghidEventTap)
        return "clicked-exact"
    }
    guard AXUIElementPerformAction(control, kAXPressAction as CFString) == .success else { return "refused" }
    if !checkbox { return "pressed" }
    for _ in 0..<20 {
        if (attribute(control, kAXValueAttribute) as? NSNumber)?.intValue == 1 { return "checked" }
        Thread.sleep(forTimeInterval: 0.2)
    }
    return "not-checked"
}
print(invoke())
