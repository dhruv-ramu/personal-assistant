import DellaCore
import Foundation
import Observation
import UserNotifications
#if os(macOS)
import AppKit
#endif

/// The owner's one continuous conversation with Della (iMessage-style). Owns the shared
/// ConversationModel, polls for new replies, posts "Della" banners with inline Reply when the
/// thread isn't on screen, and keeps the unread badge.
@MainActor @Observable
public final class ThreadStore {
    let conversation = ConversationModel(thread: ())
    public private(set) var unread = 0
    /// Bumped when a notification tap asks to open the thread.
    public private(set) var openRequested = 0
    /// Set by the thread screen while it is visible in an active window.
    public var isViewing = false {
        didSet { if isViewing && !oldValue { markRead() } }
    }

    private var tracking: ThreadTracking
    private let defaults: UserDefaults
    private let notifies: Bool
    private var poller: Task<Void, Never>?
    private static let key = "della.thread.tracking"
    static let pollSeconds: UInt64 = 20

    init(outbox: MessageOutbox?, isDemo: Bool, defaults: UserDefaults = .standard) {
        self.defaults = defaults
        notifies = !isDemo
        tracking = defaults.data(forKey: Self.key).flatMap { try? JSONDecoder().decode(ThreadTracking.self, from: $0) }
            ?? ThreadTracking()
        unread = tracking.unread
    }

    // MARK: lifecycle

    func start(_ app: AppModel) {
        guard notifies, poller == nil else { return }
        Task {
            #if os(macOS)
            await Self.requestPermissionIfNeeded()
            #endif
            await SystemNotificationCenter().registerCategories()
        }
        poller = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                await self.poll(app)
                try? await Task.sleep(nanoseconds: Self.pollSeconds * 1_000_000_000)
            }
        }
    }

    public func reset() {
        poller?.cancel(); poller = nil
        tracking = ThreadTracking()
        persist()
        unread = 0
        applyBadge()
    }

    /// Fetch anything newer than the cursor; refresh the open thread if something arrived.
    public func poll(_ app: AppModel) async {
        guard let api = app.api else { return }
        let after = tracking.started ? tracking.cursor : nil
        guard let page = try? await api.threadMessages(afterSeq: after, limit: 50) else { return }
        let hadNew = !page.isEmpty
        ingest(page, app)
        if hadNew && tracking.started && after != nil && isViewing { await conversation.reloadQuietly(app) }
    }

    func ingest(_ messages: [MessageDTO], _ app: AppModel) {
        let fresh = tracking.ingest(messages, viewing: isViewing)
        persist()
        unread = tracking.unread
        for m in fresh { post(m) }
        applyBadge()
    }

    public func markRead() {
        tracking.markSeen()
        persist()
        unread = 0
        applyBadge()
        guard notifies else { return }
        let center = UNUserNotificationCenter.current()
        Task {
            let ids = await center.deliveredNotifications().map(\.request.identifier)
                .filter { $0.hasPrefix(NotificationIDs.messagePrefix) }
            center.removeDeliveredNotifications(withIdentifiers: ids)
        }
    }

    // MARK: notification actions

    func reply(_ text: String, _ app: AppModel) async {
        markRead()
        await conversation.sendText(text, app)
    }

    public func requestOpen() { openRequested += 1 }

    // MARK: system

    private func post(_ m: MessageDTO) {
        guard notifies else { return }
        let content = UNMutableNotificationContent()
        content.title = "Della"
        let text = m.body.trimmingCharacters(in: .whitespacesAndNewlines)
        content.body = text.isEmpty ? "Della has a suggestion for you." : String(text.prefix(280))
        content.sound = .default
        content.categoryIdentifier = NotificationIDs.messageCategory
        content.threadIdentifier = "della.thread"
        content.userInfo = ["message_id": m.id]  // ids only
        content.badge = NSNumber(value: tracking.unread)
        let req = UNNotificationRequest(identifier: NotificationIDs.message(m.id), content: content, trigger: nil)
        UNUserNotificationCenter.current().add(req) { _ in }
    }

    private func applyBadge() {
        guard notifies else { return }
        let n = tracking.unread
        UNUserNotificationCenter.current().setBadgeCount(n) { _ in }
        #if os(macOS)
        NSApplication.shared.dockTile.badgeLabel = n > 0 ? String(n) : nil
        #endif
    }

    private func persist() {
        if let data = try? JSONEncoder().encode(tracking) { defaults.set(data, forKey: Self.key) }
    }

    static func requestPermissionIfNeeded() async {
        let center = UNUserNotificationCenter.current()
        if await center.notificationSettings().authorizationStatus == .notDetermined {
            _ = try? await center.requestAuthorization(options: [.alert, .sound, .badge])
        }
    }
}
