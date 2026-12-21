import Foundation

// Wire types mirror docs/api.md. Server JSON is snake_case; decoding converts automatically.

public struct Envelope<T: Decodable & Sendable>: Decodable, Sendable {
    public let data: T
    public let meta: Meta
}

public struct Meta: Decodable, Sendable {
    public let traceId: String?
    public let nextCursor: AnyCursor?
}

/// Task cursors are opaque strings; message cursors are integers.
public enum AnyCursor: Decodable, Sendable, Equatable {
    case string(String)
    case int(Int)

    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let i = try? c.decode(Int.self) { self = .int(i) } else { self = .string(try c.decode(String.self)) }
    }
}

public struct APIErrorBody: Decodable, Sendable {
    public struct Inner: Decodable, Sendable {
        public let code: String
        public let message: String
        public let retryable: Bool
    }
    public let error: Inner
    public let meta: Meta?
}

public struct TokensDTO: Decodable, Sendable {
    public let accessToken: String
    public let accessExpiresAt: String
    public let refreshToken: String
    public let refreshExpiresAt: String
    public let deviceId: String
}

public struct PairStartDTO: Decodable, Sendable {
    public let challengeId: String
    public let expiresAt: String
}

public struct DueDTO: Codable, Sendable, Equatable, Hashable {
    public enum Kind: String, Codable, Sendable { case none, date, datetime }
    public let kind: Kind
    public let at: String?
    public let on: String?
    public let timezone: String?
    public let floating: Bool?

    public init(kind: Kind, at: String? = nil, on: String? = nil, timezone: String? = nil, floating: Bool? = nil) {
        self.kind = kind; self.at = at; self.on = on; self.timezone = timezone; self.floating = floating
    }

    public static let none = DueDTO(kind: .none)
}

public struct SourceDTO: Codable, Sendable, Equatable, Hashable {
    public let kind: String
    public let ref: String?
}

public struct TaskDTO: Decodable, Sendable, Identifiable, Equatable, Hashable {
    public let id: String
    public let title: String
    public let detail: String?
    public let state: String
    public let priority: Int
    public let domain: String?
    public let due: DueDTO
    public let isOverdue: Bool
    public let version: Int
    public let source: SourceDTO
    public let completedAt: String?
    public let createdAt: String
    public let updatedAt: String
    public let history: [TaskEventDTO]?
    public let reminders: [ReminderDTO]?

    public var isOpen: Bool { state != "completed" && state != "cancelled" }
}

public struct TaskEventDTO: Decodable, Sendable, Equatable, Hashable {
    public let type: String
    public let previousState: String?
    public let newState: String?
    public let version: Int
    public let actor: String
    public let occurredAt: String
}

public struct ReminderDTO: Decodable, Sendable, Equatable, Hashable {
    public let id: String
    public let kind: String
    public let fireAt: String
    public let state: String
    public let taskVersion: Int
}

public struct ProposalDTO: Decodable, Sendable, Equatable, Hashable {
    public let type: String
    public let text: String
    public let title: String?
    public let due: DueDTO?
    public let priority: Int?
    public let kind: String?
    public let subject: String?
    public let object: String?
}

public struct MessageDTO: Decodable, Sendable, Identifiable, Equatable, Hashable {
    public let id: String
    public let seq: Int
    public let role: String
    public let body: String
    public let domain: String?
    public let clientMessageId: String?
    public let replyToId: String?
    public let isMock: Bool
    public let modelProvider: String?
    public let proposal: ProposalDTO?
    public let proposalState: String?
    public let createdAt: String
    // Gate B1 (optional so Gate A payloads still decode)
    public let conversationId: String?
    public let status: String?
    public let runId: String?
    public let sources: [SourceRefDTO]?
    public let attachments: [ArtifactDTO]?

    /// pending/processing replies are still being generated.
    public var isGenerating: Bool { status == "pending" || status == "processing" }
}

public struct ConfirmResultDTO: Decodable, Sendable {
    public let status: String
    public let tool: String
    public let sideEffectIds: [String]
    public let task: TaskDTO?
}

public struct IntegrationDTO: Decodable, Sendable, Identifiable, Equatable {
    public var id: String { provider }
    public let provider: String
    public let label: String
    public let status: String
    public let connected: Bool
    public let lastSuccessfulSyncAt: String?
    public let availableIn: String
}

public struct DeviceDTO: Decodable, Sendable, Identifiable, Equatable {
    public let id: String
    public let platform: String
    public let name: String
    public let createdAt: String
    public let lastSeenAt: String?
    public let revokedAt: String?
    public let isCurrent: Bool
}

public struct MeDTO: Decodable, Sendable, Equatable {
    public struct Domain: Decodable, Sendable, Equatable {
        public let slug: String
        public let label: String
        public init(slug: String, label: String) { self.slug = slug; self.label = label }
    }
    public let displayName: String
    public let homeTimezone: String
    public let currentTimezone: String
    public let deviceId: String
    public let domains: [Domain]
}

public struct NotificationStatusDTO: Decodable, Sendable, Equatable {
    public let serverPush: String
    public let deliverySink: String
    public let note: String
}

// MARK: requests

public struct TaskCreateRequest: Encodable, Sendable {
    public var title: String
    public var detail: String?
    public var priority: Int
    public var due: DueDTO
    public var securityDomain: String

    public init(title: String, detail: String? = nil, priority: Int = 2, due: DueDTO = .none, securityDomain: String = "personal") {
        self.title = title; self.detail = detail; self.priority = priority; self.due = due; self.securityDomain = securityDomain
    }
}

public struct TaskPatchRequest: Encodable, Sendable {
    public var title: String?
    public var priority: Int?
    public var due: DueDTO?
    public init(title: String? = nil, priority: Int? = nil, due: DueDTO? = nil) {
        self.title = title; self.priority = priority; self.due = due
    }
}
