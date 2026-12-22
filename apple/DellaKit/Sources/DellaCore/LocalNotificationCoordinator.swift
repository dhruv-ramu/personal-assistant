import Foundation

// Keeps this device's pending local notifications equal to the server's authoritative schedule,
// and reports what iOS actually accepted. See docs/decisions/ADR-0003.

/// Deterministic local selection, identical to the server's: up to `reserve` slots for high
/// priority (earliest first), the rest by fire time; ties break on reminder id.
public enum LocalSelection {
    public static func select(_ items: [ScheduleItemDTO], cap: Int, reserve: Int, now: Date) -> [ScheduleItemDTO] {
        let future = items.compactMap { i -> (ScheduleItemDTO, Date)? in
            guard let d = i.fireDate, d > now else { return nil }
            return (i, d)
        }
        let ordered = future.sorted { a, b in
            if a.1 != b.1 { return a.1 < b.1 }
            if a.0.priority != b.0.priority { return a.0.priority > b.0.priority }
            return a.0.reminderId < b.0.reminderId
        }
        var chosen: [String: (ScheduleItemDTO, Date)] = [:]
        for x in ordered where chosen.count < min(reserve, cap) && x.0.priority >= 3 { chosen[x.0.reminderId] = x }
        for x in ordered where chosen.count < cap && chosen[x.0.reminderId] == nil { chosen[x.0.reminderId] = x }
        return ordered.filter { chosen[$0.0.reminderId] != nil }.map(\.0)
    }
}

public struct ReconcilePlan: Sendable, Equatable {
    public let desired: [ScheduleItemDTO]
    public let toAdd: [ScheduleItemDTO]
    public let toRemove: [String]
    public var checkInsToAdd: [CheckInDTO] = []
}

public enum ScheduleReconciler {
    /// Diff the device's pending requests against the desired schedule. Only Della-owned ids are
    /// ever removed; the local test notification is left alone. Provisional offline snoozes are
    /// kept while their action is still queued (`provisionalKeep`), and dropped once the server
    /// schedule contains the confirmed snooze.
    public static func plan(schedule: ScheduleDTO, pending: [PendingLocal], now: Date,
                            provisionalKeep: Set<String> = []) -> ReconcilePlan {
        let desired = LocalSelection.select(schedule.items, cap: schedule.clientPolicy.maxPending,
                                            reserve: schedule.clientPolicy.highPriorityReserve, now: now)
        let desiredIds = Set(desired.map(\.requestId))
        let pendingIds = Set(pending.map(\.id))
        let confirmedSnoozeParents = Set(schedule.items.filter { $0.kind == "snooze" }.compactMap(\.parentReminderId))
        let now0 = now
        let checkIns = (schedule.checkIns ?? []).filter { (DellaDates.parseInstant($0.fireAt) ?? .distantPast) > now0 }
        let checkInIds = Set(checkIns.map(\.requestId))
        var remove: [String] = []
        for p in pending {
            if p.id.hasPrefix(NotificationIDs.checkInPrefix), !checkInIds.contains(p.id) { remove.append(p.id) }
            if p.id.hasPrefix(NotificationIDs.reminderPrefix), !desiredIds.contains(p.id) { remove.append(p.id) }
            if p.id.hasPrefix(NotificationIDs.provisionalSnoozePrefix) {
                let rid = String(p.id.dropFirst(NotificationIDs.provisionalSnoozePrefix.count))
                if confirmedSnoozeParents.contains(rid) || !provisionalKeep.contains(rid) { remove.append(p.id) }
            }
        }
        let add = desired.filter { !pendingIds.contains($0.requestId) }
        return ReconcilePlan(desired: desired, toAdd: add, toRemove: remove.sorted(),
                             checkInsToAdd: checkIns.filter { !pendingIds.contains($0.requestId) })
    }
}

public protocol ScheduleAPI: Sendable {
    func notificationSchedule() async throws -> ScheduleDTO
    func sendReceipt(_ receipt: ClientReceiptRequest) async throws -> ReceiptResultDTO
}

/// Persisted sync bookkeeping (UserDefaults in the app, in-memory in tests).
public protocol SyncStateStore: Sendable {
    func appliedRevision() -> Int?
    func setAppliedRevision(_ r: Int)
    func lastSync() -> Date?
    func setLastSync(_ d: Date)
}

public final class InMemorySyncStateStore: SyncStateStore, @unchecked Sendable {
    private let lock = NSLock()
    private var rev: Int?
    private var last: Date?
    public init() {}
    public func appliedRevision() -> Int? { lock.withLock { rev } }
    public func setAppliedRevision(_ r: Int) { lock.withLock { rev = r } }
    public func lastSync() -> Date? { lock.withLock { last } }
    public func setLastSync(_ d: Date) { lock.withLock { last = d } }
}

