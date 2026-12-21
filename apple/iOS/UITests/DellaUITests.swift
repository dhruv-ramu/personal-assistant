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

        // Today
        XCTAssertTrue(app.tabBars.buttons["Today"].waitForExistence(timeout: 15), "pairing did not complete")
        XCTAssertTrue(app.staticTexts["Priority tasks"].waitForExistence(timeout: 10))
        sleep(1)
        snap(app, "02-today")

        // Chat: conversation list -> new chat -> send -> streamed mock reply -> confirm the proposal
        app.tabBars.buttons["Chat"].tap()
        let newChat = app.buttons["New Chat"]
        XCTAssertTrue(newChat.waitForExistence(timeout: 10))
        snap(app, "03a-chat-list")
        newChat.tap()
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
        // A confirmed proposal swaps its buttons for a "Saved" label.
        let gone = expectation(for: NSPredicate(format: "exists == false"), evaluatedWith: confirm)
        wait(for: [gone], timeout: 10)
        snap(app, "04-chat-confirmed")

        // Tasks: the confirmed task appears under Upcoming
        app.tabBars.buttons["Tasks"].tap()
        app.buttons["Upcoming"].tap()
        let task = app.staticTexts[title]
        XCTAssertTrue(task.waitForExistence(timeout: 10))
        snap(app, "05-tasks-upcoming")
        task.tap()
        let source = app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "Confirmed from chat")).firstMatch
        XCTAssertTrue(source.waitForExistence(timeout: 10))
        snap(app, "06-task-detail")
        app.navigationBars.buttons.element(boundBy: 0).tap()

        // Memory, People
        app.tabBars.buttons["Memory"].tap()
        XCTAssertTrue(app.staticTexts["No memories saved yet"].waitForExistence(timeout: 5))
        snap(app, "07-memory")
        app.tabBars.buttons["People"].tap()
        XCTAssertTrue(app.staticTexts["Contacts not yet connected"].waitForExistence(timeout: 5))
        snap(app, "08-people")

        // Settings: nothing may claim to be connected
        app.tabBars.buttons["Today"].tap()
        app.buttons["Settings"].tap()
        XCTAssertTrue(app.staticTexts["Google Calendar"].waitForExistence(timeout: 10))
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
