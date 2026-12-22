import Foundation

public struct MemoryDTO: Decodable, Sendable, Identifiable, Equatable, Hashable {
    public struct Source: Decodable, Sendable, Equatable, Hashable {
        public let messageId: String?
        public let conversationId: String?
        public let artifactId: String?
    }
    public let id: String
    public let kind: String
    public let subject: String
    public let predicate: String
    public let object: String
    public let note: String?
    public let domain: String?
    public let confidence: String
    public let source: Source
    public let recordedAt: String?
    public let lastConfirmedAt: String?
    public let validTo: String?
    public let supersededBy: String?
    public let isCurrent: Bool

    /// "Passport — safe in the closet"
    public var headline: String { "\(subject) — \(object)" }

    public var confidenceLabel: String {
        switch confidence {
        case "user_confirmed": "Confirmed by you"
        case "source_extracted": "From a source"
        case "inferred": "Inferred (unconfirmed)"
        case "conflicted": "Conflicting information"
        case "outdated": "Outdated"
        default: confidence
        }
    }
}

public struct MemorySearchResultDTO: Decodable, Sendable, Identifiable, Equatable {
    public struct Document: Decodable, Sendable, Equatable {
        public let artifactId: String
        public let filename: String?
        public let page: Int?
        public let snippet: String
        public let domain: String?
        public let capturedAt: String?
    }
    public let type: String
    public let id: String
    public let score: Double
    public let matchedBy: [String]
    public let memory: MemoryDTO?
    public let document: Document?
}

public struct MemorySearchDTO: Decodable, Sendable, Equatable {
    public let query: String
    public let results: [MemorySearchResultDTO]
    public let note: String
}

public struct MemoryCreateRequest: Encodable, Sendable {
    public var kind: String
    public var subject: String
    public var predicate: String
    public var object: String
    public var note: String?
    public var securityDomain: String
    public init(kind: String, subject: String, predicate: String, object: String, note: String? = nil, securityDomain: String = "personal") {
        self.kind = kind; self.subject = subject; self.predicate = predicate; self.object = object
        self.note = note; self.securityDomain = securityDomain
    }
}

public struct MemoryCorrectRequest: Encodable, Sendable {
    public var subject: String?
    public var object: String?
    public var note: String?
    public init(subject: String? = nil, object: String? = nil, note: String? = nil) {
        self.subject = subject; self.object = object; self.note = note
    }
}

public struct SuggestionDTO: Decodable, Sendable, Identifiable, Equatable {
    public var id: String { key }
    public let key: String
    public let rule: String
    public let title: String
    public let body: String
    public let why: String
    public let actions: [String]
    public let task: TaskDTO?
    public let memoryId: String?
}

public struct SuggestionsDTO: Decodable, Sendable, Equatable {
    public let suggestions: [SuggestionDTO]
    public let total: Int
    public let note: String
}
