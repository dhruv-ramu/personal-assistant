import Foundation

extension RunTranscript {
    /// Adopt the server's authoritative state (used after relaunch or when streaming gives up).
    public mutating func reconcile(with status: RunStatusDTO) {
        self = RunTranscript(lastSeq: status.lastEventSeq, text: status.assistantMessage.body, state: status.state)
        storedError = status.error?.message
    }
}

/// Follows a run: streams events, reconnects from the last applied sequence number, de-duplicates
/// overlaps, and falls back to authoritative status. It never submits a new turn (no duplicate
/// paid generation); "retry" is always an explicit user action.
public struct RunFollower: Sendable {
    public let api: DellaAPI
    public let maxReconnects: Int
    public let sleep: @Sendable (Double) async -> Void

    public init(api: DellaAPI, maxReconnects: Int = 4,
                sleep: @escaping @Sendable (Double) async -> Void = { try? await Task.sleep(for: .seconds($0)) }) {
        self.api = api; self.maxReconnects = maxReconnects; self.sleep = sleep
    }

    public func follow(runId: String, from start: RunTranscript = RunTranscript()) -> AsyncStream<RunTranscript> {
        AsyncStream { continuation in
            let task = Task {
                var t = start
                var failures = 0
                while !Task.isCancelled {
                    do {
                        let events = try await api.runEvents(id: runId, after: t.lastSeq)
                        for try await e in events where t.apply(e) {
                            continuation.yield(t)
                        }
                        if t.isTerminal { break }
                        failures = 0  // server closed (e.g. 10-minute cap): resume from lastSeq
                    } catch let e as DellaError where e.requiresRepairing || e == .notFound {
                        break
                    } catch {
                        failures += 1
                        if failures > maxReconnects { break }
                        await sleep(min(8, 0.5 * pow(2, Double(failures))))
                    }
                }
                if !t.isTerminal, let status = try? await api.runStatus(id: runId) {
                    var r = t
                    r.reconcile(with: status)
                    if r.isTerminal || r.lastSeq >= t.lastSeq { continuation.yield(r) }
                }
                continuation.finish()
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
}
