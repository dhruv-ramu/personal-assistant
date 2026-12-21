import Foundation

/// Offline outbox for chat messages (spec 8.1). Each entry keeps its client-generated UUID, which
/// the server uses as the idempotency key, so a retry after a lost response never duplicates.
public struct OutboxEntry: Codable, Sendable, Identifiable, Equatable {
    public enum State: String, Codable, Sendable { case pending, sending, failed }
    public let id: UUID            // client_message_id
    public let sequence: Int
    public let body: String
    public let domain: String
    public let createdLocallyAt: Date
    public var state: State
    public var attempts: Int
    public var lastError: String?
    // Gate B1: nil conversation = "start a new conversation"; attachments already uploaded.
    public var conversationId: String?
    public var attachmentIds: [String]?
}

public protocol MessageOutbox: Sendable {
    func enqueue(body: String, domain: String) async throws -> OutboxEntry
    func enqueue(body: String, domain: String, conversationId: String?, attachmentIds: [String]) async throws -> OutboxEntry
    func assignConversation(_ id: UUID, conversationId: String) async
    func pending() async -> [OutboxEntry]
    func markSending(_ id: UUID) async
    func markFailed(_ id: UUID, error: String) async
    func remove(_ id: UUID) async
}

/// JSON-file outbox in Application Support (file protection: complete until first unlock).
/// Gate C replaces this with the SQLite sync queue described in the spec; the protocol stays.
public actor FileMessageOutbox: MessageOutbox {
    public static let maxAttemptsBeforeFailed = 5
    private let url: URL
    private var entries: [OutboxEntry]
    private var nextSequence: Int

    public init(directory: URL) {
        url = directory.appendingPathComponent("outbox.json")
        let loaded = (try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode([OutboxEntry].self, from: $0) } ?? []
        // Anything left "sending" by a crash goes back to pending.
        entries = loaded.map { var e = $0; if e.state == .sending { e.state = .pending }; return e }
        nextSequence = (loaded.map(\.sequence).max() ?? 0) + 1
    }

    public static func defaultDirectory() throws -> URL {
        let dir = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
            .appendingPathComponent("Della", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    public func enqueue(body: String, domain: String) throws -> OutboxEntry {
        try enqueue(body: body, domain: domain, conversationId: nil, attachmentIds: [])
    }

    public func assignConversation(_ id: UUID, conversationId: String) {
        update(id) { $0.conversationId = conversationId }
    }

    public func enqueue(body: String, domain: String, conversationId: String?, attachmentIds: [String]) throws -> OutboxEntry {
        let e = OutboxEntry(id: UUID(), sequence: nextSequence, body: body, domain: domain,
                            createdLocallyAt: Date(), state: .pending, attempts: 0, lastError: nil,
                            conversationId: conversationId, attachmentIds: attachmentIds)
        nextSequence += 1
        entries.append(e)
        try persist()
        return e
    }

    public func pending() -> [OutboxEntry] { entries.sorted { $0.sequence < $1.sequence } }

    public func markSending(_ id: UUID) { update(id) { $0.state = .sending; $0.attempts += 1 } }

    public func markFailed(_ id: UUID, error: String) {
        update(id) { $0.state = $0.attempts >= Self.maxAttemptsBeforeFailed ? .failed : .pending; $0.lastError = error }
    }

    public func remove(_ id: UUID) {
        entries.removeAll { $0.id == id }
        try? persist()
    }

    private func update(_ id: UUID, _ change: (inout OutboxEntry) -> Void) {
        guard let i = entries.firstIndex(where: { $0.id == id }) else { return }
        change(&entries[i])
        try? persist()
    }

    private func persist() throws {
        let data = try JSONEncoder().encode(entries)
        #if os(iOS)
        try data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        #else
        try data.write(to: url, options: [.atomic])
        #endif
    }
}
