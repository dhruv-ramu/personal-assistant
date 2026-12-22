import DellaCore
import Foundation
import Observation

/// App-wide reminder state: permission, local schedule sync, offline actions and notification
/// taps. Every label it exposes is backed by evidence (iOS pending list, server receipt), never by
/// the mere fact that a request was sent.
@MainActor @Observable
public final class ReminderCenter {
    public private(set) var permission: NotificationPermission = .unknown
    public private(set) var lastReport: SyncReport?
    public private(set) var status: NotificationStatusDTO?
    public private(set) var pendingActions: [ReminderAction] = []
    public private(set) var syncing = false
    /// Short in-app message (foreground alert, action outcome, pending sync).
    public var banner: String?
    /// Set by a notification tap; MainTabs routes it to Task Detail.
    public var deepLinkTaskId: String?
    /// Set by a check-in notification tap ("morning_checkin" | "evening_review"); Today opens it.
    public var checkInRoute: String?
    /// Bumped whenever reminder/task state may have changed so screens reload.
    public private(set) var changeToken = 0
    /// Post-confirmation wording for chat proposals, keyed by message id. Only says reminders are
    /// on this iPhone when iOS accepted them and the server recorded the receipt.
    public private(set) var proposalOutcomes: [String: String] = [:]
    /// When the offline cache last pulled the server change feed successfully.
    public private(set) var cacheSyncedAt: Date?

    public var cacheSyncedLabel: String {
        cacheSyncedAt.map { $0.formatted(.relative(presentation: .named)) } ?? "earlier"
    }

    func loadCacheState() async { cacheSyncedAt = await cache.lastSync }

    let center: NotificationCenterClient
    let queue: ReminderActionQueue
    let store: SyncStateStore
    /// Offline read cache fed by the server change feed (Gate C).
    public let cache: SyncStore
    private var coordinator: LocalNotificationCoordinator?
    private var api: DellaAPI?
    private let clock: @Sendable () -> Date
    private let reportsSchedule: Bool
    /// Tests and demo use an in-memory center; never touch real notifications/location there.
    var isDemoCenter: Bool { center is InMemoryNotificationCenter }

    public init(center: NotificationCenterClient, queue: ReminderActionQueue, store: SyncStateStore,
                cache: SyncStore = SyncStore(directory: nil), clock: @escaping @Sendable () -> Date = { Date() },
                reportsSchedule: Bool = true) {
        self.center = center; self.queue = queue; self.store = store; self.cache = cache; self.clock = clock
        self.reportsSchedule = reportsSchedule
    }

    func attach(api: DellaAPI?, homeTimeZone: @escaping @Sendable () -> String) {
        self.api = api
        coordinator = api.map { LocalNotificationCoordinator(api: $0, center: center, store: store, now: clock, timezone: homeTimeZone,
                                                                 sendsReceipts: reportsSchedule) }
    }

    // MARK: derived state

    public var lastSyncAt: Date? { store.lastSync() }
    public var isStale: Bool { scheduleIsStale(lastSync: lastSyncAt, now: clock()) }
    public var hasPendingSync: Bool { !pendingActions.isEmpty }

    /// One honest line for Today/Settings, e.g. "Synced 2 min ago · Local reminders on".
    public var statusLine: String {
        let synced = lastSyncAt.map { "Synced \($0.formatted(.relative(presentation: .named)))" } ?? "Not synced yet"
        let local: String = switch permission {
        case .authorized, .provisional, .ephemeral: isStale ? "Local reminders may be out of date" : "Local reminders on"
        case .denied: "iPhone alerts are off"
        case .notDetermined: "iPhone alerts not set up"
        case .unknown: "Checking alerts…"
        }
        return hasPendingSync ? "\(synced) · \(local) · \(pendingActions.count) pending sync" : "\(synced) · \(local)"
    }

    public var nextLocalFireAt: Date? { lastReport?.nextFireAt }

    // MARK: lifecycle

    public func start() async {
        await loadCacheState()
        await center.registerCategories()
        await refreshPermission()
        await sync(reason: "launch")
    }

    public func refreshPermission() async {
        let before = permission
        permission = await center.permission()
        if before != .unknown, before != permission { await sync(reason: "permission_changed") }
    }

    /// Asks iOS only from an explicit owner action (Settings / onboarding button).
    public func requestPermission() async {
        if let granted = try? await center.requestPermission() {
            permission = granted
        } else {
            permission = await center.permission()
        }
        await sync(reason: "permission_requested")
    }

