import Foundation

/// Offline-safe reminder and task actions (acknowledge, snooze, complete, create).
///
/// Same rules as the chat outbox (Outbox.swift): every entry is written to disk *before* any
/// network call, carries a client-generated UUID that the server uses for idempotency, and is
/// replayed in order. It is a separate queue because its entries are a different resource with
/// their own conflict outcomes; the two queues never hold the same item.
public struct ReminderAction: Codable, Sendable, Identifiable, Equatable {
    public enum Kind: String, Codable, Sendable { case acknowledge, snooze, completeTask, createTask }
    public enum State: String, Codable, Sendable { case pending, failed }

    public let id: UUID                 // client_event_id / idempotency key
    public let kind: Kind
    public let reminderId: String?
    public let taskId: String?
    public let baseTaskVersion: Int?
    public let durationMinutes: Int?
    public let createRequest: TaskCreateRequest?
    public let occurredAt: Date
    public let sequence: Int
    public var state: State
    public var attempts: Int
    public var lastError: String?
}

/// What happened when a queued action reached the server. Shown to the owner; never silent.
public enum ActionOutcome: Sendable, Equatable {
    case applied
    case alreadyDone(String)          // server no-op (e.g. already acknowledged)
    case stale(String)                // reminder superseded / task completed meanwhile
    case conflict(String)             // task changed elsewhere (version conflict)
    case rejected(String)             // validation; will not be retried
    case waiting                      // still offline; kept in the queue

    public var message: String {
        switch self {
        case .applied: "Synced."
        case .alreadyDone(let r): r == "already_acknowledged" ? "Already acknowledged." : "Already snoozed."
        case .stale(let r): r == "task_already_completed" ? "That task was already completed." : "That reminder was replaced by a newer schedule; nothing changed."
        case .conflict: "This task changed elsewhere. Reload to see the latest version."
        case .rejected(let m): m
        case .waiting: "Pending sync — will send when Della is reachable."
        }
    }
}

public protocol ReminderActionAPI: Sendable {
    func acknowledgeReminder(id: String, request: ReminderActionRequest) async throws -> InteractionResultDTO
    func snoozeReminder(id: String, request: ReminderActionRequest) async throws -> InteractionResultDTO
    func completeTask(id: String, version: Int, idempotencyKey: String) async throws -> TaskDTO
    func createTask(_ req: TaskCreateRequest, idempotencyKey: String) async throws -> TaskDTO
}

public actor ReminderActionQueue {
    private let url: URL?
    private var entries: [ReminderAction]
    private var nextSequence: Int
    private var flushing = false

    /// `directory == nil` keeps the queue in memory (tests, previews).
    public init(directory: URL?) {
        url = directory?.appendingPathComponent("reminder-actions.json")
        let loaded = url.flatMap { try? Data(contentsOf: $0) }.flatMap { try? JSONDecoder().decode([ReminderAction].self, from: $0) } ?? []
        entries = loaded
        nextSequence = (loaded.map(\.sequence).max() ?? 0) + 1
    }

    public func pending() -> [ReminderAction] { entries.sorted { $0.sequence < $1.sequence } }

    /// Reminder ids that have an unsent snooze (their provisional local alert must be kept).
    public func provisionalSnoozeReminderIds() -> Set<String> {
        Set(entries.filter { $0.kind == .snooze && $0.state == .pending }.compactMap(\.reminderId))
    }

    public func hasPendingCreate() -> Bool { entries.contains { $0.kind == .createTask } }

    /// Duplicate delivery of the same notification action (or a double tap) returns the existing
    /// entry instead of queueing a second action for the same reminder.
    @discardableResult
    public func enqueue(kind: ReminderAction.Kind, reminderId: String? = nil, taskId: String?, baseTaskVersion: Int? = nil,
                        durationMinutes: Int? = nil, create: TaskCreateRequest? = nil, id: UUID = UUID(),
                        at: Date = Date()) throws -> ReminderAction {
        if let reminderId, let existing = entries.first(where: { $0.kind == kind && $0.reminderId == reminderId }) {
            return existing
        }
        if kind == .completeTask, let taskId, let existing = entries.first(where: { $0.kind == .completeTask && $0.taskId == taskId }) {
            return existing
        }
        if let existing = entries.first(where: { $0.id == id }) { return existing }
        let e = ReminderAction(id: id, kind: kind, reminderId: reminderId, taskId: taskId, baseTaskVersion: baseTaskVersion,
                               durationMinutes: durationMinutes, createRequest: create, occurredAt: at, sequence: nextSequence,
                               state: .pending, attempts: 0, lastError: nil)
        nextSequence += 1
        entries.append(e)
        try persist()
        return e
    }

    /// Send queued actions in order. Stops at the first offline error so order is preserved.
    public func flush(api: ReminderActionAPI) async -> [(ReminderAction, ActionOutcome)] {
        guard !flushing else { return [] }
        flushing = true
        defer { flushing = false }
        var results: [(ReminderAction, ActionOutcome)] = []
        for e in pending() where e.state == .pending {
            let outcome = await send(e, api: api)
            if outcome == .waiting {
                update(e.id) { $0.attempts += 1; $0.lastError = "offline" }
                results.append((e, outcome))
                break
            }
            remove(e.id)
            results.append((e, outcome))
        }
        return results
    }

    private func send(_ e: ReminderAction, api: ReminderActionAPI) async -> ActionOutcome {
        let fmt = Date.ISO8601FormatStyle()
        let req = ReminderActionRequest(clientEventId: e.id.uuidString.lowercased(), baseTaskVersion: e.baseTaskVersion,
                                        clientObservedAt: e.occurredAt.formatted(fmt), durationMinutes: e.durationMinutes)
        do {
            switch e.kind {
            case .acknowledge, .snooze:
                guard let rid = e.reminderId else { return .rejected("Missing reminder.") }
                let r = e.kind == .acknowledge
                    ? try await api.acknowledgeReminder(id: rid, request: req)
                    : try await api.snoozeReminder(id: rid, request: req)
                switch r.outcome {
                case "applied": return .applied
                case "noop": return .alreadyDone(r.reason ?? "")
                default: return .stale(r.reason ?? "reminder_superseded")
                }
            case .completeTask:
                guard let tid = e.taskId, let v = e.baseTaskVersion else { return .rejected("Missing task.") }
                _ = try await api.completeTask(id: tid, version: v, idempotencyKey: "complete:\(e.id.uuidString.lowercased())")
                return .applied
            case .createTask:
                guard let c = e.createRequest else { return .rejected("Missing task.") }
                _ = try await api.createTask(c, idempotencyKey: "ios:\(e.id.uuidString.lowercased())")
                return .applied
            }
        } catch let err as DellaError {
            switch err {
            case .offline, .server, .rateLimited: return .waiting
            case .conflict(let code) where code == "already_completed": return .alreadyDone("already_completed")
            case .conflict(let code): return .conflict(code)
            case .notFound: return .stale("reminder_superseded")
            default: return .rejected(err.userMessage)
            }
        } catch {
            return .waiting
        }
    }

    public func remove(_ id: UUID) {
        entries.removeAll { $0.id == id }
        try? persist()
    }

    private func update(_ id: UUID, _ change: (inout ReminderAction) -> Void) {
        guard let i = entries.firstIndex(where: { $0.id == id }) else { return }
        change(&entries[i])
        try? persist()
    }

    private func persist() throws {
        guard let url else { return }
        let data = try JSONEncoder().encode(entries)
        #if os(iOS)
        try data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        #else
        try data.write(to: url, options: [.atomic])
        #endif
    }
}
