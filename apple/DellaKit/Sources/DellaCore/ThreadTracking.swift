import Foundation

/// Bookkeeping for the one continuous thread: which of Della's replies are new (to notify), which
/// are unread (badge), and where the next poll should start. Pure and deterministic so it can be
/// tested; ThreadStore persists the numbers.
public struct ThreadTracking: Codable, Equatable, Sendable {
    /// Highest seq of a finished reply that was already announced (or predates this device).
    public var notifiedSeq: Int
    /// Highest seq of a finished reply the owner has seen in the thread.
    public var seenSeq: Int
    /// Finished replies after `seenSeq` (ids, so repeated pages never double-count).
    public var unreadIds: Set<String>
    /// Poll from here: never past a reply that is still being written.
    public var cursor: Int
    public var started: Bool

    public init() { notifiedSeq = 0; seenSeq = 0; unreadIds = []; cursor = 0; started = false }

    public var unread: Int { unreadIds.count }

    static func isFinishedReply(_ m: MessageDTO) -> Bool {
        m.role == "assistant" && !m.isGenerating && !["queued", "running", "cancel_requested"].contains(m.status ?? "")
            && !(m.body.isEmpty && m.proposal == nil)
    }

    /// Apply a page of messages. Returns the replies to announce (oldest first).
    /// The first page a device ever sees is history: nothing is announced or counted unread.
    public mutating func ingest(_ messages: [MessageDTO], viewing: Bool) -> [MessageDTO] {
        guard let maxSeq = messages.map(\.seq).max() else { return [] }
        let finished = messages.filter(Self.isFinishedReply).sorted { $0.seq < $1.seq }
        let writing = messages.filter { $0.role == "assistant" && !Self.isFinishedReply($0) && $0.isGenerating }
        if let lowest = writing.map(\.seq).min() {
            cursor = max(cursor, lowest - 1)
        } else {
            cursor = max(cursor, maxSeq)
        }
        let lastFinished = finished.last?.seq ?? 0
        if !started {
            started = true
            notifiedSeq = max(notifiedSeq, lastFinished)
            seenSeq = max(seenSeq, lastFinished)
            return []
        }
        let fresh = finished.filter { $0.seq > notifiedSeq }
        notifiedSeq = max(notifiedSeq, lastFinished)
        if viewing {
            markSeen()
            seenSeq = max(seenSeq, lastFinished)
            return []
        }
        for m in finished where m.seq > seenSeq { unreadIds.insert(m.id) }
        return fresh
    }

    public mutating func markSeen() {
        seenSeq = max(seenSeq, notifiedSeq)
        unreadIds.removeAll()
    }
}
