import Foundation

// Wire types mirror docs/api.md. Server JSON is snake_case; decoding converts automatically.

public struct Envelope<T: Decodable & Sendable>: Decodable, Sendable {
    public let data: T
    public let meta: Meta
}

public struct Meta: Decodable, Sendable {
    public let traceId: String?
    public let nextCursor: AnyCursor?
}

/// Task cursors are opaque strings; message cursors are integers.
public enum AnyCursor: Decodable, Sendable, Equatable {
    case string(String)
    case int(Int)

    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let i = try? c.decode(Int.self) { self = .int(i) } else { self = .string(try c.decode(String.self)) }
    }
}

public struct APIErrorBody: Decodable, Sendable {
    public struct Inner: Decodable, Sendable {
        public let code: String
        public let message: String
        public let retryable: Bool
    }
    public let error: Inner
    public let meta: Meta?
}

public struct TokensDTO: Decodable, Sendable {
    public let accessToken: String
    public let accessExpiresAt: String
    public let refreshToken: String
    public let refreshExpiresAt: String
    public let deviceId: String
}

public struct PairStartDTO: Decodable, Sendable {
    public let challengeId: String
    public let expiresAt: String
}

public struct DueDTO: Codable, Sendable, Equatable, Hashable {
    public enum Kind: String, Codable, Sendable { case none, date, datetime }
    public let kind: Kind
    public let at: String?
    public let on: String?
    public let timezone: String?
    public let floating: Bool?

    public init(kind: Kind, at: String? = nil, on: String? = nil, timezone: String? = nil, floating: Bool? = nil) {
        self.kind = kind; self.at = at; self.on = on; self.timezone = timezone; self.floating = floating
    }

    public static let none = DueDTO(kind: .none)
}

public struct SourceDTO: Codable, Sendable, Equatable, Hashable {
    public let kind: String
    public let ref: String?
}

public struct TaskDTO: Decodable, Sendable, Identifiable, Equatable, Hashable {
    public let id: String
    public let title: String
    public let detail: String?
    public let state: String
    public let priority: Int
    public let domain: String?
    public let due: DueDTO
    public let isOverdue: Bool
    public let version: Int
    public let source: SourceDTO
    public let completedAt: String?
    public let createdAt: String
    public let updatedAt: String
    public let history: [TaskEventDTO]?
    public let reminders: [ReminderDTO]?
    // Gate B2 (optional so older payloads decode)
    public let priorityLabel: String?
    public let reminderPolicy: String?
    public let remindAt: String?
    public let notificationsMuted: Bool?
    public let dueSourceText: String?
    public let reminderSummary: ReminderSummaryDTO?
    // Gate B3
    public let recurrence: RecurrenceDTO?
    public let seriesId: String?
    public let occurrenceIndex: Int?
    public let project: String?
    public let parentTaskId: String?
    public let isHabit: Bool?
    public let locationReminder: LocationReminderDTO?
    public let subtasks: [TaskDTO]?

    public var isOpen: Bool { state != "completed" && state != "cancelled" }
    public var isWaiting: Bool { state == "waiting" || state == "blocked" }
}

/// Fires on the iPhone (on-device geofence) when the owner arrives at / leaves a place.
public struct LocationReminderDTO: Codable, Sendable, Equatable, Hashable {
    public var label: String
    public var latitude: Double
    public var longitude: Double
    public var radiusM: Int
    public var on: String  // arrive | leave
    public init(label: String, latitude: Double, longitude: Double, radiusM: Int = 150, on: String = "arrive") {
        self.label = label; self.latitude = latitude; self.longitude = longitude; self.radiusM = radiusM; self.on = on
    }
}

public struct HabitDTO: Decodable, Sendable, Equatable, Identifiable {
    public var id: String { seriesId }
    public let seriesId: String
    public let task: TaskDTO
    public let streak: Int
    public let best: Int
    public let doneToday: Bool
    public let completedTotal: Int
}

public struct ProjectDTO: Decodable, Sendable, Equatable, Identifiable, Hashable {
    public var id: String { name }
    public let name: String
    public let open: Int
    public let total: Int
}

public struct ReactionResultDTO: Decodable, Sendable {
    public struct Effect: Decodable, Sendable {
        public let kind: String
        public let task: TaskDTO?
    }
    public let message: MessageDTO
    public let effect: Effect?
}

public struct RecurrenceDTO: Codable, Sendable, Equatable, Hashable {
    public var freq: String            // daily | weekly | monthly
    public var interval: Int
    public var weekdays: [Int]         // 0 = Monday
    public var monthDayRule: String    // last_day | skip
    public var count: Int?
    public var until: String?          // YYYY-MM-DD
    public var description: String?    // server-rendered, response only

    public init(freq: String, interval: Int = 1, weekdays: [Int] = [], monthDayRule: String = "last_day",
                count: Int? = nil, until: String? = nil) {
        self.freq = freq; self.interval = interval; self.weekdays = weekdays; self.monthDayRule = monthDayRule
        self.count = count; self.until = until; self.description = nil
    }

