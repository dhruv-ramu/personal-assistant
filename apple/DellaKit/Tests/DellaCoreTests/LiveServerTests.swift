import Foundation
import Testing
@testable import DellaCore

/// End-to-end against a real local Della server. Opt-in: set DELLA_E2E_SERVER and a fresh
/// DELLA_E2E_CODE from `della admin pairing-code`. Never point this at production.
@Suite(.enabled(if: ProcessInfo.processInfo.environment["DELLA_E2E_CODE"] != nil))
struct LiveServerTests {
    @Test func pairCreateTaskChatAndComplete() async throws {
        let env = ProcessInfo.processInfo.environment
        let server = URL(string: env["DELLA_E2E_SERVER"] ?? "http://localhost:8000")!
        let store = InMemoryCredentialStore()
        let session = SessionManager(store: store)
        try await PairingService(serverURL: server, session: session)
            .pair(code: try #require(env["DELLA_E2E_CODE"]), platform: "test", deviceName: "Swift E2E")
        let api = DellaAPI(baseURL: server, session: session)

        let me = try await api.me()
        #expect(me.domains.contains { $0.slug == "personal" })

        let task = try await api.createTask(
            TaskCreateRequest(title: "[Sample] Swift client task", priority: 3,
                              due: DueDTO(kind: .date, on: "2030-02-01", timezone: "America/Los_Angeles")),
            idempotencyKey: "swift-e2e:\(UUID().uuidString)")
        #expect(task.due.kind == .date && task.due.on == "2030-02-01")

        let cmid = UUID()
        let sent = try await api.sendMessage(clientMessageId: cmid, body: "Remind me to water the plants tomorrow at 9 AM")
        let resent = try await api.sendMessage(clientMessageId: cmid, body: "Remind me to water the plants tomorrow at 9 AM")
        #expect(sent.id == resent.id)  // outbox retry is idempotent

        var reply: MessageDTO?
        for _ in 0..<20 where reply == nil {
            try await Task.sleep(for: .milliseconds(500))
            reply = try await api.messages(afterSeq: sent.seq).first { $0.replyToId == sent.id }
        }
        let proposal = try #require(reply)
        #expect(proposal.isMock && proposal.proposal?.type == "task_proposal")
        let confirmed = try await api.confirmProposal(messageId: proposal.id)
        #expect(confirmed.task?.title == "Water the plants")

        let done = try await api.completeTask(id: task.id, version: task.version)
        #expect(done.state == "completed")
        await #expect(throws: DellaError.conflict(code: "version_conflict")) {
            _ = try await api.completeTask(id: task.id, version: task.version)
        }
        let integrations = try await api.integrations()
        #expect(integrations.allSatisfy { !$0.connected })
        try await api.logout()
        await #expect(throws: DellaError.self) { _ = try await api.me() }
    }
}
