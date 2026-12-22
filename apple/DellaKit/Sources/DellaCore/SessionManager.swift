import Foundation

/// Owns the in-memory access token and performs single-flight refresh-token rotation.
/// The rotated refresh token is written to the credential store *before* it is used again.
public actor SessionManager {
    private let store: CredentialStore
    private let clock: @Sendable () -> Date
    private var accessToken: String?
    private var accessExpiresAt: Date?
    private var refreshTask: Task<String, Error>?
    public let deviceKey: DeviceKeyStore?

    public init(store: CredentialStore, deviceKey: DeviceKeyStore? = nil, clock: @escaping @Sendable () -> Date = { Date() }) {
        self.store = store
        self.deviceKey = deviceKey
        self.clock = clock
    }

    public func adopt(_ tokens: TokensDTO, serverURL: URL) throws {
        try store.save(StoredCredentials(refreshToken: tokens.refreshToken, deviceId: tokens.deviceId, serverURL: serverURL))
        accessToken = tokens.accessToken
        accessExpiresAt = DellaDates.parseInstant(tokens.accessExpiresAt)
    }

    public func invalidateAccessToken() { accessToken = nil; accessExpiresAt = nil }

    public func signOutLocally() throws {
        invalidateAccessToken()
        deviceKey?.clear()
        try store.clear()
    }

    public func isPaired() -> Bool { (try? store.load()) != nil }

    func accessToken(api: DellaAPI) async throws -> String {
        if let token = accessToken, let exp = accessExpiresAt, exp.timeIntervalSince(clock()) > 30 { return token }
        if let running = refreshTask { return try await running.value }
        let task = Task<String, Error> { try await self.performRefresh(api: api) }
        refreshTask = task
        defer { refreshTask = nil }
        return try await task.value
    }

    private func performRefresh(api: DellaAPI) async throws -> String {
        guard let creds = try store.load() else { throw DellaError.notPaired }
        do {
            var proof: (ts: Int, sig: String)?
            let ts = Int(clock().timeIntervalSince1970)
            if let sig = try? deviceKey?.sign(RefreshProof.message(refreshToken: creds.refreshToken, ts: ts)) {
                proof = (ts, sig.base64EncodedString())
            }
            let tokens = try await api.refresh(refreshToken: creds.refreshToken, proof: proof)
            try adopt(tokens, serverURL: creds.serverURL)
            return tokens.accessToken
        } catch let e as DellaError where e == .deviceRevoked || e == .sessionExpired {
            try? signOutLocally()
            throw e
        }
    }
}
