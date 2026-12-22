import Foundation
import UserNotifications

// Local notifications (Gate B2). These are real iOS local notifications scheduled with
// UNUserNotificationCenter; they need no paid Apple account and no APNs. A scheduled request is
// "iOS accepted it", never "the owner saw it".

/// Stable identifiers. Only requests with Della prefixes are ever removed by the app.
public enum NotificationIDs {
    public static let reminderPrefix = "della.rem."
    public static let provisionalSnoozePrefix = "della.psnooze."
    public static let testPrefix = "della.test."
    public static let checkInPrefix = "della.checkin."
    public static let category = "DELLA_REMINDER"
    public static let checkInCategory = "DELLA_CHECKIN"
    public static let acknowledge = "ACKNOWLEDGE"
    public static let snooze15 = "SNOOZE_15"
    public static let openTask = "OPEN_TASK"
    /// Della's replies (iMessage-style banners with inline Reply).
    public static let messagePrefix = "della.msg."
    public static let messageCategory = "DELLA_MESSAGE"
    public static let reply = "REPLY"
    public static func message(_ messageId: String) -> String { messagePrefix + messageId }

    public static func reminder(_ reminderId: String) -> String { reminderPrefix + reminderId }
    public static func provisionalSnooze(_ reminderId: String) -> String { provisionalSnoozePrefix + reminderId }

    /// userInfo carries identifiers only: never tokens, titles or task text.
    public enum Key {
        public static let reminderId = "reminder_id"
        public static let taskId = "task_id"
        public static let parentReminderId = "parent_reminder_id"
        public static let revision = "schedule_revision"
        public static let taskVersion = "task_version"
        public static let provisional = "provisional"
        public static let checkIn = "check_in"   // morning_checkin | evening_review
        public static let date = "date"
    }
}

public enum NotificationPermission: String, Sendable, Codable, Equatable {
    case notDetermined = "not_determined"
    case denied, authorized, provisional, ephemeral, unknown

    public var canSchedule: Bool { self == .authorized || self == .provisional || self == .ephemeral }

    public var label: String {
        switch self {
        case .authorized: "Enabled"
        case .provisional: "Quiet delivery (provisional)"
        case .ephemeral: "Enabled (temporary)"
        case .denied: "Off in iOS Settings"
        case .notDetermined: "Not asked yet"
        case .unknown: "Unknown"
        }
    }
}

public struct LocalRequest: Sendable, Equatable {
    public let id: String
    public let title: String
    public let body: String
    public let fireAt: Date
    public let categoryId: String
    public let threadId: String
    public let userInfo: [String: String]

    public init(id: String, title: String, body: String, fireAt: Date, categoryId: String = NotificationIDs.category,
                threadId: String = "della", userInfo: [String: String] = [:]) {
        self.id = id; self.title = title; self.body = body; self.fireAt = fireAt
        self.categoryId = categoryId; self.threadId = threadId; self.userInfo = userInfo
    }

    public init?(item: ScheduleItemDTO, revision: Int) {
        guard let date = item.fireDate else { return nil }
        var info = [NotificationIDs.Key.reminderId: item.reminderId,
                    NotificationIDs.Key.taskId: item.taskId,
                    NotificationIDs.Key.revision: String(revision),
                    NotificationIDs.Key.taskVersion: String(item.taskVersion)]
        if let p = item.parentReminderId { info[NotificationIDs.Key.parentReminderId] = p }
        self.init(id: item.requestId, title: item.displayTitle, body: item.displayBody, fireAt: date,
                  categoryId: item.actionCategory, threadId: item.threadId, userInfo: info)
    }
}

public struct PendingLocal: Sendable, Equatable {
    public let id: String
    public let fireAt: Date?
    public let userInfo: [String: String]
    public init(id: String, fireAt: Date?, userInfo: [String: String] = [:]) {
        self.id = id; self.fireAt = fireAt; self.userInfo = userInfo
    }
}

/// Testable seam over UNUserNotificationCenter.
public protocol NotificationCenterClient: Sendable {
    func permission() async -> NotificationPermission
    func requestPermission() async throws -> NotificationPermission
    func pending() async -> [PendingLocal]
    func add(_ request: LocalRequest) async throws
    func remove(ids: [String]) async
    func registerCategories() async
}

/// Absolute-instant trigger. Components are expressed in UTC with an explicit time zone, so the
/// alert fires at the same instant if the phone changes time zone (LA <-> Kolkata).
public enum LocalTrigger {
    public static let calendar: Calendar = {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "UTC") ?? .gmt
        return c
    }()

    public static func components(for date: Date) -> DateComponents {
        var comps = calendar.dateComponents([.year, .month, .day, .hour, .minute, .second], from: date)
        comps.calendar = calendar
        comps.timeZone = calendar.timeZone
        return comps
    }

    public static func make(_ date: Date) -> UNCalendarNotificationTrigger {
        UNCalendarNotificationTrigger(dateMatching: components(for: date), repeats: false)
    }
}

