import DellaCore
import Foundation

/// Offline demo/preview data served through the real decoding path. Everything is synthetic
/// and labelled "[Sample]"; it is used only for previews and the explicit demo mode.
public struct FixtureTransport: HTTPTransport {
    public init() {}

    public func send(_ request: URLRequest) async throws -> HTTPResponse {
        let path = request.url?.path ?? ""
        let method = request.httpMethod ?? "GET"
        let body: String
        switch (method, path) {
        case ("POST", "/v1/auth/refresh"):
            body = #"{"access_token":"demo-access","token_type":"Bearer","access_expires_at":"2099-01-01T00:00:00Z","refresh_token":"demo","refresh_expires_at":"2099-01-01T00:00:00Z","device_id":"demo"}"#
        case ("GET", "/v1/me"):
            body = #"{"display_name":"Demo","home_timezone":"America/Los_Angeles","current_timezone":"America/Los_Angeles","device_id":"demo","domains":[{"slug":"personal","label":"Personal"},{"slug":"university","label":"University"}]}"#
        case ("GET", "/v1/tasks"):
            body = "[\(Self.task1),\(Self.task2)]"
        case ("GET", let p) where p.hasPrefix("/v1/tasks/"):
            body = Self.task1
        case ("GET", "/v1/chat/messages"):
            body = "[\(Self.msgUser),\(Self.msgProposal)]"
        case ("GET", "/v1/integrations"):
            body = #"[{"provider":"google_calendar","label":"Google Calendar","status":"not_configured","connected":false,"last_successful_sync_at":null,"available_in":"Gate D"},{"provider":"gmail","label":"Gmail","status":"not_configured","connected":false,"last_successful_sync_at":null,"available_in":"Gate D"},{"provider":"canvas","label":"UCSD Canvas","status":"not_configured","connected":false,"last_successful_sync_at":null,"available_in":"Gate D"}]"#
        case ("GET", "/v1/notifications/status"):
            body = #"{"server_push":"not_configured","delivery_sink":"mock_sink","note":"Gate A records reminders in an internal mock sink."}"#
        case ("GET", "/v1/devices"):
            body = #"[{"id":"demo","platform":"ios","name":"[Sample] iPhone","created_at":"2027-01-05T17:00:00Z","last_seen_at":"2027-01-05T17:00:00Z","revoked_at":null,"is_current":true}]"#
        default:
            return HTTPResponse(status: 403, headers: [:], body: Data(#"{"error":{"code":"demo_read_only","message":"Demo data is read-only. Pair with a server to make changes.","retryable":false,"details":{}},"meta":{"trace_id":"demo"}}"#.utf8))
        }
        return HTTPResponse(status: 200, headers: [:], body: Data(#"{"data":\#(body),"meta":{"trace_id":"demo","next_cursor":null}}"#.utf8))
    }

    static let task1 = #"{"id":"t1","title":"[Sample] Finish draft","detail":null,"state":"planned","priority":3,"domain":"personal","due":{"kind":"datetime","at":"2030-01-08T02:00:00Z","on":null,"timezone":"America/Los_Angeles","floating":false},"is_overdue":false,"version":1,"source":{"kind":"dev_seed","ref":null},"completed_at":null,"created_at":"2027-01-05T17:00:00Z","updated_at":"2027-01-05T17:00:00Z","history":[{"type":"created","previous_state":null,"new_state":"planned","version":1,"actor":"device","occurred_at":"2027-01-05T17:00:00Z","change":{}}],"reminders":[{"id":"r1","kind":"due","fire_at":"2030-01-08T02:00:00Z","state":"scheduled","task_version":1}]}"#
    static let task2 = #"{"id":"t2","title":"[Sample] Review notes","detail":null,"state":"planned","priority":2,"domain":"university","due":{"kind":"date","at":null,"on":"2030-01-09","timezone":"America/Los_Angeles","floating":false},"is_overdue":false,"version":1,"source":{"kind":"dev_seed","ref":null},"completed_at":null,"created_at":"2027-01-05T17:00:00Z","updated_at":"2027-01-05T17:00:00Z"}"#
    static let msgUser = #"{"id":"m1","seq":1,"role":"user","body":"Remind me to submit the draft tomorrow at 6 PM.","domain":"personal","client_message_id":null,"reply_to_id":null,"is_mock":false,"model_provider":null,"proposal":null,"proposal_state":null,"created_at":"2027-01-05T17:00:00Z"}"#
    static let msgProposal = #"{"id":"m2","seq":2,"role":"assistant","body":"Development mock model: Create task “Submit the draft” due Wed 06 Jan, 6:00 PM PST?","domain":"personal","client_message_id":null,"reply_to_id":"m1","is_mock":true,"model_provider":"mock","proposal":{"type":"task_proposal","text":"…","title":"Submit the draft","due":{"kind":"datetime","at":"2027-01-06T18:00:00-08:00","timezone":"America/Los_Angeles"},"priority":2},"proposal_state":"proposed","created_at":"2027-01-05T17:00:01Z"}"#
}

extension AppModel {
    /// Explicit, visibly-labelled demo mode for previews and first-run exploration.
    @MainActor public static func demo() -> AppModel {
        let store = InMemoryCredentialStore(StoredCredentials(refreshToken: "demo", deviceId: "demo",
                                                              serverURL: URL(string: "https://demo.invalid")!))
        return AppModel(store: store, transport: FixtureTransport(), defaultServerURL: URL(string: "https://demo.invalid")!,
                        outbox: nil, isDemo: true)
    }
}
