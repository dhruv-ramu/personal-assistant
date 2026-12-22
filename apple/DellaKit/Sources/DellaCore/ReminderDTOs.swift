import Foundation

// Gate B2 wire types: device notification schedule, receipts, reminder actions, settings,
// policies, preview and the daily briefing. Server JSON is snake_case.

public struct ScheduleItemDTO: Codable, Sendable, Equatable, Hashable, Identifiable {
    public var id: String { requestId }
    public let reminderId: String
    public let taskId: String
    public let taskVersion: Int
    public let requestId: String
    public let fireAt: String
    public let kind: String
    public let parentReminderId: String?
    public let priority: Int
    public let priorityLabel: String
    public let displayTitle: String
    public let displayBody: String
    public let redactOnLockScreen: Bool
    public let actionCategory: String
    public let threadId: String

    public init(reminderId: String, taskId: String, taskVersion: Int = 1, requestId: String? = nil, fireAt: String,
                kind: String = "deadline_offset", parentReminderId: String? = nil, priority: Int = 2,
                priorityLabel: String = "normal", displayTitle: String = "Della reminder",
                displayBody: String = "Open Della to see details.", redactOnLockScreen: Bool = true,
                actionCategory: String = NotificationIDs.category, threadId: String? = nil) {
        self.reminderId = reminderId; self.taskId = taskId; self.taskVersion = taskVersion
        self.requestId = requestId ?? NotificationIDs.reminder(reminderId); self.fireAt = fireAt; self.kind = kind
        self.parentReminderId = parentReminderId; self.priority = priority; self.priorityLabel = priorityLabel
        self.displayTitle = displayTitle; self.displayBody = displayBody; self.redactOnLockScreen = redactOnLockScreen
        self.actionCategory = actionCategory; self.threadId = threadId ?? "della.task.\(taskId)"
    }

    public var fireDate: Date? { DellaDates.parseInstant(fireAt) }
}

public struct ScheduleDTO: Codable, Sendable, Equatable {
    public struct Counts: Codable, Sendable, Equatable {
        public let pendingInHorizon: Int
        public let pendingBeyondHorizon: Int
        public let selectedForDevice: Int
        public let omittedByCap: Int
    }
    public struct ClientPolicy: Codable, Sendable, Equatable {
        public let maxPending: Int
        public let highPriorityReserve: Int
        public let reconcileOnForeground: Bool
        public let staleAfterSeconds: Int
    }
    public let scheduleRevision: Int
    public let generatedAt: String
    public let serverNow: String
    public let expiresAt: String
    public let timezone: String
    public let horizonDays: Int
    public let localNotificationsEnabled: Bool
    public let items: [ScheduleItemDTO]
    public let counts: Counts
    public let clientPolicy: ClientPolicy
    /// Opt-in morning/evening check-ins (finite, dated). Optional so older servers decode.
    public var checkIns: [CheckInDTO]?

    public init(scheduleRevision: Int, items: [ScheduleItemDTO], now: Date = .now, maxPending: Int = 48, reserve: Int = 8,
                expiresAt: Date? = nil, localNotificationsEnabled: Bool = true) {
        let fmt = Date.ISO8601FormatStyle()
        self.scheduleRevision = scheduleRevision
        generatedAt = now.formatted(fmt); serverNow = generatedAt
        self.expiresAt = (expiresAt ?? now.addingTimeInterval(86_400)).formatted(fmt)
        timezone = "UTC"; horizonDays = 21; self.localNotificationsEnabled = localNotificationsEnabled
        self.items = items
        counts = Counts(pendingInHorizon: items.count, pendingBeyondHorizon: 0, selectedForDevice: items.count, omittedByCap: 0)
        clientPolicy = ClientPolicy(maxPending: maxPending, highPriorityReserve: reserve, reconcileOnForeground: true, staleAfterSeconds: 86_400)
    }
}

public struct CheckInDTO: Codable, Sendable, Equatable, Hashable {
    public let requestId: String
    public let kind: String      // morning_checkin | evening_review
    public let date: String
    public let fireAt: String
    public let displayTitle: String
    public let displayBody: String
    public init(requestId: String, kind: String, date: String, fireAt: String, displayTitle: String, displayBody: String) {
        self.requestId = requestId; self.kind = kind; self.date = date; self.fireAt = fireAt
        self.displayTitle = displayTitle; self.displayBody = displayBody
    }
}

