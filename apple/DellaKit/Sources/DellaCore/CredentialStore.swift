import Foundation
import Security

/// Long-lived device credentials. The refresh token lives only in the Keychain;
/// the short-lived access token is kept in memory by `SessionManager`.
public struct StoredCredentials: Codable, Sendable, Equatable {
    public var refreshToken: String
    public var deviceId: String
    public var serverURL: URL
    public init(refreshToken: String, deviceId: String, serverURL: URL) {
        self.refreshToken = refreshToken; self.deviceId = deviceId; self.serverURL = serverURL
    }
}

public protocol CredentialStore: Sendable {
    func load() throws -> StoredCredentials?
    func save(_ credentials: StoredCredentials) throws
    func clear() throws
}

public struct KeychainError: Error, Equatable { public let status: OSStatus }

public struct KeychainCredentialStore: CredentialStore {
    private let service: String
    private let account = "device-session"

    public init(service: String = "app.della.credentials") { self.service = service }

    private var baseQuery: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account]
    }

    public func load() throws -> StoredCredentials? {
        var query = baseQuery
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &out)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = out as? Data else { throw KeychainError(status: status) }
        return try JSONDecoder().decode(StoredCredentials.self, from: data)
    }

    public func save(_ credentials: StoredCredentials) throws {
        let data = try JSONEncoder().encode(credentials)
        let attrs: [String: Any] = [
            kSecValueData as String: data,
            // Never synced to iCloud Keychain or restored to another device.
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        let status = SecItemUpdate(baseQuery as CFDictionary, attrs as CFDictionary)
        if status == errSecItemNotFound {
            var add = baseQuery
            add.merge(attrs) { $1 }
            let addStatus = SecItemAdd(add as CFDictionary, nil)
            guard addStatus == errSecSuccess else { throw KeychainError(status: addStatus) }
        } else if status != errSecSuccess {
            throw KeychainError(status: status)
        }
    }

    public func clear() throws {
        let status = SecItemDelete(baseQuery as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw KeychainError(status: status) }
    }
}

/// For previews and tests only.
public final class InMemoryCredentialStore: CredentialStore, @unchecked Sendable {
    private let lock = NSLock()
    private var value: StoredCredentials?
    public init(_ initial: StoredCredentials? = nil) { value = initial }
    public func load() throws -> StoredCredentials? { lock.withLock { value } }
    public func save(_ credentials: StoredCredentials) throws { lock.withLock { value = credentials } }
    public func clear() throws { lock.withLock { value = nil } }
}
