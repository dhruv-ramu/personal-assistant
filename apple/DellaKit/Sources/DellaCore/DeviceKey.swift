import CryptoKit
import Foundation
import Security

/// Device-bound refresh key (threat model B11). On an iPhone the private key lives in the Secure
/// Enclave and cannot be exported; only an opaque handle is kept in the Keychain
/// (this device only, available after first unlock so background refresh still works).
/// Without a Secure Enclave (simulator, some Macs) a software P-256 key is kept in the Keychain.
public protocol DeviceKeyStore: Sendable {
    /// Creates a fresh key, replacing any previous one; returns the X9.63 public key.
    func rotate() throws -> Data
    /// Signs with the current key (DER ECDSA-SHA256). nil when no key exists yet.
    func sign(_ data: Data) throws -> Data?
    func clear()
}

public enum RefreshProof {
    public static func message(refreshToken: String, ts: Int) -> Data {
        let digest = SHA256.hash(data: Data(refreshToken.utf8)).map { String(format: "%02x", $0) }.joined()
        return Data("della-refresh:\(digest):\(ts)".utf8)
    }
}

public final class KeychainDeviceKey: DeviceKeyStore, @unchecked Sendable {
    private let service: String
    private let lock = NSLock()
    public init(service: String = "app.della.devicekey") { self.service = service }

    private var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
         kSecAttrAccount as String: "device-key"]
    }

    public func rotate() throws -> Data {
        try lock.withLock {
            SecItemDelete(query as CFDictionary)
            let blob: Data
            let pub: Data
            if SecureEnclave.isAvailable {
                let k = try SecureEnclave.P256.Signing.PrivateKey()
                blob = Data([1]) + k.dataRepresentation
                pub = k.publicKey.x963Representation
            } else {
                let k = P256.Signing.PrivateKey()
                blob = Data([0]) + k.rawRepresentation
                pub = k.publicKey.x963Representation
            }
            var add = query
            add[kSecValueData as String] = blob
            add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            let status = SecItemAdd(add as CFDictionary, nil)
            guard status == errSecSuccess else { throw DellaError.validation("Couldn't store the device key (\(status)).") }
            return pub
        }
    }

    public func sign(_ data: Data) throws -> Data? {
        try lock.withLock {
            var q = query
            q[kSecReturnData as String] = true
            q[kSecMatchLimit as String] = kSecMatchLimitOne
            var out: CFTypeRef?
            guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let blob = out as? Data, !blob.isEmpty else { return nil }
            let body = blob.dropFirst()
            if blob.first == 1 {
                return try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: body).signature(for: data).derRepresentation
            }
            return try P256.Signing.PrivateKey(rawRepresentation: body).signature(for: data).derRepresentation
        }
    }

    public func clear() { lock.withLock { _ = SecItemDelete(query as CFDictionary) } }
}

/// Software key for tests and previews.
public final class InMemoryDeviceKey: DeviceKeyStore, @unchecked Sendable {
    private let lock = NSLock()
    private var key: P256.Signing.PrivateKey?
    public init() {}
    public func rotate() throws -> Data { lock.withLock { let k = P256.Signing.PrivateKey(); key = k; return k.publicKey.x963Representation } }
    public func sign(_ data: Data) throws -> Data? { try lock.withLock { try key?.signature(for: data).derRepresentation } }
    public func clear() { lock.withLock { key = nil } }
    public var publicKey: P256.Signing.PublicKey? { lock.withLock { key?.publicKey } }
}
