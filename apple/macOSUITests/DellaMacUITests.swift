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
        sleep(2)
        snap(app, "mac-01-today")
        for (name, file) in [("All Tasks", "mac-02-tasks"), ("Upcoming", "mac-03-upcoming"), ("Chat", "mac-04-chat"),
                             ("Memory", "mac-05-memory")] {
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
