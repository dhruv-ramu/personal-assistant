import Foundation

// Gate B1 wire types. See docs/chat_stream_protocol.md and docs/api.md.

public struct ConversationDTO: Decodable, Sendable, Identifiable, Equatable, Hashable {
    public let id: String
    public let title: String
    public let domain: String?
    public let lastMessagePreview: String?
    public let createdAt: String
    public let updatedAt: String
    public let archived: Bool
    public let version: Int
}

public struct SourceRefDTO: Codable, Sendable, Equatable, Hashable {
    public let artifactId: String?
    public let filename: String?
    public let kind: String?
    public let pages: [Int]?
    public let totalPages: Int?
    public let requiresOcr: Bool?
    public let transcribed: Bool?

    /// "report.pdf p. 1–3 of 12" — only pages actually provided to the model.
    public var label: String {
        let name = filename ?? "attachment"
        if requiresOcr == true { return "\(name) (no readable text)" }
        guard let pages, !pages.isEmpty else { return name }
        let range = pages.count == 1 ? "p. \(pages[0])" : "pp. \(pages.first!)–\(pages.last!)"
        if let total = totalPages, total > pages.count { return "\(name) \(range) of \(total)" }
        return "\(name) \(range)"
    }
}

public struct ArtifactDTO: Decodable, Sendable, Identifiable, Equatable, Hashable {
    public let id: String
    public let kind: String?
    public let mimeType: String
    public let filename: String?
    public let sizeBytes: Int
    public let sha256: String
    public let domain: String?
    public let processingState: String
    public let extractionError: String?
    public let width: Int?
    public let height: Int?
    public let durationMs: Int?
    public let pageCount: Int?
    public let deduplicated: Bool?
    public let transcription: TranscriptionDTO?
}

public struct TranscriptionDTO: Decodable, Sendable, Identifiable, Equatable, Hashable {
    public struct ErrorInfo: Decodable, Sendable, Equatable, Hashable { public let code: String?; public let message: String? }
    public let id: String
    public let artifactId: String
    public let state: String
    public let provider: String
    public let isMock: Bool
    public let text: String?
    public let error: ErrorInfo?
}

public struct TurnRequest: Encodable, Sendable {
    public var conversationId: String?
    public var clientEventId: String
    public var text: String
    public var attachmentIds: [String]
    public var requestedModelLane: String
    public var clientTimezone: String?
    public var securityDomain: String

    public init(conversationId: String?, clientEventId: UUID, text: String, attachmentIds: [String] = [],
                lane: String = "balanced", timezone: String? = TimeZone.current.identifier, domain: String = "personal") {
        self.conversationId = conversationId
        self.clientEventId = clientEventId.uuidString.lowercased()
        self.text = text
        self.attachmentIds = attachmentIds
        self.requestedModelLane = lane
        self.clientTimezone = timezone
        self.securityDomain = domain
    }
}

public struct TurnReceiptDTO: Decodable, Sendable, Equatable {
    public let conversationId: String
    public let userMessageId: String
    public let assistantMessageId: String
    public let runId: String
    public let runState: String
    public let model: String?
    public let provider: String?
}

public struct RunStatusDTO: Decodable, Sendable, Equatable {
    public struct Usage: Decodable, Sendable, Equatable {
        public let inputTokens: Int?
        public let outputTokens: Int?
        public let estimatedUsd: String?
        public let finalUsd: String?
        public let usageSource: String?
    }
    public struct ErrorInfo: Decodable, Sendable, Equatable { public let code: String?; public let message: String? }
    public let runId: String
    public let state: String
    public let model: String
    public let isMock: Bool
    public let conversationId: String
    public let assistantMessage: MessageDTO
    public let lastEventSeq: Int
    public let contextLimited: Bool
    public let usage: Usage
    public let error: ErrorInfo?

    public var isTerminal: Bool { ["completed", "failed", "interrupted", "cancelled", "budget_rejected"].contains(state) }
}

public struct AIStatusDTO: Decodable, Sendable, Equatable {
    public struct Lane: Decodable, Sendable, Equatable {
        public let ready: Bool
        public let model: String?
        public let vision: Bool?
        public let isMock: Bool?
        public let code: String?
        public let message: String?
    }
    public struct Feature: Decodable, Sendable, Equatable {
        public let ready: Bool
        public let provider: String?
        public let isMock: Bool?
        public let code: String?
        public let message: String?
    }
    public struct Features: Decodable, Sendable, Equatable { public let transcription: Feature }
    public struct Budget: Decodable, Sendable, Equatable { public let remainingTodayUsd: String; public let remainingMonthUsd: String }
    public let provider: String
    public let lanes: [String: Lane]
    public let features: Features
    public let budget: Budget
}

public struct AIUsageDTO: Decodable, Sendable, Equatable {
    public let period: String
    public let spentOrReservedMonthUsd: String
    public let monthlyCapUsd: String
    public let remainingMonthUsd: String
    public let note: String
}