public final class UserDefaultsSyncStateStore: SyncStateStore, @unchecked Sendable {
    private let defaults: UserDefaults
    public init(defaults: UserDefaults = .standard) { self.defaults = defaults }
    public func appliedRevision() -> Int? { defaults.object(forKey: "della.notif.rev") as? Int }
    public func setAppliedRevision(_ r: Int) { defaults.set(r, forKey: "della.notif.rev") }
    public func lastSync() -> Date? { defaults.object(forKey: "della.notif.lastSync") as? Date }
    public func setLastSync(_ d: Date) { defaults.set(d, forKey: "della.notif.lastSync") }
}

public struct SyncReport: Sendable, Equatable {
    public enum Outcome: Sendable, Equatable {
        case applied
        case ignoredOlderRevision(received: Int, applied: Int)
        case permissionMissing(NotificationPermission)
        case offline
        case failed(String)
    }
    public let outcome: Outcome
    public let revision: Int?
    public let permission: NotificationPermission
    public let confirmedIds: [String]
    public let failedIds: [String]
    public let removedIds: [String]
    public let pendingCount: Int
    public let nextFireAt: Date?
    public let at: Date
    public let receiptSent: Bool

    /// True only when iOS accepted every desired request and the server got the receipt.
    public var fullyConfirmed: Bool { outcome == .applied && failedIds.isEmpty && receiptSent }
}

