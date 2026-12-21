import Foundation
import Testing
@testable import DellaCore

/// Scripted transport: returns queued responses and records requests.
final class StubTransport: HTTPTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var responses: [(Int, String)]
    private(set) var requests: [URLRequest] = []
    var error: URLError?

    init(_ responses: [(Int, String)]) { self.responses = responses }

    func send(_ request: URLRequest) async throws -> HTTPResponse {
        try lock.withLock {
            requests.append(request)
            if let error { throw error }
            let (status, body) = responses.isEmpty ? (500, "{}") : responses.removeFirst()
            return HTTPResponse(status: status, headers: ["retry-after": "900"], body: Data(body.utf8))
        }
    }
}

func ok(_ json: String) -> (Int, String) { (200, #"{"data":\#(json),"meta":{"trace_id":"t","next_cursor":null}}"#) }
func err(_ status: Int, _ code: String) -> (Int, String) {
    (status, #"{"error":{"code":"\#(code)","message":"m","retryable":false,"details":{}},"meta":{"trace_id":"trace123456"}}"#)
}
let tokens = #"{"access_token":"dat_A","token_type":"Bearer","access_expires_at":"2099-01-01T00:00:00Z","refresh_token":"drt_NEW","refresh_expires_at":"2099-01-01T00:00:00Z","device_id":"d1"}"#
let server = URL(string: "http://localhost:8000")!

@Suite struct DTODecodingTests {
    @Test func decodesTaskWithDateOnlyDue() throws {
        let json = #"{"data":{"id":"t","title":"x","detail":null,"state":"planned","priority":2,"domain":"personal","due":{"kind":"date","at":null,"on":"2027-01-08","timezone":"America/Los_Angeles","floating":false},"is_overdue":false,"version":3,"source":{"kind":"direct_user","ref":null},"completed_at":null,"created_at":"2027-01-05T17:00:00.123456+00:00","updated_at":"2027-01-05T17:00:00+00:00"},"meta":{"trace_id":"x","next_cursor":null}}"#
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let t = try d.decode(Envelope<TaskDTO>.self, from: Data(json.utf8)).data
        #expect(t.due.kind == .date && t.due.on == "2027-01-08" && t.due.at == nil)
        #expect(t.version == 3 && t.isOpen)
        #expect(DellaDates.parseInstant(t.createdAt) != nil)
    }

    @Test func dateOnlyLabelNeverShowsATime() throws {
        let due = DueDTO(kind: .date, on: "2030-01-08", timezone: "America/Los_Angeles")
        let label = try #require(DellaDates.dueLabel(due, homeTimeZone: TimeZone(identifier: "America/Los_Angeles")!,
                                                     now: Date(timeIntervalSince1970: 0), locale: Locale(identifier: "en_US")))
        #expect(!label.contains(":"))
        #expect(label.contains("8"))
    }

    @Test func datetimeLabelUsesDeadlineZone() throws {
        let due = DueDTO(kind: .datetime, at: "2030-01-09T02:00:00Z", timezone: "America/Los_Angeles")
        let label = try #require(DellaDates.dueLabel(due, homeTimeZone: TimeZone(identifier: "America/Los_Angeles")!,
                                                     now: Date(timeIntervalSince1970: 0), locale: Locale(identifier: "en_US")))
        #expect(label.contains("6:00"))
    }
}

@Suite struct InstantLabelTests {
    @Test func reminderTimeUsesHomeZoneNotDeviceZone() {
        let la = TimeZone(identifier: "America/Los_Angeles")!
        let label = DellaDates.instantLabel("2026-12-23T02:00:00Z", in: la, locale: Locale(identifier: "en_US"))
        #expect(label.contains("Dec 22") && label.contains("6:00"))
    }
}

@Suite struct PairingTests {
    @Test func normalisesCodes() {
        #expect(PairingCode.normalize("abcd-efgh") == "ABCDEFGH")
        #expect(PairingCode.isWellFormed("ABCD-EFGH"))
        #expect(!PairingCode.isWellFormed("ABCD-EFG1"))  // '1' not in alphabet
    }

    @Test func rejectsCleartextRemoteServers() {
        #expect(throws: DellaError.self) { try PairingService.validate(serverURL: URL(string: "http://della.example.com")!) }
        #expect(throws: Never.self) { try PairingService.validate(serverURL: URL(string: "https://della.example.com")!) }
        #expect(throws: Never.self) { try PairingService.validate(serverURL: URL(string: "http://localhost:8000")!) }
    }

