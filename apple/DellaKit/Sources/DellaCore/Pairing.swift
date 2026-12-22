import Foundation

/// Normalises a human-typed pairing code the same way the server does.
public enum PairingCode {
    public static let length = 8
    public static let alphabet = Set("23456789ABCDEFGHJKMNPQRSTVWXYZ")

    public static func normalize(_ raw: String) -> String {
        String(raw.uppercased().filter { $0.isLetter || $0.isNumber })
    }

    public static func isWellFormed(_ raw: String) -> Bool {
        let n = normalize(raw)
        return n.count == length && n.allSatisfy { alphabet.contains($0) }
    }
}

public struct PairingService: Sendable {
    public let serverURL: URL
    public let session: SessionManager
    public let transport: HTTPTransport

    public init(serverURL: URL, session: SessionManager, transport: HTTPTransport = URLSessionTransport()) {
        self.serverURL = serverURL; self.session = session; self.transport = transport
    }

    /// Production servers must use HTTPS; plain HTTP is accepted only for loopback development.
    public static func validate(serverURL: URL) throws {
        guard let scheme = serverURL.scheme?.lowercased(), let host = serverURL.host?.lowercased() else {
            throw DellaError.validation("Enter a full server URL, e.g. https://della.example.com")
        }
        let loopback = host == "localhost" || host == "127.0.0.1" || host == "::1"
        guard scheme == "https" || (scheme == "http" && loopback) else {
            throw DellaError.validation("Della requires HTTPS except for a server on this Mac (localhost).")
        }
    }

    public func pair(code: String, platform: String, deviceName: String) async throws {
        try Self.validate(serverURL: serverURL)
        guard PairingCode.isWellFormed(code) else { throw DellaError.validation("Pairing codes are 8 characters.") }
        let api = DellaAPI(baseURL: serverURL, transport: transport, session: nil)
        let challenge = try await api.pairStart(platform: platform, deviceName: deviceName)
        // A fresh device key per pairing; the server only ever sees the public half.
        let publicKey = try? session.deviceKey?.rotate()
        let tokens = try await api.pairComplete(challengeId: challenge.challengeId, code: PairingCode.normalize(code),
                                                publicKey: publicKey?.base64EncodedString())
        try await session.adopt(tokens, serverURL: serverURL)
    }
}
