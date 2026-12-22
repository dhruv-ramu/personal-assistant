import XCTest

/// Pairs the Mac app with a local server and tours the main window. Needs DELLA_UITEST_CODE.
final class DellaMacUITests: XCTestCase {
    @MainActor
    func testPairAndTourMacWindow() throws {
        guard let code = ProcessInfo.processInfo.environment["DELLA_UITEST_CODE"], !code.isEmpty else {
            throw XCTSkip("Set DELLA_UITEST_CODE")
        }
        let app = XCUIApplication()
        app.launchArguments = ["-uitest-reset"]
        app.launch()
        let window = app.windows.firstMatch
        XCTAssertTrue(window.waitForExistence(timeout: 10))
        let field = app.textFields["pairing-code"]
        if field.waitForExistence(timeout: 5) {
            field.click()
            field.typeText(code + "\n")
        }
        let sidebarToday = app.outlines.staticTexts["Today"].firstMatch
        XCTAssertTrue(sidebarToday.waitForExistence(timeout: 20), "pairing did not complete")
        // Opens on the one Della thread, like Messages. Send a message; Return sends.
        let composer = app.descendants(matching: .any)["composer"].firstMatch
        XCTAssertTrue(composer.waitForExistence(timeout: 10), "the thread should be the default view")
        sleep(2)
        composer.click()
        composer.typeText("What's on my plate today?\n")
        XCTAssertTrue(app.staticTexts["Delivered"].waitForExistence(timeout: 15), "message was not delivered to the server")
        // Wait for Della's reply to finish (the Stop button goes away).
        let stop = app.descendants(matching: .any)["stop"].firstMatch
        let done = expectation(for: NSPredicate(format: "exists == false"), evaluatedWith: stop)
        wait(for: [done], timeout: 45)
        sleep(1)
        snap(app, "mac-00-thread")
        sidebarToday.click()
        sleep(2)
        snap(app, "mac-01-today")
        for (name, file) in [("All Tasks", "mac-02-tasks"), ("Upcoming", "mac-03-upcoming"), ("Memory", "mac-05-memory")] {
            app.outlines.staticTexts[name].firstMatch.click()
            sleep(2)
            snap(app, file)
        }
        app.outlines.staticTexts["All Tasks"].firstMatch.click()
        app.typeKey("n", modifierFlags: .command)
        XCTAssertTrue(app.sheets.firstMatch.waitForExistence(timeout: 5), "⌘N should open the new-task sheet")
        snap(app, "mac-06-new-task")
        app.typeKey(.escape, modifierFlags: [])
        app.typeKey("n", modifierFlags: [.command, .shift])
        XCTAssertTrue(app.windows["Quick Capture"].waitForExistence(timeout: 5))
        snap(app, "mac-07-quick-capture")
    }

    @MainActor
    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.windows.firstMatch.screenshot())
        a.name = name
        a.lifetime = .keepAlways
        add(a)
    }
}
