import Foundation

/// User-meaningful failure categories. Messages never include tokens or raw server bodies.
public enum DellaError: Error, Equatable, Sendable {
    case offline
    case invalidServerCertificate
    case notPaired
    case pairingFailed
    case pairingExpiredOrUsed
    case rateLimited(retryAfterSeconds: Int?)
    case deviceRevoked
    case sessionExpired
    case conflict(code: String)
    case notFound
    case validation(String)
    case server(code: String, traceId: String?)
    case decoding
    case providerNotConfigured(String)
    case transcriptionNotConfigured(String)
    case budgetExhausted(String)
    case busy(String)

    public var userMessage: String {
        switch self {
        case .offline: "You're offline. Changes stay on this device until Della is reachable."
        case .invalidServerCertificate: "The server's certificate couldn't be verified. Della did not connect."
        case .notPaired: "This device isn't paired yet."
        case .pairingFailed: "That code didn't work. Check it, or generate a new one on the server."
        case .pairingExpiredOrUsed: "That code has expired or was already used. Generate a new one."
        case .rateLimited(let s): "Too many attempts. Try again\(s.map { " in \($0 / 60 + 1) min" } ?? " later")."
        case .deviceRevoked: "This device was signed out from another device or the server. Pair again to continue."
        case .sessionExpired: "Your session expired. Pair this device again."
        case .conflict: "This item changed elsewhere. Reload to see the latest version."
        case .notFound: "That item no longer exists or isn't available on this device."
        case .validation(let m): m
        case .server(_, let trace): "Something went wrong on the server\(trace.map { " (trace \($0.prefix(8)))" } ?? "")."
        case .decoding: "Della received a response this app version doesn't understand."
        case .providerNotConfigured(let m), .transcriptionNotConfigured(let m), .budgetExhausted(let m), .busy(let m): m
        }
    }

    public var requiresRepairing: Bool {
        self == .deviceRevoked || self == .sessionExpired || self == .notPaired
    }
}