public actor LocalNotificationCoordinator {
    private let api: ScheduleAPI
    private let center: NotificationCenterClient
    private let store: SyncStateStore
    private let now: @Sendable () -> Date
    private let timezone: @Sendable () -> String
    private var inFlight: Task<SyncReport, Never>?
    /// False on secondary devices (the Mac): they show copies of the alerts but never report a
    /// schedule, so the server's delivery record stays about the phone.
    private let sendsReceipts: Bool

    public init(api: ScheduleAPI, center: NotificationCenterClient, store: SyncStateStore,
                now: @escaping @Sendable () -> Date = { Date() },
                timezone: @escaping @Sendable () -> String = { TimeZone.current.identifier },
                sendsReceipts: Bool = true) {
        self.api = api; self.center = center; self.store = store; self.now = now; self.timezone = timezone
        self.sendsReceipts = sendsReceipts
    }

    public var appliedRevision: Int? { store.appliedRevision() }

    /// Fetch -> reconcile -> report. Calls are serialized so an older in-flight response can never
    /// undo a newer applied revision.
    public func sync(provisionalKeep: Set<String> = []) async -> SyncReport {
        let previous = inFlight
        let task = Task { [weak self] () -> SyncReport in
            _ = await previous?.value
            guard let self else { return SyncReport.empty }
            return await self.fetchAndApply(provisionalKeep: provisionalKeep)
        }
        inFlight = task
        return await task.value
    }

    private func fetchAndApply(provisionalKeep: Set<String>) async -> SyncReport {
        let permission = await center.permission()
        let schedule: ScheduleDTO
        do { schedule = try await api.notificationSchedule() } catch {
            let pending = await center.pending()
            let outcome: SyncReport.Outcome = (error as? DellaError) == .offline ? .offline : .failed(String(describing: error))
            return SyncReport(outcome: outcome, revision: store.appliedRevision(), permission: permission, confirmedIds: [],
                              failedIds: [], removedIds: [], pendingCount: pending.count,
                              nextFireAt: pending.compactMap(\.fireAt).min(), at: now(), receiptSent: false)
        }
        return await apply(schedule, permission: permission, provisionalKeep: provisionalKeep)
    }

    /// Apply one schedule generation. Exposed for tests (out-of-order delivery, T32).
    public func apply(_ schedule: ScheduleDTO, permission: NotificationPermission? = nil,
                      provisionalKeep: Set<String> = []) async -> SyncReport {
        let permission = await permissionOr(permission)
        if let applied = store.appliedRevision(), schedule.scheduleRevision < applied {
            let pending = await center.pending()
            return SyncReport(outcome: .ignoredOlderRevision(received: schedule.scheduleRevision, applied: applied),
                              revision: applied, permission: permission, confirmedIds: [], failedIds: [], removedIds: [],
                              pendingCount: pending.count, nextFireAt: pending.compactMap(\.fireAt).min(), at: now(),
                              receiptSent: false)
        }
        let pending = await center.pending()
        let plan = ScheduleReconciler.plan(schedule: schedule, pending: pending, now: now(), provisionalKeep: provisionalKeep)
        // Removing stale requests is always safe, even without permission.
        await center.remove(ids: plan.toRemove)
        var failed: [FailedRequestDTO] = []
        if permission.canSchedule {
            for item in plan.toAdd {
                guard let req = LocalRequest(item: item, revision: schedule.scheduleRevision) else {
                    failed.append(FailedRequestDTO(requestId: item.requestId, errorCode: "invalid_fire_at")); continue
                }
                do { try await center.add(req) } catch {
                    failed.append(FailedRequestDTO(requestId: item.requestId, errorCode: "ios_rejected"))
                }
            }
            for c in plan.checkInsToAdd {
                guard let at = DellaDates.parseInstant(c.fireAt) else { continue }
                try? await center.add(LocalRequest(
                    id: c.requestId, title: c.displayTitle, body: c.displayBody, fireAt: at,
                    categoryId: NotificationIDs.checkInCategory, threadId: "della.checkin",
                    userInfo: [NotificationIDs.Key.checkIn: c.kind, NotificationIDs.Key.date: c.date]))
            }
        }
        // Confirm from what iOS actually holds, not from what we asked for.
        let after = await center.pending()
        let held = Set(after.map(\.id))
        let confirmed = plan.desired.map(\.requestId).filter { held.contains($0) }
        let failedIds = failed.map(\.requestId)
        // Receipts and counts cover task reminders only; check-ins aren't server reminder rows.
        let managed = after.filter { $0.id.hasPrefix(NotificationIDs.reminderPrefix) || $0.id.hasPrefix(NotificationIDs.provisionalSnoozePrefix) }
        let next = managed.compactMap(\.fireAt).min()
        let fmt = Date.ISO8601FormatStyle()
        let receipt = ClientReceiptRequest(
            clientEventId: UUID().uuidString.lowercased(), scheduleRevision: schedule.scheduleRevision,
            permission: permission.rawValue, observedAt: now().formatted(fmt), timezone: timezone(),
            scheduled: confirmed, failed: failed, pendingCount: min(managed.count, 64), nextFireAt: next?.formatted(fmt))
        let sent = sendsReceipts ? (try? await api.sendReceipt(receipt)) != nil : false
        store.setAppliedRevision(schedule.scheduleRevision)
        if sent || !sendsReceipts { store.setLastSync(now()) }
        let outcome: SyncReport.Outcome = permission.canSchedule ? .applied : .permissionMissing(permission)
        return SyncReport(outcome: outcome, revision: schedule.scheduleRevision, permission: permission,
                          confirmedIds: confirmed, failedIds: failedIds, removedIds: plan.toRemove,
                          pendingCount: managed.count, nextFireAt: next, at: now(), receiptSent: sent)
    }

    private func permissionOr(_ p: NotificationPermission?) async -> NotificationPermission {
        if let p { return p }
        return await center.permission()
    }

    // MARK: local-only operations

    /// A real local notification `seconds` from now. Returns true only if iOS then lists it as
    /// pending (acceptance), which is still not proof that it will be displayed.
    public func scheduleTest(after seconds: TimeInterval = 120) async throws -> Bool {
        let id = NotificationIDs.testPrefix + UUID().uuidString.lowercased()
        try await center.add(LocalRequest(id: id, title: "Della test reminder",
                                          body: "If you can read this, local reminders can reach you.",
                                          fireAt: now().addingTimeInterval(seconds), categoryId: "DELLA_TEST", threadId: "della.test"))
        return await center.pending().contains { $0.id == id }
    }

    /// Offline snooze: one provisional local follow-up per originating reminder. The id is
    /// derived from the reminder id, so duplicate callbacks replace rather than multiply (T42).
    public func scheduleProvisionalSnooze(reminderId: String, taskId: String, minutes: Int) async throws {
        try await center.add(LocalRequest(
            id: NotificationIDs.provisionalSnooze(reminderId), title: "Della reminder (snoozed)",
            body: "Snoozed on this iPhone while offline; Della will confirm when it reconnects.",
            fireAt: now().addingTimeInterval(TimeInterval(minutes * 60)),
            threadId: "della.task.\(taskId)",
            userInfo: [NotificationIDs.Key.reminderId: reminderId, NotificationIDs.Key.taskId: taskId,
                       NotificationIDs.Key.provisional: "1"]))
    }

    /// Optimistic local cancellation (task completed while offline, or reminder acknowledged).
    @discardableResult
    public func removeForTask(_ taskId: String) async -> [String] {
        let ids = await center.pending().filter { $0.userInfo[NotificationIDs.Key.taskId] == taskId && $0.id.hasPrefix("della.") }.map(\.id)
        await center.remove(ids: ids)
        return ids
    }

    @discardableResult
    public func removeReminder(_ reminderId: String, includingFollowUps: Bool) async -> [String] {
        let ids = await center.pending().filter { p in
            p.id == NotificationIDs.reminder(reminderId)
                || (includingFollowUps && p.userInfo[NotificationIDs.Key.parentReminderId] == reminderId)
        }.map(\.id)
        await center.remove(ids: ids)
        return ids
    }

    public func pending() async -> [PendingLocal] { await center.pending() }
}

extension SyncReport {
    static let empty = SyncReport(outcome: .failed("cancelled"), revision: nil, permission: .unknown, confirmedIds: [],
                                  failedIds: [], removedIds: [], pendingCount: 0, nextFireAt: nil, at: Date(), receiptSent: false)
}

/// Whether a server schedule copy is too old to trust (T43).
public func scheduleIsStale(lastSync: Date?, now: Date, staleAfter: TimeInterval = 86_400) -> Bool {
    guard let lastSync else { return true }
    return now.timeIntervalSince(lastSync) > staleAfter
}
