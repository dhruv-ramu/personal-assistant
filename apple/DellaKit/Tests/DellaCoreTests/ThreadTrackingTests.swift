import Foundation
import Testing
@testable import DellaCore

/// The one continuous thread: history is never announced, each finished reply is announced once,
/// unread counts don't double-count repeated pages, and polling never skips a reply still writing.
struct ThreadTrackingTests {
    static func msg(_ seq: Int, _ role: String, _ body: String = "hi", status: String = "completed") -> MessageDTO {
        let json = """
        {"id":"m\(seq)","seq":\(seq),"role":"\(role)","body":"\(body)","is_mock":false,
         "created_at":"2026-12-22T10:00:00Z","status":"\(status)"}
        """
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return try! d.decode(MessageDTO.self, from: Data(json.utf8))
    }

    @Test func historyIsNotAnnounced() {
        var t = ThreadTracking()
        let fresh = t.ingest([Self.msg(1, "user"), Self.msg(2, "assistant")], viewing: false)
        #expect(fresh.isEmpty && t.unread == 0 && t.cursor == 2)
    }

    @Test func newReplyAnnouncedOnceAndCountedOnce() {
        var t = ThreadTracking()
        _ = t.ingest([Self.msg(1, "user"), Self.msg(2, "assistant")], viewing: false)
        let page = [Self.msg(3, "user"), Self.msg(4, "assistant", "Done!")]
        #expect(t.ingest(page, viewing: false).map(\.id) == ["m4"])
        #expect(t.ingest(page, viewing: false).isEmpty)  // same page again (poll + reload)
        #expect(t.unread == 1)
        t.markSeen()
        #expect(t.unread == 0)
    }

    @Test func viewingSuppressesBannersAndUnread() {
        var t = ThreadTracking()
        _ = t.ingest([Self.msg(1, "assistant")], viewing: false)
        #expect(t.ingest([Self.msg(2, "user"), Self.msg(3, "assistant")], viewing: true).isEmpty)
        #expect(t.unread == 0 && t.seenSeq == 3)
    }

    @Test func cursorWaitsForReplyStillWriting() {
        var t = ThreadTracking()
        _ = t.ingest([Self.msg(1, "assistant")], viewing: false)
        let writing = [Self.msg(2, "user"), Self.msg(3, "assistant", "", status: "pending")]
        #expect(t.ingest(writing, viewing: false).isEmpty)
        #expect(t.cursor == 2)  // next poll re-reads seq 3 until it finishes
        let done = t.ingest([Self.msg(3, "assistant", "Here you go")], viewing: false)
        #expect(done.map(\.id) == ["m3"] && t.cursor == 3 && t.unread == 1)
    }

    @Test func persistsAcrossLaunch() throws {
        var t = ThreadTracking()
        _ = t.ingest([Self.msg(1, "assistant")], viewing: false)
        _ = t.ingest([Self.msg(2, "assistant")], viewing: false)
        let restored = try JSONDecoder().decode(ThreadTracking.self, from: JSONEncoder().encode(t))
        #expect(restored == t && restored.unread == 1)
    }
}

struct TimeZoneReportTests {
    @Test func reportsOnlyWhenThisDevicesZoneChanges() {
        #expect(TimeZoneReport.shouldReport(current: "Asia/Kolkata", lastReported: nil))
        #expect(!TimeZoneReport.shouldReport(current: "Asia/Kolkata", lastReported: "Asia/Kolkata"))
        #expect(TimeZoneReport.shouldReport(current: "Europe/London", lastReported: "Asia/Kolkata"))
    }
}

struct SyncCursorRecoveryTests {
    final class FakeSync: SyncAPI, @unchecked Sendable {
        var calls: [String?] = []
        func syncChanges(after: String?) async throws -> SyncPageDTO {
            calls.append(after)
            if after == "stale" { throw DellaError.validation("Sync cursor belongs to another device.") }
            return SyncPageDTO(items: [], nextCursor: "fresh", hasMore: false)
        }
    }

    @Test func rejectedCursorStartsOverOnce() async throws {
        let store = SyncStore(directory: nil)
        await store.apply(SyncPageDTO(items: [], nextCursor: "stale", hasMore: false))
        let api = FakeSync()
        try await store.pull(api)
        #expect(api.calls == ["stale", nil])
        try await store.pull(api)
        #expect(api.calls.last == "fresh")
    }
}
