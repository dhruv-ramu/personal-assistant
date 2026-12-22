import Foundation
import Testing
@testable import DellaCore

func sse(_ events: [(Int, String, String)]) -> String {
    events.map { "id: \($0.0)\nevent: \($0.1)\ndata: \($0.2)\n\n" }.joined()
}

@Suite struct SSEParsingTests {
    @Test func parsesEventsAndIgnoresHeartbeats() {
        var p = SSEParser()
        var out: [RunEvent] = []
        for line in ": connected\n\nid: 1\nevent: run_queued\ndata: {\"seq\":1}\n\n: heartbeat\n\nid: 2\nevent: text_delta\ndata: {\"text\":\"Hi\"}\n\n"
            .components(separatedBy: "\n") {
            if let e = p.feed(line) { out.append(e) }
        }
        #expect(out.map(\.seq) == [1, 2])
        #expect(out[1].text == "Hi")
    }

    @Test func transcriptDeduplicatesOverlappingReplays() {
        var t = RunTranscript()
        let a = RunEvent(seq: 1, type: "text_delta", data: ["text": .string("Hel")])
        let b = RunEvent(seq: 2, type: "text_delta", data: ["text": .string("lo")])
        #expect(t.apply(a) && t.apply(b))
        #expect(!t.apply(a) && !t.apply(b))  // reconnect replays 1-2
        #expect(t.text == "Hello" && t.lastSeq == 2)
    }

    @Test func failureAfterPartialTextIsInterruptedNotCompleted() {
        var t = RunTranscript()
        t.apply(RunEvent(seq: 1, type: "text_delta", data: ["text": .string("part")]))
        t.apply(RunEvent(seq: 2, type: "run_failed", data: ["message": .string("down"), "retryable": .bool(true)]))
        #expect(t.state == "interrupted" && t.errorRetryable && t.text == "part")
    }

    @Test func cancelledIsNeverCompleted() {
        var t = RunTranscript()
        t.apply(RunEvent(seq: 1, type: "text_delta", data: ["text": .string("x")]))
        t.apply(RunEvent(seq: 2, type: "run_cancelled", data: [:]))
        #expect(t.state == "cancelled" && t.isTerminal)
    }
}

/// Serves a scripted sequence of SSE bodies (one per connection) plus status responses.
final class ScriptedSSETransport: HTTPTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var bodies: [String]
    private(set) var afterValues: [String] = []
    let status: String

    init(bodies: [String], status: String) { self.bodies = bodies; self.status = status }

    func send(_ request: URLRequest) async throws -> HTTPResponse {
        let path = request.url?.path ?? ""
        if path == "/v1/auth/refresh" { return HTTPResponse(status: 200, headers: [:], body: Data(ok(tokens).1.utf8)) }
        if path.hasSuffix("/events") {
            return try lock.withLock {
                afterValues.append(URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?
                    .queryItems?.first { $0.name == "after" }?.value ?? "")
                guard !bodies.isEmpty else { throw URLError(.networkConnectionLost) }
                return HTTPResponse(status: 200, headers: [:], body: Data(bodies.removeFirst().utf8))
            }
        }
        return HTTPResponse(status: 200, headers: [:], body: Data(ok(status).1.utf8))
    }
}

@Suite struct RunFollowerTests {
    func api(_ t: HTTPTransport) -> DellaAPI {
        let store = InMemoryCredentialStore(StoredCredentials(refreshToken: "drt_OLD", deviceId: "d1", serverURL: server))
        return DellaAPI(baseURL: server, transport: t, session: SessionManager(store: store))
    }

    @Test func reconnectsFromLastSeqAndDeduplicates() async throws {
        let first = sse([(1, "run_queued", "{}"), (2, "run_started", "{}"), (3, "text_delta", #"{"text":"Hel"}"#)])
        // Second connection overlaps (replays 3) before continuing.
        let second = sse([(3, "text_delta", #"{"text":"Hel"}"#), (4, "text_delta", #"{"text":"lo"}"#),
                          (5, "run_completed", #"{"final_text":"Hello"}"#)])
        let t = ScriptedSSETransport(bodies: [first, second], status: "{}")
        var last = RunTranscript()
        for await update in RunFollower(api: api(t), sleep: { _ in }).follow(runId: "r1") { last = update }
        #expect(last.text == "Hello" && last.state == "completed" && last.lastSeq == 5)
        #expect(t.afterValues == ["0", "3"])
    }

    @Test func fallsBackToAuthoritativeStatusWhenStreamUnavailable() async throws {
        let status = #"{"run_id":"r1","state":"completed","model":"della-mock-1","is_mock":true,"conversation_id":"c1","assistant_message":{"id":"m2","seq":2,"role":"assistant","body":"Final answer","domain":"personal","client_message_id":null,"reply_to_id":"m1","is_mock":true,"model_provider":"mock","proposal":null,"proposal_state":null,"created_at":"2027-01-05T17:00:00Z","status":"completed"},"last_event_seq":9,"context_limited":false,"usage":{"input_tokens":1,"output_tokens":1,"estimated_usd":"0","final_usd":"0","usage_source":"mock"},"error":null}"#
        let t = ScriptedSSETransport(bodies: [], status: status)
        var last = RunTranscript()
        for await update in RunFollower(api: api(t), maxReconnects: 1, sleep: { _ in }).follow(runId: "r1") { last = update }
        #expect(last.state == "completed" && last.text == "Final answer" && last.lastSeq == 9)
    }
}

@Suite struct SourceLabelTests {
    @Test func labelsOnlyPagesActuallyRead() {
        let s = SourceRefDTO(artifactId: "a", filename: "report.pdf", kind: "pdf", pages: [1, 2, 3], totalPages: 12,
                             requiresOcr: nil, transcribed: nil)
        #expect(s.label == "report.pdf pp. 1–3 of 12")
        let scan = SourceRefDTO(artifactId: "a", filename: "scan.pdf", kind: "pdf", pages: [], totalPages: nil,
                                requiresOcr: true, transcribed: nil)
        #expect(scan.label == "scan.pdf (no readable text)")
    }
}
