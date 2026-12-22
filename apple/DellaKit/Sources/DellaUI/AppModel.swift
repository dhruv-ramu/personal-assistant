import DellaCore
import Foundation
import Observation

/// Root app state: pairing phase, the API client and connectivity. Views read it from the
/// environment; it holds no tokens itself (those live in SessionManager + Keychain).
@MainActor @Observable
public final class AppModel {
    public enum Phase: Equatable { case launching, unpaired, paired, revoked }

    public private(set) var phase: Phase = .launching
    public private(set) var api: DellaAPI?
    public private(set) var me: MeDTO?
    public var serverURL: URL
    public var isOffline = false
    public let isDemo: Bool

    let store: CredentialStore
    let session: SessionManager
    let transport: HTTPTransport
    public let outbox: MessageOutbox?
    public let reminders: ReminderCenter
    public let lock = AppLock()
    /// The one continuous conversation with Della, shared by every screen that shows it.
    public let thread: ThreadStore

    public init(store: CredentialStore, transport: HTTPTransport = URLSessionTransport(),
                defaultServerURL: URL, outbox: MessageOutbox?,
                notificationCenter: NotificationCenterClient = SystemNotificationCenter(),
                actionQueue: ReminderActionQueue = ReminderActionQueue(directory: nil),
                syncStore: SyncStateStore = UserDefaultsSyncStateStore(),
                cache: SyncStore = SyncStore(directory: nil),
                deviceKey: DeviceKeyStore? = KeychainDeviceKey(),
                reportsReminderSchedule: Bool = true,
                isDemo: Bool = false) {
        self.store = store
        self.transport = transport
        self.serverURL = defaultServerURL
        self.outbox = outbox
        self.isDemo = isDemo
        self.session = SessionManager(store: store, deviceKey: isDemo ? nil : deviceKey)
        self.reminders = ReminderCenter(center: notificationCenter, queue: actionQueue, store: syncStore, cache: cache,
                                        reportsSchedule: reportsReminderSchedule)
        self.thread = ThreadStore(outbox: outbox, isDemo: isDemo)
    }

    private func attachReminders() {
        // Receipts report the phone's *active* zone; deadlines keep their own zones server-side.
        reminders.attach(api: api) { TimeZone.current.identifier }
        NotificationInbox.shared.attach(reminders)
        NotificationInbox.shared.attach(thread: thread, app: self)
        thread.start(self)
    }

    public var homeTimeZone: TimeZone {
        me.flatMap { TimeZone(identifier: $0.homeTimezone) } ?? .current
    }

    public func bootstrap() async {
        guard let creds = try? store.load() else { phase = .unpaired; return }
        serverURL = creds.serverURL
        api = DellaAPI(baseURL: creds.serverURL, transport: transport, session: session)
        phase = .paired
        attachReminders()
        await refreshProfile()
        if !isDemo { await reminders.start() }
    }

    public func pair(code: String, deviceName: String, platform: String) async throws {
        try await PairingService(serverURL: serverURL, session: session, transport: transport)
            .pair(code: code, platform: platform, deviceName: deviceName)
        api = DellaAPI(baseURL: serverURL, transport: transport, session: session)
        phase = .paired
        attachReminders()
        await refreshProfile()
        await reminders.start()
    }

    public func refreshProfile() async {
        guard let api else { return }
        do { me = try await api.me(); markOnline() } catch { report(error) }
    }

    /// Central error routing: offline and revocation change app-wide state.
    public func report(_ error: Error) {
        guard let e = error as? DellaError else { return }
        if e == .offline { isOffline = true }
        if e.requiresRepairing {
            try? store.clear()
            let cache = reminders.cache
            Task { await cache.clear() }  // cached data is erased when this device loses access
            WidgetBridge.clear()
            api = nil
            me = nil
            phase = .revoked
        }
    }

    /// Network recovery triggers a reminder sync (queued actions first, then the schedule).
    public func markOnline() {
        let wasOffline = isOffline
        isOffline = false
        if wasOffline, phase == .paired, !isDemo { Task { await reminders.sync(reason: "network_recovered") } }
    }

    /// Background app refresh (BGAppRefreshTask): flush queued actions and reconcile the schedule.
    public func backgroundRefresh() async {
        guard phase == .paired, !isDemo else { return }
        await reminders.sync(reason: "background_refresh")
    }

    /// Called when the app returns to the foreground.
    public func becameActive() async {
        guard phase == .paired else { return }
        await refreshProfile()
        if !isDemo {
            await reminders.refreshPermission()
            await reminders.sync(reason: "foreground")
            await thread.poll(self)
        }
    }

    public func signOut() async {
        if let api { try? await api.logout() }
        await reminders.cache.clear()
        thread.reset()
        WidgetBridge.clear()
        try? await session.signOutLocally()
        api = nil
        me = nil
        phase = .unpaired
    }

    public func startOver() { phase = .unpaired }
}
