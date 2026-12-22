import DellaCore
import PhotosUI
import SwiftUI
import UniformTypeIdentifiers

/// One row in the conversation: a server message, or a local message still waiting to send.
struct ConversationRow: Identifiable, Equatable {
    enum Kind: Equatable { case server(MessageDTO), local(OutboxEntry) }
    let kind: Kind
    var id: String {
        switch kind {
        case .server(let m): m.id
        case .local(let e): "local-\(e.id.uuidString)"
        }
    }
}

@MainActor @Observable
final class ConversationModel {
    private(set) var conversationId: String?
    var messages: [MessageDTO] = []
    var pending: [OutboxEntry] = []
    /// Live transcripts for assistant messages currently streaming (keyed by assistant message id).
    var live: [String: RunTranscript] = [:]
    var draft = ""
    var attachments: [AttachmentDraft] = []
    var loadError: DellaError?
    var actionError: DellaError?
    var isLoading = false
    var hasOlder = true
    var aiStatus: AIStatusDTO?
    private var followers: [String: Task<Void, Never>] = [:]
    private var lastUIUpdate: [String: Date] = [:]

    /// True for the one continuous thread: history spans every earlier chat and new turns are sent
    /// without a conversation id (the server routes them to the owner's thread).
    let isThread: Bool

    init(conversationId: String?) { self.conversationId = conversationId; isThread = false }
    init(thread: Void) { conversationId = nil; isThread = true }

    private func page(_ api: DellaAPI, beforeSeq: Int? = nil) async throws -> [MessageDTO] {
        if isThread { return try await api.threadMessages(beforeSeq: beforeSeq) }
        guard let id = conversationId else { return [] }
        return try await api.conversationMessages(id: id, beforeSeq: beforeSeq)
    }

    var activeRun: (runId: String, assistantId: String)? {
        for m in messages.reversed() where m.role == "assistant" {
            let state = live[m.id]?.state ?? m.status ?? "completed"
            if ["queued", "running", "pending", "processing", "cancel_requested"].contains(state), let run = m.runId {
                return (run, m.id)
            }
        }
        return nil
    }

    var canSend: Bool {
        let hasText = !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return (hasText || !attachments.isEmpty) && attachments.allSatisfy(\.isUploaded) && activeRun == nil
    }

    var rows: [ConversationRow] {
        let sent = Set(messages.compactMap { $0.clientMessageId?.lowercased() })
        return messages.map { ConversationRow(kind: .server($0)) }
            + pending.filter { !sent.contains($0.id.uuidString.lowercased()) }.map { ConversationRow(kind: .local($0)) }
    }