    enum CodingKeys: String, CodingKey { case freq, interval, weekdays, monthDayRule, count, until, description }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(freq, forKey: .freq)
        try c.encode(interval, forKey: .interval)
        try c.encode(weekdays, forKey: .weekdays)
        try c.encode(monthDayRule, forKey: .monthDayRule)
        try c.encodeIfPresent(count, forKey: .count)
        try c.encodeIfPresent(until, forKey: .until)
    }
}

public struct ReminderSummaryDTO: Decodable, Sendable, Equatable, Hashable {
    public let policy: String?
    public let muted: Bool
    public let upcomingCount: Int
    public let nextFireAt: String?
    public let remindAt: String?
}

public struct TaskEventDTO: Decodable, Sendable, Equatable, Hashable {
    public let type: String
    public let previousState: String?
    public let newState: String?
    public let version: Int
    public let actor: String
    public let occurredAt: String
}

public struct ReminderDTO: Decodable, Sendable, Equatable, Hashable, Identifiable {
    public let id: String
    public let kind: String
    public let fireAt: String
    public let state: String
    public let taskVersion: Int
    // Gate B2
    public let taskId: String?
    public let offsetMinutes: Int?
    public let escalationStage: Int?
    public let parentId: String?
    public let snoozeCount: Int?
    public let policy: String?
    public let requestId: String?
    public let firedAt: String?
    public let acknowledgedAt: String?

    /// Whether the owner can still act on it (acknowledge/snooze).
    public var isActionable: Bool { state == "scheduled" || state == "fired" }

    /// Plain-language state. "fired" only means its time passed on the server; it never claims
    /// the owner saw it, and an unanswered reminder is "Not acknowledged", never "Ignored".
    public var stateLabel: String {
        switch state {
        case "scheduled": "Scheduled"
        case "fired": "Not acknowledged"
        case "acknowledged": "Acknowledged"
        case "snoozed": "Snoozed"
        case "superseded": "Replaced by a newer plan"
        case "cancelled": "Cancelled"
        case "obsolete": "No longer needed"
        default: state.capitalized
        }
    }
}

public struct ProposalDTO: Decodable, Sendable, Equatable, Hashable {
    public let type: String
    public let text: String
    public let title: String?
    public let due: DueDTO?
    public let priority: Int?
    public let kind: String?
    public let subject: String?
    public let object: String?
    public let dueSourceText: String?
    public let reminderPolicy: String?
    // task_update_proposal
    public let taskId: String?
    public let taskVersion: Int?
    public let taskTitle: String?
    public let before: [String: String]?
    public let changes: TaskChangesDTO?
}

/// A proposed change to an existing task (absent = unchanged).
public struct TaskChangesDTO: Decodable, Sendable, Equatable, Hashable {
    public let title: String?
    public let due: DueDTO?
    public let priority: Int?
    public let `repeat`: String?
    public let repeatInterval: Int?
    public let markDone: Bool?
}

public struct MessageDTO: Decodable, Sendable, Identifiable, Equatable, Hashable {
    public let id: String
    public let seq: Int
    public let role: String
    public let body: String
    public let domain: String?
    public let clientMessageId: String?
    public let replyToId: String?
    public let isMock: Bool
    public let modelProvider: String?
    public let proposal: ProposalDTO?
    public let proposalState: String?
    public let createdAt: String
    // Gate B1 (optional so Gate A payloads still decode)
    public let conversationId: String?
    public let status: String?
    public let runId: String?
    public let sources: [SourceRefDTO]?
    public let attachments: [ArtifactDTO]?
    // Owner-side metadata: pin, tapback, the task a nudge is about.
    public let pinned: Bool?
    public let reaction: String?
    public let refTaskId: String?

    /// pending/processing replies are still being generated.
    public var isGenerating: Bool { status == "pending" || status == "processing" }
}

public struct ConfirmResultDTO: Decodable, Sendable {
    public let status: String
    public let tool: String
    public let sideEffectIds: [String]
    public let task: TaskDTO?
}

public struct IntegrationDTO: Decodable, Sendable, Identifiable, Equatable {
    public var id: String { provider }
    public let provider: String
    public let label: String
    public let status: String
    public let connected: Bool
    public let lastSuccessfulSyncAt: String?
    public let availableIn: String
}

public struct DeviceDTO: Decodable, Sendable, Identifiable, Equatable {
    public let id: String
    public let platform: String
    public let name: String
    public let createdAt: String
    public let lastSeenAt: String?
    public let revokedAt: String?
    public let isCurrent: Bool
}

public struct MeDTO: Decodable, Sendable, Equatable {
    public struct Domain: Decodable, Sendable, Equatable {
        public let slug: String
        public let label: String
        public init(slug: String, label: String) { self.slug = slug; self.label = label }
    }
    public let displayName: String
    public let homeTimezone: String
    public let currentTimezone: String
    /// Home zone follows the owner's devices (default). Optional: older servers omit it.
    public let timezoneFollowsDevice: Bool?
    public let deviceId: String
    public let domains: [Domain]
}

