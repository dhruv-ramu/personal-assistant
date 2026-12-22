import XCTest

/// Drives the real app against a local Della server. Requires DELLA_UITEST_CODE (a fresh one-time
/// pairing code from `della admin pairing-code`); skipped otherwise. Never point at production.
final class DellaUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    @MainActor
    func testPairAndTourEveryScreen() throws {
        let env = ProcessInfo.processInfo.environment
        guard let code = env["DELLA_UITEST_CODE"], !code.isEmpty else {
            throw XCTSkip("Set DELLA_UITEST_CODE to run against a local server")
        }
        let app = XCUIApplication()
        app.launchArguments = ["-uitest-reset"]
        app.launch()

        // Pairing
        let codeField = app.descendants(matching: .any)["pairing-code"]
        XCTAssertTrue(codeField.waitForExistence(timeout: 10))
        snap(app, "01-pairing")
        codeField.tap()
        codeField.typeText(code)
        app.buttons["Pair securely"].tap()

        // Today: deterministic dashboard; nothing connected is claimed.
        XCTAssertTrue(app.tabBars.buttons["Today"].waitForExistence(timeout: 15), "pairing did not complete")
        // The app opens on the Della thread (Messages-style); the plan is one tab over.
        snap(app, "02a-thread")
        app.tabBars.buttons["Today"].tap()
        let attention = app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH %@", "Needs attention")).firstMatch
        XCTAssertTrue(attention.waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["Only tasks saved in Della are included."].exists)
        sleep(1)
        snap(app, "02-today")

        // Notifications: real permission prompt, then a real local test notification.
        addUIInterruptionMonitor(withDescription: "notification permission") { alert in
            for label in ["Allow", "Allow Notifications"] where alert.buttons[label].exists {
                alert.buttons[label].tap(); return true
            }
            return false
        }
        app.buttons["Settings"].tap()
        let notifRow = app.descendants(matching: .any)["settings.notifications"]
        XCTAssertTrue(notifRow.waitForExistence(timeout: 10))
        notifRow.tap()
        let allow = app.descendants(matching: .any)["notif.allow"]
        // The simulator remembers a previous grant; the prompt only appears on a fresh install.
        if allow.waitForExistence(timeout: 5) {
            snap(app, "10-notifications-before-permission")
            allow.tap()
            let springboard = XCUIApplication(bundleIdentifier: "com.apple.springboard")
            if springboard.buttons["Allow"].waitForExistence(timeout: 5) { springboard.buttons["Allow"].tap() }
            app.tap()  // lets the interruption monitor run if the alert was routed there
        }
        let enabled = app.staticTexts.matching(NSPredicate(format: "identifier == 'notif.permission' AND label CONTAINS 'Enabled'")).firstMatch
        XCTAssertTrue(enabled.waitForExistence(timeout: 10), "permission was not granted")
        app.descendants(matching: .any)["notif.test"].tap()
        let scheduled = app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH %@", "Scheduled for about 2 min")).firstMatch
        XCTAssertTrue(scheduled.waitForExistence(timeout: 10), "iOS did not accept the test notification")
        let remote = app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "Remote push (APNs), Not configured")).firstMatch
        for _ in 0..<5 where !remote.exists { app.swipeUp() }
        XCTAssertTrue(remote.waitForExistence(timeout: 5))  // remote push is honestly not configured
        snap(app, "11-notifications-enabled")
        app.navigationBars.buttons.element(boundBy: 0).tap()
        app.buttons["Done"].tap()

        // Manual task with a live reminder preview.
        app.tabBars.buttons["Tasks"].tap()
        app.buttons["Add task"].tap()
        let tag0 = String(Int(Date().timeIntervalSince1970) % 100_000)
        let manualTitle = "Lab report \(tag0)"
        let titleField = app.textFields["editor.title"]
        XCTAssertTrue(titleField.waitForExistence(timeout: 10))
        titleField.tap()
        titleField.typeText(manualTitle)
        let preview = app.staticTexts["editor.preview"]
        XCTAssertTrue(preview.waitForExistence(timeout: 10), "reminder preview not shown before save")
        snap(app, "12-task-editor")
        app.descendants(matching: .any)["editor.save"].tap()
        // The dev server keeps earlier runs' tasks; search so the new one is on screen.
        let search = app.searchFields.firstMatch
        if !search.exists { app.swipeDown() }
        XCTAssertTrue(search.waitForExistence(timeout: 10))
        search.tap()
        search.typeText(manualTitle)
        XCTAssertTrue(app.staticTexts[manualTitle].waitForExistence(timeout: 10))
        snap(app, "13-tasks")
        app.staticTexts[manualTitle].tap()
        let ack = app.buttons["Acknowledge"].firstMatch
        XCTAssertTrue(ack.waitForExistence(timeout: 10))
        snap(app, "14-task-detail-reminders")
        ack.tap()
        XCTAssertTrue(app.staticTexts["Acknowledged"].waitForExistence(timeout: 10))
        let stillOpen = app.buttons["task.toggle"]
        for _ in 0..<5 where !stillOpen.exists { app.swipeUp() }
        XCTAssertEqual(stillOpen.label, "Mark complete")  // acknowledging never completes the task
        app.navigationBars.buttons.element(boundBy: 0).tap()
        // Leave search mode so the tab bar is visible again.
        for label in ["Cancel", "Close"] where app.buttons[label].exists { app.buttons[label].firstMatch.tap() }
        if app.keyboards.count > 0 { app.typeText("\n") }

        // The one thread: send -> typing -> streamed mock reply -> confirm the proposal
        app.tabBars.buttons["Della"].tap()
        let composer = app.descendants(matching: .any)["composer"]
        XCTAssertTrue(composer.waitForExistence(timeout: 10))
        composer.tap()
        // Unique per run so earlier history on the dev server can't satisfy the assertions.
        let tag = String(Int(Date().timeIntervalSince1970) % 100_000)
        let title = "File report \(tag)"
        composer.typeText("Remind me to file report \(tag) tomorrow at 6 PM.")
        app.buttons["Send"].tap()
        let proposalTitle = app.staticTexts[title]
        XCTAssertTrue(proposalTitle.waitForExistence(timeout: 20), "mock model reply did not arrive")
        snap(app, "03-chat-proposal")
        let confirm = app.buttons["confirm:\(title)"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        confirm.tap()
        // A confirmed proposal swaps its buttons for an outcome that is only as strong as the
        // evidence: reminders are "scheduled on this iPhone" only after iOS accepted them.
        let gone = expectation(for: NSPredicate(format: "exists == false"), evaluatedWith: confirm)
        wait(for: [gone], timeout: 10)
        let outcome = app.descendants(matching: .any)["proposal.outcome"]
        XCTAssertTrue(outcome.waitForExistence(timeout: 15))
        let outcomeText = app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "scheduled on this iPhone")).firstMatch
        XCTAssertTrue(outcomeText.waitForExistence(timeout: 15), "expected a confirmed local scheduling outcome")
        snap(app, "04-chat-confirmed")

        // Search the whole conversation (server-side).
        app.buttons["Search conversation"].tap()
        let field = app.searchFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap(); field.typeText("report \(tag)")
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "report \(tag)")).firstMatch
            .waitForExistence(timeout: 10), "search found nothing")
        snap(app, "04a-thread-search")
        if app.buttons["Cancel"].exists { app.buttons["Cancel"].firstMatch.tap() }  // leave search mode
        let done = app.buttons["Done"].firstMatch
        if done.waitForExistence(timeout: 3) { done.tap() } else { app.swipeDown(velocity: .fast) }

        // Tasks: the confirmed task appears under Upcoming
        app.tabBars.buttons["Tasks"].tap()
        app.buttons["Upcoming"].firstMatch.tap()
        let search2 = app.searchFields.firstMatch
        if !search2.exists { app.swipeDown() }
        XCTAssertTrue(search2.waitForExistence(timeout: 10))
        search2.tap()
        search2.typeText(title)
        let task = app.staticTexts[title]
        XCTAssertTrue(task.waitForExistence(timeout: 10))
        snap(app, "05-tasks-upcoming")
        task.tap()
        let source = app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "Confirmed from chat")).firstMatch
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH %@", "Reminders")).firstMatch.waitForExistence(timeout: 10))
        for _ in 0..<5 where !source.exists { app.swipeUp() }
        XCTAssertTrue(source.waitForExistence(timeout: 5))
        snap(app, "06-task-detail")
        app.navigationBars.buttons.element(boundBy: 0).tap()
        for label in ["Cancel", "Close"] where app.buttons[label].exists { app.buttons[label].firstMatch.tap() }

        // Memory, People
        app.tabBars.buttons["Memory"].tap()
        XCTAssertTrue(app.navigationBars["Memory"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.searchFields.firstMatch.waitForExistence(timeout: 5))
        snap(app, "07-memory")
        app.tabBars.buttons["People"].tap()
        XCTAssertTrue(app.staticTexts["Contacts not connected"].waitForExistence(timeout: 5))
        snap(app, "08-people")

        // Settings: nothing may claim to be connected
        app.tabBars.buttons["Today"].tap()
        app.buttons["Settings"].tap()
        let gcal = app.staticTexts["Google Calendar"]
        _ = app.staticTexts["Time zone"].waitForExistence(timeout: 10)
        for _ in 0..<5 where !gcal.exists { app.swipeUp() }
        XCTAssertTrue(gcal.waitForExistence(timeout: 10))
        XCTAssertFalse(app.staticTexts["Connected"].exists)
        snap(app, "09-settings")
    }

    @MainActor
    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot())
        a.name = name
        a.lifetime = .keepAlways
        add(a)
    }
}