public struct SystemNotificationCenter: NotificationCenterClient {
    public init() {}

    private var center: UNUserNotificationCenter { UNUserNotificationCenter.current() }

    public func permission() async -> NotificationPermission {
        let s = await center.notificationSettings()
        return Self.map(s.authorizationStatus)
    }

    public func requestPermission() async throws -> NotificationPermission {
        _ = try await center.requestAuthorization(options: [.alert, .sound, .badge])
        return await permission()
    }

    public func pending() async -> [PendingLocal] {
        await center.pendingNotificationRequests().map { r in
            let fire = (r.trigger as? UNCalendarNotificationTrigger)?.nextTriggerDate()
                ?? (r.trigger as? UNTimeIntervalNotificationTrigger)?.nextTriggerDate()
            var info: [String: String] = [:]
            for (k, v) in r.content.userInfo { if let k = k as? String, let v = v as? String { info[k] = v } }
            return PendingLocal(id: r.identifier, fireAt: fire, userInfo: info)
        }
    }

    public func add(_ request: LocalRequest) async throws {
        let content = UNMutableNotificationContent()
        content.title = request.title
        content.body = request.body
        content.sound = .default
        content.categoryIdentifier = request.categoryId
        content.threadIdentifier = request.threadId
        content.userInfo = request.userInfo
        try await center.add(UNNotificationRequest(identifier: request.id, content: content,
                                                   trigger: LocalTrigger.make(request.fireAt)))
    }

    public func remove(ids: [String]) async {
        guard !ids.isEmpty else { return }
        center.removePendingNotificationRequests(withIdentifiers: ids)
    }

    public func registerCategories() async {
        let ack = UNNotificationAction(identifier: NotificationIDs.acknowledge, title: "Acknowledge", options: [])
        let snooze = UNNotificationAction(identifier: NotificationIDs.snooze15, title: "Snooze 15m", options: [])
        let open = UNNotificationAction(identifier: NotificationIDs.openTask, title: "Open Task", options: [.foreground])
        let cat = UNNotificationCategory(identifier: NotificationIDs.category, actions: [ack, snooze, open],
                                         intentIdentifiers: [], options: [])
        let checkIn = UNNotificationCategory(identifier: NotificationIDs.checkInCategory, actions: [],
                                             intentIdentifiers: [], options: [])
        let reply = UNTextInputNotificationAction(identifier: NotificationIDs.reply, title: "Reply", options: [],
                                                  textInputButtonTitle: "Send", textInputPlaceholder: "Message Della")
        let message = UNNotificationCategory(identifier: NotificationIDs.messageCategory, actions: [reply],
                                             intentIdentifiers: [], options: [])
        center.setNotificationCategories([cat, checkIn, message])
    }

    static func map(_ s: UNAuthorizationStatus) -> NotificationPermission {
        switch s {
        case .authorized: .authorized
        case .denied: .denied
        case .notDetermined: .notDetermined
        case .provisional: .provisional
        #if os(iOS)
        case .ephemeral: .ephemeral
        #endif
        @unknown default: .unknown
        }
    }
}

/// In-memory notification center for tests, previews and demo mode. Never touches iOS.
public actor InMemoryNotificationCenter: NotificationCenterClient {
    public private(set) var requests: [String: LocalRequest] = [:]
    public var currentPermission: NotificationPermission
    public var permissionAfterRequest: NotificationPermission
    public var rejectIds: Set<String> = []
    public private(set) var addCalls = 0

    public init(permission: NotificationPermission = .authorized, afterRequest: NotificationPermission = .authorized) {
        currentPermission = permission
        permissionAfterRequest = afterRequest
    }

    public func setPermission(_ p: NotificationPermission) { currentPermission = p }
    public func reject(_ ids: Set<String>) { rejectIds = ids }
    public func permission() async -> NotificationPermission { currentPermission }
    public func requestPermission() async throws -> NotificationPermission {
        if currentPermission == .notDetermined { currentPermission = permissionAfterRequest }
        return currentPermission
    }
    public func pending() async -> [PendingLocal] {
        requests.values.sorted { $0.id < $1.id }.map { PendingLocal(id: $0.id, fireAt: $0.fireAt, userInfo: $0.userInfo) }
    }
    public func add(_ request: LocalRequest) async throws {
        addCalls += 1
        if rejectIds.contains(request.id) { throw DellaError.validation("rejected by fake center") }
        requests[request.id] = request  // same identifier replaces, as on iOS
    }
    public func remove(ids: [String]) async { for id in ids { requests[id] = nil } }
    public func registerCategories() async {}
    public func seed(_ r: LocalRequest) { requests[r.id] = r }
}