public struct NotificationStatusDTO: Decodable, Sendable, Equatable {
    public struct Local: Decodable, Sendable, Equatable {
        public let enabledOnServer: Bool
        public let thisDevice: DeviceNotificationDTO
    }
    public struct Remote: Decodable, Sendable, Equatable { public let status: String }
    public struct Service: Decodable, Sendable, Equatable {
        public let status: String
        public let reasons: [String]
    }
    public let local: Local?
    public let remotePush: Remote?
    public let reminderService: Service?
    public let coverage: String?
    public let cloudMonitor: String?
    public let serverPush: String
    public let deliverySink: String
    public let note: String
}

public struct DeviceNotificationDTO: Decodable, Sendable, Equatable {
    public let status: String
    public let permission: String
    public let lastReceiptAt: String?
    public let lastAppliedRevision: Int?
    public let currentRevision: Int
    public let pendingLocalCount: Int?
    public let nextLocalFireAt: String?
    public let lastError: String?
    public let stale: Bool
}

// MARK: requests

public struct TaskCreateRequest: Codable, Sendable, Equatable {
    public var title: String
    public var detail: String?
    public var priority: Int
    public var due: DueDTO
    public var securityDomain: String
    public var reminderPolicy: String?
    public var remindAt: String?
    public var recurrence: RecurrenceDTO?
    public var project: String?
    public var parentTaskId: String?
    public var isHabit: Bool?
    public var locationReminder: LocationReminderDTO?

    public init(title: String, detail: String? = nil, priority: Int = 2, due: DueDTO = .none, securityDomain: String = "personal",
                reminderPolicy: String? = nil, remindAt: String? = nil, recurrence: RecurrenceDTO? = nil,
                project: String? = nil, parentTaskId: String? = nil, isHabit: Bool? = nil,
                locationReminder: LocationReminderDTO? = nil) {
        self.title = title; self.detail = detail; self.priority = priority; self.due = due; self.securityDomain = securityDomain
        self.reminderPolicy = reminderPolicy; self.remindAt = remindAt; self.recurrence = recurrence
        self.project = project; self.parentTaskId = parentTaskId; self.isHabit = isHabit; self.locationReminder = locationReminder
    }
}

public struct TaskPatchRequest: Encodable, Sendable {
    public var title: String?
    public var detail: String?
    public var priority: Int?
    public var due: DueDTO?
    public var securityDomain: String?
    public var reminderPolicy: String?
    public var notificationsMuted: Bool?
    /// nil = leave unchanged; .some(nil) = stop repeating; .some(rule) = set.
    public var recurrence: RecurrenceDTO??
    /// Same tri-state: nil = unchanged, .some(nil) = clear.
    public var project: String??
    public var locationReminder: LocationReminderDTO??
    public var isHabit: Bool?
    public init(title: String? = nil, detail: String? = nil, priority: Int? = nil, due: DueDTO? = nil,
                securityDomain: String? = nil, reminderPolicy: String? = nil, notificationsMuted: Bool? = nil,
                recurrence: RecurrenceDTO?? = nil) {
        self.title = title; self.detail = detail; self.priority = priority; self.due = due
        self.securityDomain = securityDomain; self.reminderPolicy = reminderPolicy; self.notificationsMuted = notificationsMuted
        self.recurrence = recurrence
    }

    enum CodingKeys: String, CodingKey {
        case title, detail, priority, due, securityDomain, reminderPolicy, notificationsMuted, recurrence
        case project, locationReminder, isHabit
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(title, forKey: .title)
        try c.encodeIfPresent(detail, forKey: .detail)
        try c.encodeIfPresent(priority, forKey: .priority)
        try c.encodeIfPresent(due, forKey: .due)
        try c.encodeIfPresent(securityDomain, forKey: .securityDomain)
        try c.encodeIfPresent(reminderPolicy, forKey: .reminderPolicy)
        try c.encodeIfPresent(notificationsMuted, forKey: .notificationsMuted)
        switch recurrence {
        case .none: break
        case .some(.none): try c.encodeNil(forKey: .recurrence)
        case .some(.some(let r)): try c.encode(r, forKey: .recurrence)
        }
        switch project {
        case .none: break
        case .some(.none): try c.encodeNil(forKey: .project)
        case .some(.some(let p)): try c.encode(p, forKey: .project)
        }
        switch locationReminder {
        case .none: break
        case .some(.none): try c.encodeNil(forKey: .locationReminder)
        case .some(.some(let l)): try c.encode(l, forKey: .locationReminder)
        }
        try c.encodeIfPresent(isHabit, forKey: .isHabit)
    }
}

public struct TimezoneRequest: Encodable, Sendable, Equatable {
    public var timezone: String
    public var followDevice: Bool?
    public init(timezone: String, followDevice: Bool? = nil) { self.timezone = timezone; self.followDevice = followDevice }
}

public struct TimezoneResultDTO: Decodable, Sendable, Equatable {
    public let homeTimezone: String
    public let currentTimezone: String
    public let timezoneFollowsDevice: Bool
}

/// Each device reports its zone only when *its own* zone changes (or the first time), so a Mac
/// left at home never keeps overriding the phone the owner travels with.
public enum TimeZoneReport {
    public static func shouldReport(current: String, lastReported: String?) -> Bool {
        current != lastReported
    }
}