    @Test func pairStoresRefreshTokenOnly() async throws {
        let store = InMemoryCredentialStore()
        let transport = StubTransport([ok(#"{"challenge_id":"c1","expires_at":"2099-01-01T00:00:00Z"}"#), ok(tokens)])
        try await PairingService(serverURL: server, session: SessionManager(store: store), transport: transport)
            .pair(code: "ABCD-EFGH", platform: "ios", deviceName: "iPhone")
        let saved = try #require(try store.load())
        #expect(saved.refreshToken == "drt_NEW" && saved.deviceId == "d1")
        let body = try #require(transport.requests.last?.httpBody).map { Character(UnicodeScalar($0)) }
        #expect(String(body).contains("\"code\":\"ABCDEFGH\""))
    }

    @Test func wrongCodeMapsToPairingFailed() async {
        let transport = StubTransport([ok(#"{"challenge_id":"c1","expires_at":"x"}"#), err(401, "pairing_failed")])
        await #expect(throws: DellaError.pairingFailed) {
            try await PairingService(serverURL: server, session: SessionManager(store: InMemoryCredentialStore()), transport: transport)
                .pair(code: "ABCDEFGH", platform: "ios", deviceName: "x")
        }
    }

    @Test func rateLimitCarriesRetryAfter() async {
        let transport = StubTransport([err(429, "rate_limited")])
        await #expect(throws: DellaError.rateLimited(retryAfterSeconds: 900)) {
            try await PairingService(serverURL: server, session: SessionManager(store: InMemoryCredentialStore()), transport: transport)
                .pair(code: "ABCDEFGH", platform: "ios", deviceName: "x")
        }
    }
}

@Suite struct APIClientTests {
    func pairedAPI(_ responses: [(Int, String)]) -> (DellaAPI, StubTransport, InMemoryCredentialStore) {
        let store = InMemoryCredentialStore(StoredCredentials(refreshToken: "drt_OLD", deviceId: "d1", serverURL: server))
        let t = StubTransport(responses)
        return (DellaAPI(baseURL: server, transport: t, session: SessionManager(store: store)), t, store)
    }

    @Test func refreshesThenSendsBearerAndRotatesStoredToken() async throws {
        let (api, t, store) = pairedAPI([ok(tokens), ok("[]")])
        _ = try await api.tasks(view: "today")
        #expect(t.requests[0].url?.path == "/v1/auth/refresh")
        #expect(t.requests[1].value(forHTTPHeaderField: "Authorization") == "Bearer dat_A")
        #expect(try store.load()?.refreshToken == "drt_NEW")
    }

    @Test func revokedDeviceClearsCredentials() async throws {
        let (api, _, store) = pairedAPI([err(401, "device_revoked")])
        await #expect(throws: DellaError.deviceRevoked) { _ = try await api.tasks(view: "today") }
        #expect(try store.load() == nil)
    }

    @Test func offlineIsReported() async {
        let (api, t, _) = pairedAPI([])
        t.error = URLError(.notConnectedToInternet)
        await #expect(throws: DellaError.offline) { _ = try await api.tasks(view: "today") }
    }

    @Test func badCertificateIsDistinct() async {
        let (api, t, _) = pairedAPI([])
        t.error = URLError(.serverCertificateUntrusted)
        await #expect(throws: DellaError.invalidServerCertificate) { _ = try await api.tasks(view: "today") }
    }

    @Test func versionConflictMapsTo409() async {
        let (api, _, _) = pairedAPI([ok(tokens), err(409, "version_conflict")])
        await #expect(throws: DellaError.conflict(code: "version_conflict")) {
            _ = try await api.completeTask(id: "t", version: 1)
        }
    }

    @Test func mutationsSendIdempotencyAndIfMatch() async throws {
        let (api, t, _) = pairedAPI([ok(tokens), err(404, "not_found"), err(404, "not_found")])
        _ = try? await api.createTask(TaskCreateRequest(title: "x"), idempotencyKey: "k-1")
        _ = try? await api.completeTask(id: "t", version: 7)
        #expect(t.requests[1].value(forHTTPHeaderField: "Idempotency-Key") == "k-1")
        #expect(t.requests[2].value(forHTTPHeaderField: "If-Match") == "\"7\"")
    }

    @Test func errorMessagesNeverContainTokens() {
        let all: [DellaError] = [.offline, .invalidServerCertificate, .notPaired, .pairingFailed, .pairingExpiredOrUsed,
                                 .rateLimited(retryAfterSeconds: 60), .deviceRevoked, .sessionExpired,
                                 .conflict(code: "c"), .notFound, .server(code: "x", traceId: "abcdef123456"), .decoding]
        for e in all { #expect(!e.userMessage.contains("drt_") && !e.userMessage.contains("dat_")) }
    }
}

@Suite struct OutboxTests {
    func tempDir() throws -> URL {
        let d = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        return d
    }

    @Test func persistsInOrderAcrossRestart() async throws {
        let dir = try tempDir()
        let a = FileMessageOutbox(directory: dir)
        let first = try await a.enqueue(body: "one", domain: "personal")
        _ = try await a.enqueue(body: "two", domain: "personal")
        await a.markSending(first.id)  // simulate a crash mid-send
        let b = FileMessageOutbox(directory: dir)
        let pending = await b.pending()
        #expect(pending.map(\.body) == ["one", "two"])
        #expect(pending[0].state == .pending && pending[0].id == first.id)  // same idempotency key
    }

    @Test func failsAfterBoundedAttempts() async throws {
        let o = FileMessageOutbox(directory: try tempDir())
        let e = try await o.enqueue(body: "x", domain: "personal")
        for _ in 0..<FileMessageOutbox.maxAttemptsBeforeFailed {
            await o.markSending(e.id)
            await o.markFailed(e.id, error: "offline")
        }
        #expect(await o.pending().first?.state == .failed)
    }
}