public struct PlanDTO: Decodable, Sendable, Equatable {
    public let date: String
    public let taskIds: [String]
    public let tasks: [TaskDTO]
    public let note: String?
    public let confirmedAt: String
    public let reviewedAt: String?
    public let version: Int
}

public struct PlanResponseDTO: Decodable, Sendable, Equatable {
    public let date: String
    public let plan: PlanDTO?
    public let suggested: [TaskDTO]
    public let note: String
}

public struct PlanRequest: Encodable, Sendable {
    public let taskIds: [String]
    public let note: String?
    public init(taskIds: [String], note: String? = nil) { self.taskIds = taskIds; self.note = note }
}

public struct FailedRequestDTO: Codable, Sendable, Equatable {
    public let requestId: String
    public let errorCode: String
    public init(requestId: String, errorCode: String) { self.requestId = requestId; self.errorCode = errorCode }
}

public struct ClientReceiptRequest: Encodable, Sendable, Equatable {
    public let clientEventId: String
    public let scheduleRevision: Int
    public let permission: String
    public let observedAt: String
    public let timezone: String?
    public let scheduled: [String]
    public let failed: [FailedRequestDTO]
    public let pendingCount: Int
    public let nextFireAt: String?
}

public struct ReceiptResultDTO: Decodable, Sendable, Equatable {
    public let recorded: Int
    public let alreadyRecorded: Int
    public let rejected: Int
    public let currentRevision: Int
    public let stale: Bool
}

public struct InteractionResultDTO: Decodable, Sendable, Equatable {
    public struct TaskRef: Decodable, Sendable, Equatable {
        public let id: String
        public let state: String
        public let version: Int
        public let changedSinceClient: Bool
    }
    public let outcome: String   // applied | noop | stale
    public let reason: String?
    public let action: String
    public let reminder: ReminderDTO
    public let newReminder: ReminderDTO?
    public let nextFireAt: String?
    public let task: TaskRef
    public let taskDueChanged: Bool
    public let inQuietHours: Bool
    public let scheduleRevision: Int
    public let replayed: Bool
}

public struct ReminderActionRequest: Encodable, Sendable {
    public let clientEventId: String
    public let baseTaskVersion: Int?
    public let clientObservedAt: String?
    public let durationMinutes: Int?
}

public struct NotificationPrefsDTO: Decodable, Sendable, Equatable {
    public struct Quiet: Decodable, Sendable, Equatable {
        public let enabled: Bool
        public let start: String
        public let end: String
        public let timezone: String
        public let followsHomeTimezone: Bool
        public let action: String
        public let highPriorityAction: String
    }
    public struct CheckIn: Decodable, Sendable, Equatable {
        public let enabled: Bool
        public let time: String
        public let available: Bool
    }
    public let defaultTimedPolicy: String
    public let dateOnlyPolicy: String
    public let quietHours: Quiet
    public let redactOnLockScreen: Bool
    public let escalationEnabled: Bool
    public let morningCheckin: CheckIn
    public let eveningReview: CheckIn
    /// Messages Della posts in the thread on its own (optional: older servers omit it).
    public struct Thread: Decodable, Sendable, Equatable {
        public let briefEnabled: Bool
        public let briefTime: String
        public let wrapEnabled: Bool
        public let wrapTime: String
        public let nudgesEnabled: Bool
        public let weeklyEnabled: Bool?
    }
    public let thread: Thread?
    public let scheduleRevision: Int
    public let version: Int
}

public struct NotificationPrefsPatch: Encodable, Sendable, Equatable {
    public var defaultTimedPolicy: String?
    public var dateOnlyPolicy: String?
    public var quietEnabled: Bool?
    public var quietStart: String?
    public var quietEnd: String?
    public var quietAction: String?
    public var quietHighPriorityAction: String?
    public var redactOnLockScreen: Bool?
    public var escalationEnabled: Bool?
    public var morningCheckinEnabled: Bool?
    public var morningCheckinTime: String?
    public var eveningReviewEnabled: Bool?
    public var eveningReviewTime: String?
    public var threadBriefEnabled: Bool?
    public var threadBriefTime: String?
    public var threadWrapEnabled: Bool?
    public var threadWrapTime: String?
    public var threadNudgesEnabled: Bool?
    public var threadWeeklyEnabled: Bool?
    public init() {}
}

