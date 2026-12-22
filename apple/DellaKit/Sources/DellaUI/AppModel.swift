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
        // Travelling: the OS switches zones (from location) while Della is running.
        if tzObserver == nil {
            tzObserver = NotificationCenter.default.addObserver(
                forName: .NSSystemTimeZoneDidChange, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in
                    NSTimeZone.resetSystemTimeZone()
                    await self?.reportTimeZoneIfChanged()
                }
            }
        }
    }

    @ObservationIgnored private var tzObserver: NSObjectProtocol?
    @ObservationIgnored private var bootstrapTask: Task<Void, Never>?

    public var homeTimeZone: TimeZone {
        me.flatMap { TimeZone(identifier: $0.homeTimezone) } ?? .current
    }

    /// Runs once per launch, in its own unstructured task: callers often start it from a transient
    /// "Starting…" view whose `.task` is cancelled the moment the phase flips to `.paired`, which
    /// used to cancel the profile request (and the first reminder sync) mid-flight on the Mac.
    public func bootstrap() async {
        if let running = bootstrapTask { await running.value; return }
        let task = Task { await self.runBootstrap() }
        bootstrapTask = task
        await task.value
    }

    /// Debug UI tests (`-uitest-reset`): start unpaired even if a credential reappears between the
    /// reset and startup (e.g. a late write from the previous test's process).
    public var forceUnpairedLaunch = false

    private func runBootstrap() async {
        if forceUnpairedLaunch {
            try? store.clear()
            phase = .unpaired
            return
        }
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
        // A new pairing is a new device to the server: the old offline cache (and its cursor) is
        // not ours anymore.
        await reminders.cache.clear()
        phase = .paired
        attachReminders()
        await refreshProfile()
        await reminders.start()
    }

    public func refreshProfile() async {
        guard let api else { return }
        do { me = try await api.me(); markOnline() } catch { report(error); return }
        await reportTimeZoneIfChanged()
    }

    private static let tzKey = "della.tz.reported"

    /// iOS/macOS set the device zone from the owner's location; tell the server when it changes.
    public func reportTimeZoneIfChanged(force: Bool = false) async {
        guard let api, !isDemo else { return }
        let tz = TimeZone.current.identifier
        let last = UserDefaults.standard.string(forKey: Self.tzKey)
        guard force || TimeZoneReport.shouldReport(current: tz, lastReported: last) else { return }
        do {
            _ = try await api.setTimezone(TimezoneRequest(timezone: tz))
            UserDefaults.standard.set(tz, forKey: Self.tzKey)
            me = try? await api.me()
            await reminders.sync(reason: "timezone_changed")
        } catch { report(error) }
    }

    /// Send text into the one thread (Services menu, Siri, share sheets).
    public func sendToThread(_ text: String) async {
        await thread.conversation.sendText(text, self)
    }

    /// Settings toggle: follow this device's zone, or keep the current home zone.
    public func setFollowsDevice(_ on: Bool) async {
        guard let api else { return }
        do {
            _ = try await api.setTimezone(TimezoneRequest(timezone: TimeZone.current.identifier, followDevice: on))
            UserDefaults.standard.set(TimeZone.current.identifier, forKey: Self.tzKey)
            me = try? await api.me()
            await reminders.sync(reason: "timezone_changed")
        } catch { report(error) }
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
