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
    guard ["review", "proof", "consent", "apply", "target", "details"].contains(action) else { return "admission" }
    let app = AXUIElementCreateApplication(pid)
    guard AXUIElementSetMessagingTimeout(app, 2) == .success,
          let windows = attribute(app, kAXWindowsAttribute) as? [AXUIElement], windows.count == 1,
          let all = nodes(windows[0], limit: 1700) else { return "window" }
    let roots = all.filter { named($0, regionName) &&
        ["AXGroup", "AXLandmarkRegion"].contains(attribute($0, kAXRoleAttribute) as? String ?? "") }
    guard roots.count == 1, let region = nodes(roots[0], limit: 360) else { return "group" }
    if action == "details" {
        guard regionName == "Local Git action status", title == "Action details" else { return "admission" }
        let disclosures = region.filter { attribute($0, kAXRoleAttribute) as? String == "AXDisclosureTriangle" && named($0, title) }
        if disclosures.count == 1,
           (attribute(disclosures[0], kAXExpandedAttribute) as? NSNumber)?.boolValue != true {
            _ = AXUIElementPerformAction(disclosures[0], kAXPressAction as CFString)
            Thread.sleep(forTimeInterval: 0.3)
        }
        guard let exactStatus = nodes(roots[0], limit: 450) else { return "group" }
        let known: [(String,String)] = [("Submitted change", "submitted"), ("Read-only review", "only-review"),
            ("Waiting for the original Git request", "waiting"), ("Git action is still running", "running"),
            ("Git action needs attention", "needs-attention"), ("Git recovery is needed", "needs-recovery"),
            ("Git action did not complete", "failed"), ("Local branch created", "created"),
            ("Local branch renamed", "renamed"), ("Local branch switched", "switched"),
            ("The review no longer matches", "review-changed"), ("Native outcome: ok.", "native-ok"),
            ("Native outcome: stale-observation.", "native-stale"), ("Native outcome: authorization.", "native-authorization"),
            ("Native outcome: deadline.", "native-deadline"), ("Git result: failed.", "git-failed"),
            ("Git result: succeeded.", "git-succeeded")]
        let shown = exactStatus.flatMap { node in
            [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute].compactMap {
                attribute(node, $0) as? String
            }
        }
        let matches = known.filter { item in shown.contains(where: { $0.contains(item.0) }) }.map { $0.1 }.sorted()
        return matches.isEmpty ? "no-terminal-markers" : matches.joined(separator: ",")
    }
    if action == "target" {
        guard title.range(of: #"^mrk-[a-z-]{1,45}$"#, options: .regularExpression) != nil else { return "admission" }
        let exactTarget = region.contains { node in
            [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute].contains { key in
                guard let value = attribute(node, key) as? String else { return false }
                return value.split(whereSeparator: \.isWhitespace).contains { $0 == title }
            }
        }
        return exactTarget ? "target-observed" : "target-unconfirmed"
    }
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
        func frame(_ node: AXUIElement) -> CGRect? {
            guard let rawPosition = attribute(node, kAXPositionAttribute), CFGetTypeID(rawPosition) == AXValueGetTypeID(),
                  let rawSize = attribute(node, kAXSizeAttribute), CFGetTypeID(rawSize) == AXValueGetTypeID()
            else { return nil }
            var position = CGPoint.zero
            var size = CGSize.zero
            guard AXValueGetValue(unsafeDowncast(rawPosition, to: AXValue.self), .cgPoint, &position),
                  AXValueGetValue(unsafeDowncast(rawSize, to: AXValue.self), .cgSize, &size),
                  position.x.isFinite && position.y.isFinite && size.width.isFinite && size.height.isFinite,
                  size.width > 5 && size.height > 5 else { return nil }
            return CGRect(origin: position, size: size)
        }
        guard let window = frame(windows[0]), let original = nodes(control, limit: 15) else { return "pointer-geometry" }
        _ = AXUIElementPerformAction(control, "AXScrollToVisible" as CFString)
        for _ in 0..<10 {
            guard let rect = frame(control),
                  NSWorkspace.shared.frontmostApplication?.processIdentifier == pid else { return "pointer-geometry" }
            let point = CGPoint(x: rect.midX, y: rect.midY)
            var target: AXUIElement?
            if window.insetBy(dx: 8, dy: 45).contains(point),
               AXUIElementCopyElementAtPosition(app, Float(point.x), Float(point.y), &target) == .success,
               let target, original.contains(where: { CFEqual($0, target) }) {
                guard let down = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown,
                                         mouseCursorPosition: point, mouseButton: .left),
                      let up = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp,
                                       mouseCursorPosition: point, mouseButton: .left)
                else { return "pointer-geometry" }
                down.post(tap: .cghidEventTap)
                up.post(tap: .cghidEventTap)
                return "clicked-exact"
            }
            let delta: Int32 = point.y < window.midY ? 490 : -490
            guard let scroll = CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 1,
                                       wheel1: delta, wheel2: 0, wheel3: 0) else { return "pointer-geometry" }
            scroll.location = CGPoint(x: max(window.midX, min(point.x, window.maxX - 32)), y: window.midY)
            scroll.post(tap: .cghidEventTap)
            Thread.sleep(forTimeInterval: 0.25)
        }
        return "pointer-hit"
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