public struct ReminderPolicyDTO: Decodable, Sendable, Equatable, Hashable, Identifiable {
    public var id: String { slug }
    public let slug: String
    public let name: String
    public let appliesTo: String
    public let offsetsMinutes: [Int]
    public let dateOnlyTime: String?
    public let escalate: Bool
    public let escalationDelayMinutes: Int
    public let maxEscalations: Int
    public let version: Int

    /// "1 day before, 1 hour before" style summary.
    public var summary: String {
        if appliesTo == "date_only" { return dateOnlyTime.map { "At \($0) on the due date" } ?? "No reminder" }
        if offsetsMinutes.isEmpty { return "No reminders" }
        let parts = offsetsMinutes.map(Self.offsetLabel)
        return parts.joined(separator: ", ") + (escalate ? " · one follow-up if not acknowledged" : "")
    }

    public static func offsetLabel(_ m: Int) -> String {
        if m == 0 { return "at the deadline" }
        if m % 1440 == 0 { return m == 1440 ? "1 day before" : "\(m / 1440) days before" }
        if m % 60 == 0 { return m == 60 ? "1 hour before" : "\(m / 60) hours before" }
        return "\(m) min before"
    }
}

public struct ReminderPreviewRequest: Encodable, Sendable, Equatable {
    public var due: DueDTO
    public var priority: Int
    public var reminderPolicy: String?
    public var remindAt: String?
    public init(due: DueDTO, priority: Int, reminderPolicy: String?, remindAt: String? = nil) {
        self.due = due; self.priority = priority; self.reminderPolicy = reminderPolicy; self.remindAt = remindAt
    }
}

public struct ReminderPreviewDTO: Decodable, Sendable, Equatable {
    public struct Item: Decodable, Sendable, Equatable, Hashable {
        public let fireAt: String
        public let kind: String
        public let offsetMinutes: Int?
        public let escalationStage: Int
    }
    public struct Skipped: Decodable, Sendable, Equatable, Hashable {
        public let kind: String
        public let reason: String
        public let fireAt: String?
    }
    public let policy: ReminderPolicyDTO?
    public let reminders: [Item]
    public let skipped: [Skipped]
    public let note: String
}

public struct BriefingDTO: Decodable, Sendable, Equatable {
    public struct Counts: Decodable, Sendable, Equatable {
        public let overdue: Int
        public let dueToday: Int
        public let next7Days: Int
        public let unacknowledgedReminders: Int
        public let waitingOrBlocked: Int
        public let openWithoutDue: Int
    }
    public struct Attention: Decodable, Sendable, Equatable, Identifiable {
        public var id: String { (reminder?.id ?? "") + task.id + type }
        public let type: String  // overdue_task | unacknowledged_reminder
        public let label: String?
        public let reminder: ReminderDTO?
        public let task: TaskDTO
    }
    public let date: String
    public let timezone: String
    public let generatedAt: String
    public let isToday: Bool
    public let counts: Counts
    public let needsAttention: [Attention]
    public let dueToday: [TaskDTO]
    public let next7Days: [TaskDTO]
    public let waiting: [TaskDTO]
    public let sources: [String: String]
    public let coverageNote: String
    public let lastTaskChangeAt: String?
    public let notifications: NotificationStatusDTO
    /// Present only when a calendar connector reports evidence (Gate D).
    public let calendar: CalendarBriefingDTO?
}

public struct CalendarBriefingDTO: Decodable, Sendable, Equatable {
    public struct Event: Decodable, Sendable, Equatable, Identifiable {
        public let id: String
        public let summary: String
        public let location: String?
        public let startAt: String?
        public let endAt: String?
        public let allDayDate: String?
    }
    public let status: String
    public let events: [Event]
    public let lastSuccessfulSyncAt: String?
}

public struct AuthorizeURLDTO: Decodable, Sendable { public let url: String; public let returnUrl: String }