    // MARK: loading

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        if aiStatus == nil { aiStatus = try? await api.aiStatus() }
        await refreshPending(app)
        guard isThread || conversationId != nil else { return }
        isLoading = messages.isEmpty
        defer { isLoading = false }
        do {
            let page = try await page(api)
            messages = page
            if isThread { app.thread.ingest(page, app) }
            hasOlder = page.count == 50
            loadError = nil
            app.markOnline()
            resumeGenerating(app)
        } catch let e as DellaError {
            app.report(e)
            loadError = e
        } catch { loadError = .decoding }
    }

    func loadOlder(_ app: AppModel) async {
        guard let api = app.api, isThread || conversationId != nil, hasOlder, let first = messages.first else { return }
        do {
            let older = try await page(api, beforeSeq: first.seq)
            hasOlder = older.count == 50
            messages = older + messages
        } catch { hasOlder = false }
    }

    /// After relaunch or reconnect: follow any reply that is still generating.
    private func resumeGenerating(_ app: AppModel) {
        for m in messages where m.role == "assistant" && m.isGenerating {
            if let run = m.runId, followers[m.id] == nil { follow(runId: run, assistantId: m.id, app) }
        }
    }

    private func refreshPending(_ app: AppModel) async {
        let all = await app.outbox?.pending() ?? []
        pending = all.filter { ($0.conversationId == nil && conversationId == nil) || $0.conversationId == conversationId }
            .sorted { $0.sequence < $1.sequence }
    }

    // MARK: sending

    func send(_ app: AppModel) async {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard canSend, let outbox = app.outbox else {
            if app.outbox == nil { actionError = .validation("Demo data is read-only.") }
            return
        }
        let ids = attachments.compactMap { $0.artifact?.id }
        do {
            _ = try await outbox.enqueue(body: text, domain: "personal", conversationId: conversationId, attachmentIds: ids)
        } catch {
            actionError = .validation("Couldn't save the message on this device.")
            return
        }
        draft = ""
        attachments = []
        await refreshPending(app)
        await flush(app)
    }

    /// Sends text without touching the composer (used by Reply from a notification).
    func sendText(_ text: String, _ app: AppModel) async {
        let body = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !body.isEmpty, let outbox = app.outbox else { return }
        _ = try? await outbox.enqueue(body: body, domain: "personal", conversationId: conversationId, attachmentIds: [])
        await refreshPending(app)
        await flush(app)
    }

    /// Sends queued turns in order. Each carries its client UUID, so a retry after a lost response
    /// returns the same run instead of starting a second generation.
    func flush(_ app: AppModel) async {
        guard let api = app.api, let outbox = app.outbox else { return }
        for entry in pending where entry.state != .failed {
            await outbox.markSending(entry.id)
            do {
                let turn = TurnRequest(conversationId: entry.conversationId ?? conversationId, clientEventId: entry.id,
                                       text: entry.body, attachmentIds: entry.attachmentIds ?? [])
                let receipt = try await api.submitTurn(turn)
                if conversationId == nil && !isThread { conversationId = receipt.conversationId }
                await outbox.remove(entry.id)
                app.markOnline()
                actionError = nil
                await load(app)
                follow(runId: receipt.runId, assistantId: receipt.assistantMessageId, app)
            } catch let e as DellaError {
                switch e {
                case .offline:
                    await outbox.markFailed(entry.id, error: e.userMessage)
                    app.report(e)
                case .providerNotConfigured, .budgetExhausted, .busy, .validation, .rateLimited, .notFound, .conflict:
                    // Not retryable automatically: keep the draft visible as failed for the owner.
                    for _ in 0..<FileMessageOutbox.maxAttemptsBeforeFailed { await outbox.markFailed(entry.id, error: e.userMessage) }
                    actionError = e
                default:
                    await outbox.markFailed(entry.id, error: e.userMessage)
                    app.report(e)
                }
                await refreshPending(app)
                return
            } catch {
                await outbox.markFailed(entry.id, error: "Unexpected error")
                return
            }
        }
        await refreshPending(app)
    }

    func discardFailed(_ entry: OutboxEntry, _ app: AppModel) async {
        await app.outbox?.remove(entry.id)
        if draft.isEmpty { draft = entry.body }
        await refreshPending(app)
    }

    func retrySend(_ entry: OutboxEntry, _ app: AppModel) async {
        // Same client UUID: the server returns the existing run if it was already accepted.
        guard let outbox = app.outbox else { return }
        await outbox.remove(entry.id)
        _ = try? await outbox.enqueue(body: entry.body, domain: entry.domain, conversationId: entry.conversationId ?? conversationId,
                                      attachmentIds: entry.attachmentIds ?? [])
        await refreshPending(app)
        await flush(app)
    }

    // MARK: streaming

    func follow(runId: String, assistantId: String, _ app: AppModel) {
        guard let api = app.api else { return }
        followers[assistantId]?.cancel()
        let start = live[assistantId] ?? RunTranscript()
        followers[assistantId] = Task { [weak self] in
            for await t in RunFollower(api: api).follow(runId: runId, from: start) {
                guard let self else { return }
                // Throttle UI updates (~12/s); always apply terminal states.
                let now = Date()
                if !t.isTerminal, let last = self.lastUIUpdate[assistantId], now.timeIntervalSince(last) < 0.08 { continue }
                self.lastUIUpdate[assistantId] = now
                self.live[assistantId] = t
            }
            guard let self else { return }
            self.followers[assistantId] = nil
            await self.reloadQuietly(app)
        }
    }

    func reloadQuietly(_ app: AppModel) async {
        guard let api = app.api, let page = try? await page(api) else { return }
        // Keep older pages the owner already scrolled back to.
        let firstNew = page.first?.seq ?? Int.max
        messages = messages.filter { $0.seq < firstNew } + page
        for m in page where !m.isGenerating { live[m.id] = nil }
        if isThread { app.thread.ingest(page, app) }
        resumeGenerating(app)
    }

    func stop(_ app: AppModel) async {
        guard let api = app.api, let run = activeRun else { return }
        do { try await api.cancelRun(id: run.runId) } catch let e as DellaError { actionError = e } catch {}
    }

    /// Explicit owner action: asks again as a new turn (a new, separately-billed generation).
    func retry(assistant: MessageDTO, _ app: AppModel) async {
        guard let user = messages.first(where: { $0.id == assistant.replyToId }) else { return }
        draft = user.body == "(attachment)" ? "" : user.body
        attachments = (user.attachments ?? []).map {
            AttachmentDraft(kind: $0.kind ?? "text", filename: $0.filename ?? "attachment", data: Data(), state: .uploaded, artifact: $0)
        }
        await send(app)
    }

    // MARK: attachments

    func attach(kind: String, filename: String, data: Data, _ app: AppModel, artifact: ArtifactDTO? = nil) {
        var d = AttachmentDraft(kind: kind, filename: filename, data: data)
        if let artifact { d.state = .uploaded; d.artifact = artifact }
        attachments.append(d)
        if artifact == nil { upload(d.id, app) }
    }

    func upload(_ id: UUID, _ app: AppModel) {
        guard let api = app.api, let i = attachments.firstIndex(where: { $0.id == id }) else { return }
        attachments[i].state = .uploading(0)
        let d = attachments[i]
        Task {
            do {
                let art = try await api.uploadArtifact(data: d.data, filename: d.filename, idempotencyKey: "upload:\(d.id.uuidString)") { p in
                    Task { @MainActor in
                        if let j = self.attachments.firstIndex(where: { $0.id == id }), case .uploading = self.attachments[j].state {
                            self.attachments[j].state = .uploading(p)
                        }
                    }
                }
                if let j = attachments.firstIndex(where: { $0.id == id }) {
                    attachments[j].artifact = art
                    attachments[j].state = .uploaded
                }
            } catch let e as DellaError {
                if let j = attachments.firstIndex(where: { $0.id == id }) { attachments[j].state = .failed(e.userMessage) }
            } catch {
                if let j = attachments.firstIndex(where: { $0.id == id }) { attachments[j].state = .failed("Upload failed") }
            }
        }
    }

    func remove(_ d: AttachmentDraft, _ app: AppModel) {
        attachments.removeAll { $0.id == d.id }
        // Unsent uploads are deleted on the server so they don't linger.
        if let art = d.artifact, let api = app.api { Task { try? await api.deleteArtifact(id: art.id) } }
    }

    func confirm(_ m: MessageDTO, _ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            let r = try await api.confirmProposal(messageId: m.id)
            await reloadQuietly(app)
            await app.reminders.afterProposalConfirmed(messageId: m.id, task: r.task)
        } catch let e as DellaError { actionError = e } catch {}
    }

    // MARK: pins, tapbacks

    var pinned: [MessageDTO] = []
    /// One-line outcome of a tapback that did something (e.g. "Marked “X” done.").
    var notice: String?

    func loadPinned(_ app: AppModel) async {
        guard let api = app.api, isThread else { return }
        if let p = try? await api.threadPinned() { pinned = p }
    }

    private func replace(_ m: MessageDTO) {
        if let i = messages.firstIndex(where: { $0.id == m.id }) { messages[i] = m }
    }

    func togglePin(_ m: MessageDTO, _ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            let updated = try await api.pin(messageId: m.id, pinned: !(m.pinned ?? false))
            replace(updated)
            await loadPinned(app)
        } catch let e as DellaError { actionError = e } catch {}
    }

    func react(_ m: MessageDTO, _ reaction: String?, _ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            let r = try await api.react(messageId: m.id, reaction: reaction)
            replace(r.message)
            switch r.effect?.kind {
            case "proposal_confirmed":
                await reloadQuietly(app)
                await app.reminders.afterProposalConfirmed(messageId: m.id, task: r.effect?.task)
                notice = "Confirmed with 👍."
            case "task_completed":
                notice = "Marked “\(r.effect?.task?.title ?? "task")” done."
                await app.reminders.sync(reason: "tapback_complete")
            default: break
            }
        } catch let e as DellaError { actionError = e } catch {}
    }

    func dismiss(_ m: MessageDTO, _ app: AppModel) async {
        guard let api = app.api else { return }
        do { try await api.dismissProposal(messageId: m.id); await reloadQuietly(app) } catch let e as DellaError { actionError = e } catch {}
    }
}

/* iMessage-style views live in ThreadView.swift */

func copyToPasteboard(_ s: String) {
    #if os(iOS)
    UIPasteboard.general.string = s
    #else
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(s, forType: .string)
    #endif
}
