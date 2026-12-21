import Foundation
import UserNotifications

/// Categories match the server's APNs payload (`brnrd.reply`, `brnrd.yes-no`, `brnrd.open`).
enum Notifications {
    static func registerCategories() {
        let reply = UNTextInputNotificationAction(
            identifier: "reply", title: "Reply", options: [], textInputButtonTitle: "Send", textInputPlaceholder: "Message"
        )
        let message = UNNotificationCategory(identifier: "brnrd.reply", actions: [reply], intentIdentifiers: [])
        let yes = UNNotificationAction(identifier: "yes", title: "Yes", options: [])
        let no = UNNotificationAction(identifier: "no", title: "No", options: [])
        let question = UNNotificationCategory(identifier: "brnrd.yes-no", actions: [yes, no], intentIdentifiers: [])
        let open = UNNotificationCategory(identifier: "brnrd.open", actions: [], intentIdentifiers: [])
        UNUserNotificationCenter.current().setNotificationCategories([message, question, open])
    }
}

/// Alerts stay off until HugiMuni has a basis for sending a device's push token to Apple's push service in the US
/// (brnrd.dev/privacy, docs/legal/art-30-record.md). While off, the app never asks for notification permission and
/// never asks Apple for a push token, so there is no token to store or send. Turning them on is a new build.
enum Alerts {
    static let on = false
}

enum Quiet {
    private static let onKey = "quiet.on"
    private static let startKey = "quiet.start"
    private static let endKey = "quiet.end"

    static var on: Bool {
        get { UserDefaults.standard.bool(forKey: onKey) }
        set { UserDefaults.standard.set(newValue, forKey: onKey) }
    }
    static var start: Int {
        get { UserDefaults.standard.object(forKey: startKey) as? Int ?? 22 }
        set { UserDefaults.standard.set(newValue, forKey: startKey) }
    }
    static var end: Int {
        get { UserDefaults.standard.object(forKey: endKey) as? Int ?? 7 }
        set { UserDefaults.standard.set(newValue, forKey: endKey) }
    }

    static func covers(_ date: Date) -> Bool {
        guard on else { return false }
        let hour = Calendar.current.component(.hour, from: date)
        if start == end { return hour == start }
        if start < end { return hour >= start && hour < end }
        return hour >= start || hour < end
    }
}
