import Foundation

/// Cached objects are stored verbatim as `JSONValue` (RunEvents.swift) and decoded into DTOs on read.
extension JSONValue: Encodable {
    public func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .object(let o): try c.encode(o)
        case .array(let a): try c.encode(a)
        case .string(let s): try c.encode(s)
        case .number(let n):
            if n == n.rounded(), abs(n) < 1e15 { try c.encode(Int(n)) } else { try c.encode(n) }
        case .bool(let b): try c.encode(b)
        case .null: try c.encodeNil()
        }
    }
}

public struct SyncItemDTO: Decodable, Sendable, Equatable {
    public let type: String
    public let id: String
    public let seq: Int
    public let deleted: Bool
    public let object: JSONValue?
}

public struct SyncPageDTO: Decodable, Sendable, Equatable {
    public let items: [SyncItemDTO]
    public let nextCursor: String
    public let hasMore: Bool
}

public protocol SyncAPI: Sendable {
    func syncChanges(after: String?) async throws -> SyncPageDTO
}

/// Offline read cache (ADR-0006): the latest server state of tasks, memories and plans, kept as
/// a JSON snapshot in Application Support (file protection on iOS). Fed only by the server's change
/// feed; tombstones remove entries, including ones this device may no longer see. The server stays
/// authoritative; this is what the app shows, clearly labelled, when the server can't be reached.
public actor SyncStore {
    struct Snapshot: Codable {
        var cursor: String?
        var lastSync: Date?
        var entities: [String: [String: JSONValue]] = [:]  // type -> id -> object
    }

    private let url: URL?
    private var snap: Snapshot
    private let decoder: JSONDecoder

    public init(directory: URL?) {
        url = directory?.appendingPathComponent("sync-cache.json")
        snap = url.flatMap { try? Data(contentsOf: $0) }.flatMap { try? JSONDecoder().decode(Snapshot.self, from: $0) } ?? Snapshot()
        decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
    }

    public var lastSync: Date? { snap.lastSync }

    /// Pull every page after the stored cursor. Returns the number of changes applied.
    @discardableResult
    public func pull(_ api: SyncAPI, now: Date = Date()) async throws -> Int {
        do {
            return try await pullPages(api, now: now)
        } catch DellaError.validation where snap.cursor != nil {
            // The server rejected our cursor (e.g. it belongs to this Mac's previous pairing).
            // Cursors are opaque: start over from a full snapshot instead of failing forever.
            snap = Snapshot()
            return try await pullPages(api, now: now)
        }
    }

    private func pullPages(_ api: SyncAPI, now: Date) async throws -> Int {
        var applied = 0
        for _ in 0..<50 {  // bounded: at most 50 pages per pull
            let page = try await api.syncChanges(after: snap.cursor)
            apply(page)
            applied += page.items.count
            if !page.hasMore { break }
        }
        snap.lastSync = now
        persist()
        return applied
    }

    public func apply(_ page: SyncPageDTO) {
        for item in page.items {
            if item.deleted || item.object == nil {
                snap.entities[item.type]?[item.id] = nil
            } else if let obj = item.object {
                snap.entities[item.type, default: [:]][item.id] = obj
            }
        }
        snap.cursor = page.nextCursor
    }

    public func tasks() -> [TaskDTO] { decodeAll("task") }
    public func memories() -> [MemoryDTO] { decodeAll("memory") }
    public func count(_ type: String) -> Int { snap.entities[type]?.count ?? 0 }

    public func clear() {
        snap = Snapshot()
        if let url { try? FileManager.default.removeItem(at: url) }
    }

    private func decodeAll<T: Decodable>(_ type: String) -> [T] {
        (snap.entities[type] ?? [:]).values.compactMap { v in
            guard let data = try? JSONEncoder().encode(v) else { return nil }
            return try? decoder.decode(T.self, from: data)
        }
    }

    private func persist() {
        guard let url, let data = try? JSONEncoder().encode(snap) else { return }
        #if os(iOS)
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        #else
        try? data.write(to: url, options: [.atomic])
        #endif
    }
}
