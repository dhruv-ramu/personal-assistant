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
    public let notifications: NotificationClient

    public init(store: CredentialStore, transport: HTTPTransport = URLSessionTransport(),
                defaultServerURL: URL, outbox: MessageOutbox?, notifications: NotificationClient = SystemNotificationClient(),
                isDemo: Bool = false) {
        self.store = store
        self.transport = transport
        self.serverURL = defaultServerURL
        self.outbox = outbox
        self.notifications = notifications
        self.isDemo = isDemo
        self.session = SessionManager(store: store)
    }

    public var homeTimeZone: TimeZone {
        me.flatMap { TimeZone(identifier: $0.homeTimezone) } ?? .current
    }

    public func bootstrap() async {
        guard let creds = try? store.load() else { phase = .unpaired; return }
        serverURL = creds.serverURL
        api = DellaAPI(baseURL: creds.serverURL, transport: transport, session: session)
        phase = .paired
        await refreshProfile()
    }

    public func pair(code: String, deviceName: String, platform: String) async throws {
        try await PairingService(serverURL: serverURL, session: session, transport: transport)
            .pair(code: code, platform: platform, deviceName: deviceName)
        api = DellaAPI(baseURL: serverURL, transport: transport, session: session)
        phase = .paired
        await refreshProfile()
    }

    public func refreshProfile() async {
        guard let api else { return }
        do { me = try await api.me(); isOffline = false } catch { report(error) }
    }

    /// Central error routing: offline and revocation change app-wide state.
    public func report(_ error: Error) {
        guard let e = error as? DellaError else { return }
        if e == .offline { isOffline = true }
        if e.requiresRepairing {
            try? store.clear()
            api = nil
            me = nil
            phase = .revoked
        }
    }

    public func markOnline() { isOffline = false }

    public func signOut() async {
        if let api { try? await api.logout() }
        try? await session.signOutLocally()
        api = nil
        me = nil
        phase = .unpaired
    }

    public func startOver() { phase = .unpaired }
}
