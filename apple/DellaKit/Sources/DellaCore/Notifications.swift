import Foundation
import UserNotifications

/// Gate A only reports notification readiness; it never claims a push was delivered.
public enum NotificationReadiness: String, Sendable {
    case notConfigured = "not_configured"    // server push (APNs) not set up yet
    case needsPermission = "needs_permission"
    case enabled
    case denied

    public var label: String {
        switch self {
        case .notConfigured: "Not configured"
        case .needsPermission: "Needs permission"
        case .enabled: "Enabled"
        case .denied: "Off in Settings"
        }
    }
}

public protocol NotificationClient: Sendable {
    /// Reads current state without prompting the user.
    func readiness(serverPushConfigured: Bool) async -> NotificationReadiness
}

public struct SystemNotificationClient: NotificationClient {
    public init() {}
    public func readiness(serverPushConfigured: Bool) async -> NotificationReadiness {
        guard serverPushConfigured else { return .notConfigured }
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        switch settings.authorizationStatus {
        case .authorized, .provisional, .ephemeral: return .enabled
        case .denied: return .denied
        default: return .needsPermission
        }
    }
}
