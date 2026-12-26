import XCTest
@testable import Brnrd

final class AlertTests: XCTestCase {
    @MainActor
    func testDeniedPermissionLeavesAlertsOff() async {
        let previousModel = AppModel.shared
        let model = AppModel()
        defer { AppModel.shared = previousModel }
        model.token = "test-session"
        model.agreed = true
        model.alertsOn = false
        var requested = false

        await model.setAlerts(true) {
            requested = true
            return false
        }

        XCTAssertTrue(requested)
        XCTAssertFalse(model.alertsOn)
        XCTAssertFalse(model.alertsChanging)
        XCTAssertEqual(model.pushNote, AppModel.alertsOff)
    }
}
