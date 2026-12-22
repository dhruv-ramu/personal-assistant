import Foundation

/// Typed client for the Della /v1 API. Bearer auth, refresh-once-on-401, and error mapping
/// are centralised here; views and view models never see tokens.
public actor DellaAPI {
    public let baseURL: URL
    private let transport: HTTPTransport
    private let session: SessionManager?
    private let decoder: JSONDecoder
    private let encoder: JSONEncoder

    public init(baseURL: URL, transport: HTTPTransport = URLSessionTransport(), session: SessionManager?) {
        self.baseURL = baseURL
        self.transport = transport
        self.session = session
        decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
    }

    // MARK: pairing (unauthenticated)

    public func pairStart(platform: String, deviceName: String) async throws -> PairStartDTO {
        try await call("POST", "/v1/auth/pair/start", body: ["platform": platform, "device_name": deviceName], auth: false)
    }

    struct PairCompleteBody: Encodable { let challengeId: String; let code: String; let publicKey: String? }
    struct ProofBody: Encodable { let ts: Int; let sig: String }
    struct RefreshBody: Encodable { let refreshToken: String; let proof: ProofBody? }

    public func pairComplete(challengeId: String, code: String, publicKey: String? = nil) async throws -> TokensDTO {
        try await call("POST", "/v1/auth/pair/complete", body: PairCompleteBody(challengeId: challengeId, code: code, publicKey: publicKey), auth: false)
    }

    public func refresh(refreshToken: String, proof: (ts: Int, sig: String)? = nil) async throws -> TokensDTO {
        try await call("POST", "/v1/auth/refresh",
                       body: RefreshBody(refreshToken: refreshToken, proof: proof.map { ProofBody(ts: $0.ts, sig: $0.sig) }), auth: false)
    }

    // MARK: owner data

    public func me() async throws -> MeDTO { try await call("GET", "/v1/me") }

    /// Report this device's zone; with "follow device" on, the home zone follows it.
    public func setTimezone(_ req: TimezoneRequest) async throws -> TimezoneResultDTO {
        try await call("PATCH", "/v1/me/timezone", body: req,
                       headers: ["Idempotency-Key": "tz:\(req.timezone):\(req.followDevice.map(String.init) ?? "-"):\(UUID().uuidString)"])
    }

    public func tasks(view: String) async throws -> [TaskDTO] {
        try await call("GET", "/v1/tasks", query: [URLQueryItem(name: "view", value: view), URLQueryItem(name: "limit", value: "200")])
    }

    public func task(id: String) async throws -> TaskDTO { try await call("GET", "/v1/tasks/\(id)") }

    public func createTask(_ req: TaskCreateRequest, idempotencyKey: String) async throws -> TaskDTO {
        try await call("POST", "/v1/tasks", body: req, headers: ["Idempotency-Key": idempotencyKey])
    }

    public func updateTask(id: String, version: Int, _ req: TaskPatchRequest) async throws -> TaskDTO {
        try await call("PATCH", "/v1/tasks/\(id)", body: req, headers: ["If-Match": "\"\(version)\""])
    }

    public func completeTask(id: String, version: Int) async throws -> TaskDTO {
        try await call("POST", "/v1/tasks/\(id)/complete", body: [String: String](), headers: ["If-Match": "\"\(version)\""])
    }

    public func reopenTask(id: String, version: Int, reason: String) async throws -> TaskDTO {
        try await call("POST", "/v1/tasks/\(id)/reopen", body: ["reason": reason], headers: ["If-Match": "\"\(version)\""])
    }

    public func messages(afterSeq: Int? = nil) async throws -> [MessageDTO] {
        var q = [URLQueryItem(name: "limit", value: "200")]
        if let afterSeq { q.append(URLQueryItem(name: "after_seq", value: String(afterSeq))) }
        return try await call("GET", "/v1/chat/messages", query: q)
    }

    public func sendMessage(clientMessageId: UUID, body: String, domain: String = "personal") async throws -> MessageDTO {
        try await call("POST", "/v1/chat/messages",
                       body: ["client_message_id": clientMessageId.uuidString.lowercased(), "body": body, "security_domain": domain],
                       headers: ["Idempotency-Key": "client-message:\(clientMessageId.uuidString.lowercased())"])
    }

    public func confirmProposal(messageId: String) async throws -> ConfirmResultDTO {
        try await call("POST", "/v1/chat/proposals/\(messageId)/confirm", body: [String: String](),
                       headers: ["Idempotency-Key": "confirm:\(messageId)"])
    }

    public func dismissProposal(messageId: String) async throws {
        let _: [String: String] = try await call("POST", "/v1/chat/proposals/\(messageId)/dismiss", body: [String: String]())
    }

    public func integrations() async throws -> [IntegrationDTO] { try await call("GET", "/v1/integrations") }
    public func notificationStatus() async throws -> NotificationStatusDTO { try await call("GET", "/v1/notifications/status") }
    public func devices() async throws -> [DeviceDTO] { try await call("GET", "/v1/devices") }

    public func revokeDevice(id: String) async throws {
        let _: [String: AnyCodableValue] = try await call("DELETE", "/v1/devices/\(id)")
    }

    public func logout() async throws {
        let _: [String: Bool] = try await call("POST", "/v1/auth/logout", body: [String: String]())
    }

    // MARK: Gate B1 — conversations, turns, runs

    public func conversations(cursor: String? = nil, limit: Int = 30) async throws -> (items: [ConversationDTO], next: String?) {
        var q = [URLQueryItem(name: "limit", value: String(limit))]
        if let cursor { q.append(URLQueryItem(name: "cursor", value: cursor)) }
        let env: Envelope<[ConversationDTO]> = try await callEnvelope("GET", "/v1/chat/conversations", query: q)
        if case .string(let c) = env.meta.nextCursor { return (env.data, c) }
        return (env.data, nil)
    }

    public func renameConversation(id: String, title: String) async throws -> ConversationDTO {
        try await call("PATCH", "/v1/chat/conversations/\(id)", body: ["title": title])
    }

    public func archiveConversation(id: String) async throws -> ConversationDTO {
        try await call("PATCH", "/v1/chat/conversations/\(id)", body: ["archived": true])
    }

    public func conversationMessages(id: String, beforeSeq: Int? = nil, limit: Int = 50) async throws -> [MessageDTO] {
        var q = [URLQueryItem(name: "limit", value: String(limit))]
        if let beforeSeq { q.append(URLQueryItem(name: "before_seq", value: String(beforeSeq))) }
        return try await call("GET", "/v1/chat/conversations/\(id)/messages", query: q)
    }

    /// The owner's one continuous thread with Della: every message, oldest first, across earlier chats.
    public func threadMessages(beforeSeq: Int? = nil, afterSeq: Int? = nil, limit: Int = 50) async throws -> [MessageDTO] {
        var q = [URLQueryItem(name: "limit", value: String(limit))]
        if let beforeSeq { q.append(URLQueryItem(name: "before_seq", value: String(beforeSeq))) }
        if let afterSeq { q.append(URLQueryItem(name: "after_seq", value: String(afterSeq))) }
        return try await call("GET", "/v1/chat/thread/messages", query: q)
    }

    public func threadSearch(_ q: String) async throws -> [MessageDTO] {
        try await call("GET", "/v1/chat/thread/search", query: [URLQueryItem(name: "q", value: q)])
    }

    public func threadPinned() async throws -> [MessageDTO] { try await call("GET", "/v1/chat/thread/pinned") }

    public func pin(messageId: String, pinned: Bool) async throws -> MessageDTO {
        struct Body: Encodable { let pinned: Bool }
        return try await call("POST", "/v1/chat/messages/\(messageId)/pin", body: Body(pinned: pinned),
                              headers: ["Idempotency-Key": "pin:\(messageId):\(pinned):\(UUID().uuidString)"])
    }

    /// Tapback. 👍 on an open proposal confirms it; ✅ on a nudge completes its task.
    public func react(messageId: String, reaction: String?) async throws -> ReactionResultDTO {
        struct Body: Encodable { let reaction: String? 
            func encode(to e: Encoder) throws { var c = e.container(keyedBy: K.self); try c.encode(reaction, forKey: .reaction) }
            enum K: String, CodingKey { case reaction }
        }
        return try await call("POST", "/v1/chat/messages/\(messageId)/reaction", body: Body(reaction: reaction),
                              headers: ["Idempotency-Key": "react:\(messageId):\(reaction ?? "none"):\(UUID().uuidString)"])
    }

    public func habits() async throws -> [HabitDTO] { try await call("GET", "/v1/habits") }
    public func projects() async throws -> [ProjectDTO] { try await call("GET", "/v1/tasks/projects") }

    /// Idempotent: the same `clientEventId` always maps to the same run, so retries after a lost
    /// response never start a second (paid) generation.
    public func submitTurn(_ turn: TurnRequest) async throws -> TurnReceiptDTO {
        try await call("POST", "/v1/chat/turns", body: turn, headers: ["Idempotency-Key": "turn:\(turn.clientEventId)"])
    }

    public func runStatus(id: String) async throws -> RunStatusDTO { try await call("GET", "/v1/chat/runs/\(id)") }

    public func cancelRun(id: String) async throws {
        let _: [String: String] = try await call("POST", "/v1/chat/runs/\(id)/cancel", body: [String: String]())
    }

    /// Server-sent events after `after`. Bearer auth in the header, never in the URL.
    public func runEvents(id: String, after: Int) async throws -> AsyncThrowingStream<RunEvent, Error> {
        guard let session else { throw DellaError.notPaired }
        var request = try makeRequest("GET", "/v1/chat/runs/\(id)/events",
                                      query: [URLQueryItem(name: "after", value: String(after))], body: nil, headers: [:])
        request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        request.setValue("Bearer \(try await session.accessToken(api: self))", forHTTPHeaderField: "Authorization")
        request.timeoutInterval = 120
        let result: (status: Int, lines: AsyncThrowingStream<String, Error>)
        do { result = try await transport.lines(request) } catch let e as URLError { throw map(e) }
        if result.status == 401 { throw DellaError.sessionExpired }
        if result.status == 404 { throw DellaError.notFound }
        guard result.status == 200 else { throw DellaError.server(code: "http_\(result.status)", traceId: nil) }
        let lines = result.lines
        return AsyncThrowingStream { c in
            let task = Task {
                var parser = SSEParser()
                do {
                    for try await line in lines {
                        if let e = parser.feed(line) {
                            c.yield(e)
                            if e.isTerminal { break }
                        }
                    }
                    c.finish()
                } catch let e as URLError {
                    c.finish(throwing: DellaError.offline)
                    _ = e
                } catch {
                    c.finish(throwing: error)
                }
            }
            c.onTermination = { _ in task.cancel() }
        }
    }

    // MARK: Gate B1 — attachments and transcription

    public func uploadArtifact(data: Data, filename: String, domain: String = "personal", idempotencyKey: String,
                               progress: @escaping @Sendable (Double) -> Void = { _ in }) async throws -> ArtifactDTO {
        guard let session else { throw DellaError.notPaired }
        var allowRefresh = true
        while true {
            var request = try makeRequest("POST", "/v1/artifacts/uploads",
                                          query: [URLQueryItem(name: "filename", value: filename),
                                                  URLQueryItem(name: "security_domain", value: domain)],
                                          body: nil, headers: ["Idempotency-Key": idempotencyKey,
                                                               "X-Content-SHA256": Hashing.sha256Hex(data)])
            request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
            request.setValue("Bearer \(try await session.accessToken(api: self))", forHTTPHeaderField: "Authorization")
            request.timeoutInterval = 300
            let response: HTTPResponse
            do { response = try await transport.upload(request, body: data, progress: progress) } catch let e as URLError { throw map(e) }
            if response.status == 401, allowRefresh, errorBody(response)?.error.code == "token_expired" {
                allowRefresh = false
                await session.invalidateAccessToken()
                continue
            }
            return try decode(response)
        }
    }

    public func artifact(id: String) async throws -> ArtifactDTO { try await call("GET", "/v1/artifacts/\(id)") }

    public func artifactContent(id: String) async throws -> Data {
        guard let session else { throw DellaError.notPaired }
        var request = try makeRequest("GET", "/v1/artifacts/\(id)/content", query: [], body: nil, headers: [:])
        request.setValue("Bearer \(try await session.accessToken(api: self))", forHTTPHeaderField: "Authorization")
        let r = try await send(request)
        guard (200..<300).contains(r.status) else {
            let _: [String: String] = try decode(r)
            throw DellaError.decoding
        }
        return r.body
    }

    public func deleteArtifact(id: String) async throws {
        let _: [String: AnyCodableValue] = try await call("DELETE", "/v1/artifacts/\(id)")
    }

    public func requestTranscription(artifactId: String) async throws -> TranscriptionDTO {
        try await call("POST", "/v1/audio/transcriptions", body: ["artifact_id": artifactId],
                       headers: ["Idempotency-Key": "transcribe:\(artifactId)"])
    }

    public func transcription(id: String) async throws -> TranscriptionDTO { try await call("GET", "/v1/audio/transcriptions/\(id)") }

    public func aiStatus() async throws -> AIStatusDTO { try await call("GET", "/v1/ai/status") }
    public func aiUsage() async throws -> AIUsageDTO { try await call("GET", "/v1/ai/usage") }

    // MARK: Gate B2 — reminders, local notification schedule, settings, briefing

    public func tasks(view: String, query extra: [URLQueryItem]) async throws -> [TaskDTO] {
        try await call("GET", "/v1/tasks", query: [URLQueryItem(name: "view", value: view), URLQueryItem(name: "limit", value: "200")] + extra)
    }

    public func updateTask(id: String, version: Int, _ req: TaskPatchRequest, idempotencyKey: String) async throws -> TaskDTO {
        try await call("PATCH", "/v1/tasks/\(id)", body: req, headers: ["If-Match": "\"\(version)\"", "Idempotency-Key": idempotencyKey])
    }

    public func completeTask(id: String, version: Int, idempotencyKey: String) async throws -> TaskDTO {
        try await call("POST", "/v1/tasks/\(id)/complete", body: [String: String](),
                       headers: ["If-Match": "\"\(version)\"", "Idempotency-Key": idempotencyKey])
    }

    public func taskReminders(id: String) async throws -> [ReminderDTO] { try await call("GET", "/v1/tasks/\(id)/reminders") }

    public func notificationSchedule() async throws -> ScheduleDTO { try await call("GET", "/v1/notifications/schedule") }

    public func sendReceipt(_ receipt: ClientReceiptRequest) async throws -> ReceiptResultDTO {
        try await call("POST", "/v1/notifications/client-receipts", body: receipt)
    }

    public func acknowledgeReminder(id: String, request: ReminderActionRequest) async throws -> InteractionResultDTO {
        try await call("POST", "/v1/reminders/\(id)/acknowledge", body: request)
    }

    public func snoozeReminder(id: String, request: ReminderActionRequest) async throws -> InteractionResultDTO {
        try await call("POST", "/v1/reminders/\(id)/snooze", body: request)
    }

    public func previewReminders(_ req: ReminderPreviewRequest) async throws -> ReminderPreviewDTO {
        try await call("POST", "/v1/reminders/preview", body: req)
    }

    public func reminderPolicies() async throws -> [ReminderPolicyDTO] { try await call("GET", "/v1/reminder-policies") }

    public func notificationSettings() async throws -> NotificationPrefsDTO { try await call("GET", "/v1/settings/notifications") }

    public func updateNotificationSettings(version: Int, _ patch: NotificationPrefsPatch) async throws -> NotificationPrefsDTO {
        try await call("PATCH", "/v1/settings/notifications", body: patch, headers: ["If-Match": "\"\(version)\""])
    }

    public func briefing(date: String? = nil) async throws -> BriefingDTO {
        try await call("GET", "/v1/briefings/today", query: date.map { [URLQueryItem(name: "date", value: $0)] } ?? [])
    }

    public func plan(date: String) async throws -> PlanResponseDTO { try await call("GET", "/v1/plans/\(date)") }

    public func savePlan(date: String, _ req: PlanRequest, version: Int?) async throws -> PlanResponseDTO {
        try await call("PUT", "/v1/plans/\(date)", body: req, headers: version.map { ["If-Match": "\"\($0)\""] } ?? [:])
    }

    public func reviewPlan(date: String) async throws -> PlanResponseDTO {
        try await call("POST", "/v1/plans/\(date)/review", body: [String: String]())
    }

    // MARK: Gate D — Google Calendar

    public func googleCalendarAuthorizeURL() async throws -> AuthorizeURLDTO {
        try await call("GET", "/v1/integrations/google_calendar/authorize")
    }

    public func disconnectGoogleCalendar() async throws {
        let _: [String: Bool] = try await call("DELETE", "/v1/integrations/google_calendar")
    }

    public func syncGoogleCalendar() async throws {
        let _: [String: Int] = try await call("POST", "/v1/integrations/google_calendar/sync", body: [String: String]())
    }

    // MARK: Gate E — proactive suggestions

    public func suggestions() async throws -> SuggestionsDTO { try await call("GET", "/v1/suggestions") }

    public func dismissSuggestion(key: String) async throws {
        let _: [String: String] = try await call("POST", "/v1/suggestions/\(key)/dismiss", body: [String: String]())
    }

    // MARK: Gate C — read sync

    public func syncChanges(after: String?) async throws -> SyncPageDTO {
        var q = [URLQueryItem(name: "limit", value: "200")]
        if let after { q.append(URLQueryItem(name: "after", value: after)) }
        return try await call("GET", "/v1/sync/changes", query: q)
    }

    // MARK: Gate C — memories

    public func memories(includeHistory: Bool = false) async throws -> [MemoryDTO] {
        try await call("GET", "/v1/memories", query: [URLQueryItem(name: "include_history", value: includeHistory ? "true" : "false")])
    }

    public func memory(id: String) async throws -> MemoryDTO { try await call("GET", "/v1/memories/\(id)") }

    public func searchMemories(_ q: String) async throws -> MemorySearchDTO {
        try await call("GET", "/v1/memories/search", query: [URLQueryItem(name: "q", value: q)])
    }

    public func createMemory(_ req: MemoryCreateRequest, idempotencyKey: String) async throws -> MemoryDTO {
        try await call("POST", "/v1/memories", body: req, headers: ["Idempotency-Key": idempotencyKey])
    }

    public func correctMemory(id: String, _ req: MemoryCorrectRequest) async throws -> MemoryDTO {
        try await call("POST", "/v1/memories/\(id)/correct", body: req)
    }

    public func confirmMemory(id: String) async throws -> MemoryDTO {
        try await call("POST", "/v1/memories/\(id)/confirm", body: [String: String]())
    }

    public func deleteMemory(id: String) async throws {
        let _: [String: AnyCodableValue] = try await call("DELETE", "/v1/memories/\(id)")
    }

    // MARK: plumbing

    private func callEnvelope<T: Decodable & Sendable>(_ method: String, _ path: String, query: [URLQueryItem]) async throws -> Envelope<T> {
        guard let session else { throw DellaError.notPaired }
        var allowRefresh = true
        while true {
            var request = try makeRequest(method, path, query: query, body: nil, headers: [:])
            request.setValue("Bearer \(try await session.accessToken(api: self))", forHTTPHeaderField: "Authorization")
            let response = try await send(request)
            if response.status == 401, allowRefresh, errorBody(response)?.error.code == "token_expired" {
                allowRefresh = false
                await session.invalidateAccessToken()
                continue
            }
            if (200..<300).contains(response.status) {
                do { return try decoder.decode(Envelope<T>.self, from: response.body) } catch { throw DellaError.decoding }
            }
            let _: [String: String] = try decode(response)
            throw DellaError.decoding
        }
    }

    private func map(_ e: URLError) -> DellaError {
        switch e.code {
        case .serverCertificateUntrusted, .serverCertificateHasBadDate, .serverCertificateNotYetValid,
             .serverCertificateHasUnknownRoot, .clientCertificateRejected, .secureConnectionFailed:
            return .invalidServerCertificate
        default:
            return .offline
        }
    }

    private func call<T: Decodable & Sendable>(_ method: String, _ path: String, query: [URLQueryItem] = [],
                                               auth: Bool = true, headers: [String: String] = [:]) async throws -> T {
        try await call(method, path, query: query, bodyData: nil, auth: auth, headers: headers)
    }

    private func call<T: Decodable & Sendable, B: Encodable>(_ method: String, _ path: String, query: [URLQueryItem] = [],
                                                             body: B, auth: Bool = true,
                                                             headers: [String: String] = [:]) async throws -> T {
        let data: Data
        do { data = try encoder.encode(body) } catch { throw DellaError.validation("Could not encode request.") }
        return try await call(method, path, query: query, bodyData: data, auth: auth, headers: headers)
    }

    private func call<T: Decodable & Sendable>(_ method: String, _ path: String, query: [URLQueryItem],
                                               bodyData: Data?, auth: Bool, headers: [String: String]) async throws -> T {
        var allowRefresh = auth
        while true {
            var request = try makeRequest(method, path, query: query, body: bodyData, headers: headers)
            if auth {
                guard let session else { throw DellaError.notPaired }
                request.setValue("Bearer \(try await session.accessToken(api: self))", forHTTPHeaderField: "Authorization")
            }
            let response = try await send(request)
            if response.status == 401, allowRefresh, let session,
               let code = errorBody(response)?.error.code, code == "token_expired" || code == "session_revoked" {
                allowRefresh = false
                await session.invalidateAccessToken()
                continue
            }
            return try decode(response)
        }
    }

    private func makeRequest(_ method: String, _ path: String, query: [URLQueryItem], body: Data?,
                             headers: [String: String]) throws -> URLRequest {
        guard var comps = URLComponents(url: baseURL.appendingPathComponent(path), resolvingAgainstBaseURL: false) else {
            throw DellaError.validation("Invalid server URL.")
        }
        if !query.isEmpty { comps.queryItems = query }
        guard let url = comps.url else { throw DellaError.validation("Invalid server URL.") }
        var r = URLRequest(url: url, timeoutInterval: 20)
        r.httpMethod = method
        r.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            r.httpBody = body
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        for (k, v) in headers { r.setValue(v, forHTTPHeaderField: k) }
        return r
    }

    private func send(_ request: URLRequest) async throws -> HTTPResponse {
        do {
            return try await transport.send(request)
        } catch let e as URLError {
            switch e.code {
            case .serverCertificateUntrusted, .serverCertificateHasBadDate, .serverCertificateNotYetValid,
                 .serverCertificateHasUnknownRoot, .clientCertificateRejected, .secureConnectionFailed:
                throw DellaError.invalidServerCertificate
            default:
                throw DellaError.offline
            }
        }
    }

    private func errorBody(_ r: HTTPResponse) -> APIErrorBody? { try? decoder.decode(APIErrorBody.self, from: r.body) }

    private func decode<T: Decodable & Sendable>(_ r: HTTPResponse) throws -> T {
        if (200..<300).contains(r.status) {
            do { return try decoder.decode(Envelope<T>.self, from: r.body).data } catch { throw DellaError.decoding }
        }
        let err = errorBody(r)
        let code = err?.error.code ?? "http_\(r.status)"
        switch (r.status, code) {
        case (401, "pairing_failed"): throw DellaError.pairingFailed
        case (401, "device_revoked"), (401, "refresh_reuse"), (401, "device_proof_invalid"), (401, "device_proof_required"):
            throw DellaError.deviceRevoked
        case (401, "device_proof_stale"):
            throw DellaError.validation("This iPhone's clock looks wrong. Turn on Set Automatically in Settings › General › Date & Time.")
        case (401, _): throw DellaError.sessionExpired
        case (429, "too_many_active_runs"): throw DellaError.busy(err?.error.message ?? "Della is still answering.")
        case (429, _): throw DellaError.rateLimited(retryAfterSeconds: r.headers["retry-after"].flatMap(Int.init))
        case (409, _): throw DellaError.conflict(code: code)
        case (404, _): throw DellaError.notFound
        case (402, _): throw DellaError.budgetExhausted(err?.error.message ?? "The AI budget is used up.")
        case (503, "provider_not_configured"): throw DellaError.providerNotConfigured(err?.error.message ?? "AI isn't configured on the server.")
        case (503, "transcription_not_configured"): throw DellaError.transcriptionNotConfigured(err?.error.message ?? "Transcription isn't configured.")
        case (415, _): throw DellaError.validation(err?.error.message ?? "This file type isn't supported.")
        case (403, _), (422, _): throw DellaError.validation(err?.error.message ?? "The request was rejected.")
        default: throw DellaError.server(code: code, traceId: err?.meta?.traceId)
        }
    }
}

/// Loose JSON value for endpoints whose payload the client ignores.
public enum AnyCodableValue: Decodable, Sendable {
    case string(String), bool(Bool), number(Double), null
    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let n = try? c.decode(Double.self) { self = .number(n) }
        else { self = .string(try c.decode(String.self)) }
    }
}

extension DellaAPI: ScheduleAPI, ReminderActionAPI, SyncAPI {}
