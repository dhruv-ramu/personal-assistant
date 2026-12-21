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

    public func pairComplete(challengeId: String, code: String) async throws -> TokensDTO {
        try await call("POST", "/v1/auth/pair/complete", body: ["challenge_id": challengeId, "code": code], auth: false)
    }

    public func refresh(refreshToken: String) async throws -> TokensDTO {
        try await call("POST", "/v1/auth/refresh", body: ["refresh_token": refreshToken], auth: false)
    }

    // MARK: owner data

    public func me() async throws -> MeDTO { try await call("GET", "/v1/me") }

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

    // MARK: plumbing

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
        case (401, "device_revoked"), (401, "refresh_reuse"): throw DellaError.deviceRevoked
        case (401, _): throw DellaError.sessionExpired
        case (429, _): throw DellaError.rateLimited(retryAfterSeconds: r.headers["retry-after"].flatMap(Int.init))
        case (409, _): throw DellaError.conflict(code: code)
        case (404, _): throw DellaError.notFound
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
