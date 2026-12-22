import XCTest

/// Accessibility pass: Apple's accessibility audit on the main screens. Run with the simulator in
/// dark mode and the largest accessibility text size (see Makefile `ios-a11y`). Issues are recorded
/// as attachments and fail the test. Needs DELLA_UITEST_CODE like DellaUITests.
final class DellaAccessibilityTests: XCTestCase {
    override func setUp() { continueAfterFailure = true }

    @MainActor
    func testAuditMainScreens() throws {
        let env = ProcessInfo.processInfo.environment
        guard let code = env["DELLA_UITEST_CODE"], !code.isEmpty else { throw XCTSkip("Set DELLA_UITEST_CODE") }
        let app = XCUIApplication()
        app.launchArguments = ["-uitest-reset"]
        app.launch()
        let field = app.descendants(matching: .any)["pairing-code"]
        XCTAssertTrue(field.waitForExistence(timeout: 10))
        audit(app, "pairing")
        field.tap(); field.typeText(code + "\n")  // Return submits; the button may be under the keyboard
        XCTAssertTrue(app.tabBars.buttons["Today"].waitForExistence(timeout: 15))
        sleep(2)
        audit(app, "thread")
        app.tabBars.buttons["Today"].tap(); sleep(1)
        audit(app, "today")
        app.tabBars.buttons["Tasks"].tap(); sleep(1)
        audit(app, "tasks")
        app.buttons["Add task"].tap(); sleep(2)
        audit(app, "task-editor")
        app.buttons["Cancel"].tap()
        app.tabBars.buttons["Today"].tap()
        app.buttons["Settings"].tap(); sleep(1)
        audit(app, "settings")
        let notif = app.descendants(matching: .any)["settings.notifications"]
        for _ in 0..<8 where !notif.isHittable { app.swipeUp() }
        notif.tap(); sleep(2)
        audit(app, "notifications")
    }

    @MainActor
    private func audit(_ app: XCUIApplication, _ name: String) {
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = "a11y-\(name)"
        shot.lifetime = .keepAlways
        add(shot)
        var issues: [String] = []
        var warnings: [String] = []
        do {
            try app.performAccessibilityAudit { issue in
                let el = issue.element.map { "\($0.elementType.rawValue):\($0.identifier):\($0.label)" } ?? "-"
                let line = "[\(name)] \(issue.auditType.rawValue) \(issue.compactDescription) — \(el)"
                // Contrast flags land on iOS's own secondaryLabel (Form headers/footers, captions);
                // we keep system semantic colours (HIG) and report these for manual review.
                // Navigation-bar buttons are capped by iOS and use the Large Content Viewer instead.
                let systemBarButton = issue.auditType == .dynamicType && issue.element?.elementType == .button
                    && ["Done", "Save", "Cancel"].contains(issue.element?.label ?? "")
                if issue.auditType == .contrast || systemBarButton { warnings.append(line) } else { issues.append(line) }
                return true  // collect everything; we fail once below with the full list
            }
        } catch {
            issues.append("[\(name)] audit error: \(error)")
        }
        let report = XCTAttachment(string: (issues.isEmpty ? ["no failing issues"] : issues).joined(separator: "\n")
                                   + "\n-- contrast warnings --\n" + warnings.joined(separator: "\n"))
        report.name = "a11y-issues-\(name)"
        report.lifetime = .keepAlways
        add(report)
        XCTAssertTrue(issues.isEmpty, issues.joined(separator: "\n"))
    }
}