    public func sync(reason: String) async {
        guard let coordinator, let api, !syncing else { return }
        syncing = true
        defer { syncing = false }
        let results = await queue.flush(api: api)
        announce(results)
        let shared = await ShareInbox.process(api: api)
        if shared > 0 { banner = shared == 1 ? "Added 1 shared item to Tasks." : "Added \(shared) shared items to Tasks." }
        pendingActions = await queue.pending()
        let report = await coordinator.sync(provisionalKeep: await queue.provisionalSnoozeReminderIds())
        lastReport = report
        permission = report.permission
        status = try? await api.notificationStatus()
        if (try? await cache.pull(api, now: clock())) != nil { cacheSyncedAt = clock() }
        #if os(iOS)
        if !isDemoCenter { await LocationReminders.reconcile(cache: cache) }
        #endif
        if let b = try? await api.briefing() {
            let redact = (try? await api.notificationSettings())?.redactOnLockScreen ?? true
            WidgetBridge.write(briefing: b, redact: redact, now: clock())
        }
        changeToken += 1
    }

    // MARK: owner actions

    /// Schedules a real local notification ~2 minutes ahead and reports iOS acceptance only.
    public func sendTest(after seconds: TimeInterval = 120) async -> String {
        guard let coordinator else { return "Pair this device first." }
        await refreshPermission()
        guard permission.canSchedule else {
            return permission == .denied
                ? "iPhone alerts are off for Della. Turn them on in iOS Settings, then try again."
                : "Allow iPhone alerts first."
        }
        do {
            let accepted = try await coordinator.scheduleTest(after: seconds)
            let mins = Int(seconds / 60)
            return accepted
                ? "Scheduled for about \(mins) min from now. iOS accepted it; whether it shows or sounds depends on Focus, sound and notification settings. Lock the phone to test."
                : "iOS did not list the test notification as pending."
        } catch {
            return "iOS rejected the test notification."
        }
    }

    public func acknowledge(reminderId: String, taskId: String?, taskVersion: Int?) async {
        _ = try? await queue.enqueue(kind: .acknowledge, reminderId: reminderId, taskId: taskId, baseTaskVersion: taskVersion,
                                     at: clock())
        _ = await coordinator?.removeReminder(reminderId, includingFollowUps: true)
        await flushAndSync(offlineMessage: "Acknowledged on this iPhone · pending sync. The task is not marked done.")
    }

    public func snooze(reminderId: String, taskId: String?, taskVersion: Int?, minutes: Int = 15) async {
        _ = try? await queue.enqueue(kind: .snooze, reminderId: reminderId, taskId: taskId, baseTaskVersion: taskVersion,
                                     durationMinutes: minutes, at: clock())
        _ = await coordinator?.removeReminder(reminderId, includingFollowUps: true)
        let stillQueued = await queue.provisionalSnoozeReminderIds().contains(reminderId)
        if stillQueued || api == nil {
            // Try the server first; if it can't be reached, keep one provisional local follow-up.
            await flushAndSync(offlineMessage: nil)
            if await queue.provisionalSnoozeReminderIds().contains(reminderId), let taskId {
                try? await coordinator?.scheduleProvisionalSnooze(reminderId: reminderId, taskId: taskId, minutes: minutes)
                banner = "Snoozed \(minutes) min on this iPhone · pending sync. The due date is unchanged."
            }
        }
    }

    /// Online: completes on the server and re-syncs. Offline: queues completion, removes this
    /// task's local alerts optimistically and says so.
    public func complete(_ task: TaskDTO) async -> Bool {
        guard let api else { return false }
        do {
            _ = try await api.completeTask(id: task.id, version: task.version,
                                           idempotencyKey: "complete:\(task.id):v\(task.version)")
            _ = await coordinator?.removeForTask(task.id)
            await sync(reason: "task_completed")
            return true
        } catch DellaError.offline {
            _ = try? await queue.enqueue(kind: .completeTask, taskId: task.id, baseTaskVersion: task.version, at: clock())
            _ = await coordinator?.removeForTask(task.id)
            pendingActions = await queue.pending()
            banner = "Completed on this iPhone · pending sync. Its reminders were removed from this phone."
            return true
        } catch let e as DellaError {
            banner = e.userMessage
            return false
        } catch { return false }
    }

    /// Offline task creation: stored on this phone with a visible "Pending sync" state.
    public func queueCreate(_ req: TaskCreateRequest, id: UUID) async {
        _ = try? await queue.enqueue(kind: .createTask, taskId: nil, create: req, id: id, at: clock())
        pendingActions = await queue.pending()
        banner = "Saved on this iPhone · pending sync. Not on the server yet; reminders start after it syncs."
    }

