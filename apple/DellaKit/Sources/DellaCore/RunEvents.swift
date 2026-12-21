import Foundation

/// One normalized server-sent event from `/v1/chat/runs/{id}/events`.
public struct RunEvent: Sendable, Equatable {
    public let seq: Int
    public let type: String
    public let data: [String: JSONValue]

    public var text: String? { data["text"]?.stringValue }
    public var isTerminal: Bool { ["run_completed", "run_failed", "run_cancelled"].contains(type) }
}

/// Minimal JSON value for event payloads.
public enum JSONValue: Sendable, Equatable, Decodable {
    case string(String), number(Double), bool(Bool), object([String: JSONValue]), array([JSONValue]), null

    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let n = try? c.decode(Double.self) { self = .number(n) }
        else if let s = try? c.decode(String.self) { self = .string(s) }
        else if let a = try? c.decode([JSONValue].self) { self = .array(a) }
        else { self = .object(try c.decode([String: JSONValue].self)) }
    }

    public var stringValue: String? { if case .string(let s) = self { s } else { nil } }
    public var boolValue: Bool? { if case .bool(let b) = self { b } else { nil } }
}

/// Incremental SSE parser (line-based, per the HTML spec subset the server emits).
public struct SSEParser: Sendable {
    private var id: Int?
    private var event: String?
    private var data: [String] = []

    public init() {}

    /// Feed one line (without the newline). Returns an event when a blank line completes one.
    public mutating func feed(_ line: String) -> RunEvent? {
        if line.isEmpty {
            defer { id = nil; event = nil; data = [] }
            guard let id, let event, !data.isEmpty,
                  let payload = try? JSONDecoder().decode([String: JSONValue].self, from: Data(data.joined(separator: "\n").utf8))
            else { return nil }
            return RunEvent(seq: id, type: event, data: payload)
        }
        if line.hasPrefix(":") { return nil }  // comment / heartbeat
        if line.hasPrefix("id: ") { id = Int(line.dropFirst(4)) }
        else if line.hasPrefix("event: ") { event = String(line.dropFirst(7)) }
        else if line.hasPrefix("data: ") { data.append(String(line.dropFirst(6))) }
        return nil
    }
}

/// Tracks what a client has applied, so overlapping reconnects never duplicate text.
public struct RunTranscript: Sendable, Equatable {
    public private(set) var lastSeq: Int
    public private(set) var text: String
    public private(set) var state: String
    public private(set) var errorMessage: String?
    var storedError: String? { get { errorMessage } set { errorMessage = newValue } }
    public private(set) var errorRetryable: Bool = false
    public private(set) var proposalPresent: Bool = false

    public init(lastSeq: Int = 0, text: String = "", state: String = "queued") {
        self.lastSeq = lastSeq; self.text = text; self.state = state
    }

    public var isTerminal: Bool { ["completed", "failed", "interrupted", "cancelled"].contains(state) }

    /// Applies an event once; returns false for duplicates/out-of-order replays.
    @discardableResult
    public mutating func apply(_ e: RunEvent) -> Bool {
        guard e.seq > lastSeq else { return false }
        lastSeq = e.seq
        switch e.type {
        case "run_started": state = "running"
        case "text_delta": text += e.text ?? ""
        case "run_completed":
            state = "completed"
            if let final = e.data["final_text"]?.stringValue { text = final }
            if case .object = e.data["proposal"] { proposalPresent = true }
        case "run_failed":
            state = text.isEmpty ? "failed" : "interrupted"
            errorMessage = e.data["message"]?.stringValue
            errorRetryable = e.data["retryable"]?.boolValue ?? false
        case "run_cancelled": state = "cancelled"
        case "cancel_requested": state = "cancel_requested"
        default: break
        }
        return true
    }
}
