import XCTest

/// Opens the installed app as a phone that is already signed in does, and taps the board. On 2026-12-23 the TestFlight
/// build closed at the first tap of every open but the one that signed in. CI runs this on iOS 18 (ios.yml).
final class TapTest: XCTestCase {
    func testHeldSessionTakesTaps() {
        let app = XCUIApplication(bundleIdentifier: "fr.hugimuni.brnrd")
        app.launchArguments = ["-held-session"]
        app.launch()
        let board = app.webViews.firstMatch
        XCTAssertTrue(board.waitForExistence(timeout: 60), "the board's web view never showed")
        for y in [0.2, 0.5, 0.8] {
            app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: y)).tap()
            sleep(1)
            XCTAssertEqual(app.state, .runningForeground, "the app closed at a tap")
        }
    }
}

extension TapTest {
    func testDenyingPushPermissionLeavesAlertsOff() {
        let app = XCUIApplication(bundleIdentifier: "fr.hugimuni.brnrd")
        app.launchArguments = ["-held-session", "-look", "settings"]
        app.launch()

        let toggle = app.switches["Push alerts"]
        XCTAssertTrue(toggle.waitForExistence(timeout: 10))
        XCTAssertEqual(toggle.value as? String, "0")
        toggle.tap()

        let springboard = XCUIApplication(bundleIdentifier: "com.apple.springboard")
        let deny = springboard.buttons["Don’t Allow"]
        if deny.waitForExistence(timeout: 5) { deny.tap() }
        XCTAssertTrue(app.staticTexts["Alerts could not be switched on."].waitForExistence(timeout: 10))
        XCTAssertEqual(toggle.value as? String, "0")
    }
}