    public func afterProposalConfirmed(messageId: String, task: TaskDTO?) async {
        await sync(reason: "proposal_confirmed")
        let horizon = clock().addingTimeInterval(21 * 86_400)
        let ids = (task?.reminders ?? [])
            .filter { $0.state == "scheduled" && (DellaDates.parseInstant($0.fireAt).map { $0 < horizon } ?? false) }
            .map { NotificationIDs.reminder($0.id) }
        let msg: String
        if task == nil {
            msg = "Saved."
        } else if ids.isEmpty {
            msg = "Task saved. No timed reminder scheduled in the next 3 weeks."
        } else if !permission.canSchedule {
            msg = "Task saved; iPhone notifications require setup (Settings › Notifications)."
        } else if let r = lastReport, r.receiptSent, Set(ids).isSubset(of: Set(r.confirmedIds)) {
            msg = ids.count == 1 ? "Saved. 1 reminder is scheduled on this iPhone."
                                 : "Saved. \(ids.count) reminders are scheduled on this iPhone."
        } else {
            msg = "Task saved; its reminders haven't reached this iPhone yet (pending sync)."
        }
        proposalOutcomes[messageId] = msg
    }

    // MARK: notification callbacks

    /// Handles a tap or action button from a delivered notification (any app state).
    public func handleResponse(actionId: String, userInfo: [String: String]) async {
        let rid = userInfo[NotificationIDs.Key.reminderId]
        let tid = userInfo[NotificationIDs.Key.taskId]
        let version = userInfo[NotificationIDs.Key.taskVersion].flatMap(Int.init)
        switch actionId {
        case NotificationIDs.acknowledge:
            if let rid { await acknowledge(reminderId: rid, taskId: tid, taskVersion: version) }
        case NotificationIDs.snooze15:
            if let rid { await snooze(reminderId: rid, taskId: tid, taskVersion: version) }
        default:  // default tap or OPEN_TASK
            if let kind = userInfo[NotificationIDs.Key.checkIn] { checkInRoute = kind }
            else if let tid { deepLinkTaskId = tid }
        }
    }

    /// A Della notification arrived while the app is open: show it in-app too.
    public func foregroundPresented(title: String) {
        banner = "Reminder: \(title)"
        changeToken += 1
    }

    // MARK: helpers

    private func flushAndSync(offlineMessage: String?) async {
        if api != nil { await sync(reason: "action") }
        pendingActions = await queue.pending()
        if hasPendingSync, let offlineMessage { banner = offlineMessage }
        changeToken += 1
    }

    private func announce(_ results: [(ReminderAction, ActionOutcome)]) {
        for (_, outcome) in results where outcome != .applied && outcome != .waiting {
            banner = outcome.message
        }
    }
}

/// Bridges UNUserNotificationCenterDelegate callbacks (which can arrive before any view exists)
/// to the ReminderCenter. Duplicate deliveries of the same response are processed once.
@MainActor
public final class NotificationInbox {
    public static let shared = NotificationInbox()
    private var target: ReminderCenter?
    private var buffered: [(String, String, [String: String])] = []
    private var seen: Set<String> = []

    public func attach(_ center: ReminderCenter) {
        target = center
        let items = buffered
        buffered.removeAll()
        Task { for (a, r, u) in items { await self.deliver(actionId: a, requestId: r, userInfo: u) } }
    }

    public func receive(actionId: String, requestId: String, userInfo: [String: String]) async {
        guard target != nil else { buffered.append((actionId, requestId, userInfo)); return }
        await deliver(actionId: actionId, requestId: requestId, userInfo: userInfo)
    }

    private func deliver(actionId: String, requestId: String, userInfo: [String: String]) async {
        let key = "\(requestId)|\(actionId)"
        guard !seen.contains(key) else { return }
        seen.insert(key)
        await target?.handleResponse(actionId: actionId, userInfo: userInfo)
    }

    public func presented(title: String) { target?.foregroundPresented(title: title) }

    // MARK: Della's messages (tap opens the thread; inline Reply sends a message)

    private var thread: ThreadStore?
    private var app: AppModel?
    private var bufferedMessages: [(String, String, String?)] = []

    public func attach(thread: ThreadStore, app: AppModel) {
        self.thread = thread
        self.app = app
        let items = bufferedMessages
        bufferedMessages.removeAll()
        Task { for (a, r, t) in items { await self.deliverMessage(actionId: a, requestId: r, text: t) } }
    }

    /// True if this response belongs to a Della message (handled here, not by reminders).
    nonisolated public static func isMessage(requestId: String) -> Bool { requestId.hasPrefix(NotificationIDs.messagePrefix) }

    public func receiveMessage(actionId: String, requestId: String, text: String?) async {
        guard thread != nil else { bufferedMessages.append((actionId, requestId, text)); return }
        await deliverMessage(actionId: actionId, requestId: requestId, text: text)
    }

    private func deliverMessage(actionId: String, requestId: String, text: String?) async {
        let key = "\(requestId)|\(actionId)"
        guard !seen.contains(key), let thread, let app else { return }
        seen.insert(key)
        if actionId == NotificationIDs.reply, let text, !text.isEmpty {
            await thread.reply(text, app)
        } else {
            thread.requestOpen()
        }
    }
}
