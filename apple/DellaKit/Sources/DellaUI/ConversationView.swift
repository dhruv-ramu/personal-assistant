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

    init(conversationId: String?) { self.conversationId = conversationId }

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
        guard let id = conversationId else { return }
        isLoading = messages.isEmpty
        defer { isLoading = false }
        do {
            let page = try await api.conversationMessages(id: id)
            messages = page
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
        guard let api = app.api, let id = conversationId, hasOlder, let first = messages.first else { return }
        do {
            let older = try await api.conversationMessages(id: id, beforeSeq: first.seq)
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
                if conversationId == nil { conversationId = receipt.conversationId }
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

    private func reloadQuietly(_ app: AppModel) async {
        guard let api = app.api, let id = conversationId, let page = try? await api.conversationMessages(id: id) else { return }
        messages = page
        for m in page where !m.isGenerating { live[m.id] = nil }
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

    func dismiss(_ m: MessageDTO, _ app: AppModel) async {
        guard let api = app.api else { return }
        do { try await api.dismissProposal(messageId: m.id); await reloadQuietly(app) } catch let e as DellaError { actionError = e } catch {}
    }
}

struct ConversationView: View {
    @Environment(AppModel.self) private var app
    @State private var model: ConversationModel
    @State private var showPhotos = false
    @State private var photoItems: [PhotosPickerItem] = []
    @State private var showFiles = false
    @State private var showCamera = false
    @State private var showRecorder = false
    @State private var isAtBottom = true
    @FocusState private var composerFocused: Bool

    init(conversationId: String?) { _model = State(initialValue: ConversationModel(conversationId: conversationId)) }

    var body: some View {
        VStack(spacing: 0) {
            if let e = model.actionError {
                ErrorBanner(e.userMessage).padding(.horizontal).onTapGesture { model.actionError = nil }
            }
            messages
            statusBar
            if !model.attachments.isEmpty {
                AttachmentTray(drafts: model.attachments, onRemove: { model.remove($0, app) }, onRetry: { model.upload($0.id, app) })
                    .padding(.vertical, Theme.Space.xs)
            }
            Divider()
            composer
        }
        .navigationTitle("Della")
        .inlineNavigationTitle()
        .task { await model.load(app); await model.flush(app) }
        .photosPicker(isPresented: $showPhotos, selection: $photoItems, maxSelectionCount: 4, matching: .images)
        .onChange(of: photoItems) { Task { await importPhotos() } }
        .fileImporter(isPresented: $showFiles, allowedContentTypes: [.pdf, .plainText, .mpeg4Audio, .wav],
                      allowsMultipleSelection: false) { result in importFile(result) }
        #if os(iOS)
        .fullScreenCover(isPresented: $showCamera) {
            CameraPicker { raw in
                if let jpeg = MediaPrep.jpeg(from: raw) { model.attach(kind: "image", filename: "camera.jpg", data: jpeg, app) }
            }
            .ignoresSafeArea()
        }
        .sheet(isPresented: $showRecorder) {
            VoiceRecorderSheet(onSend: { data, art in
                model.attach(kind: "audio", filename: "voice-note.m4a", data: data, app, artifact: art)
            }, onUseText: { text in model.draft = model.draft.isEmpty ? text : model.draft + " " + text })
        }
        #endif
    }

    // MARK: messages

    @ViewBuilder private var messages: some View {
        if model.isLoading {
            LoadingSkeleton(rows: 4).padding()
            Spacer()
        } else if model.rows.isEmpty, let e = model.loadError {
            ErrorBanner(e.userMessage) { Task { await model.load(app) } }.padding()
            Spacer()
        } else if model.rows.isEmpty {
            EmptyState("New chat", message: emptyMessage, systemImage: "bubble.left.and.bubble.right")
        } else {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: Theme.Space.m) {
                        if model.hasOlder && model.conversationId != nil {
                            Button("Load earlier messages") { Task { await model.loadOlder(app) } }.font(.caption)
                        }
                        ForEach(model.rows) { row in rowView(row).id(row.id) }
                    }
                    .padding()
                }
                .defaultScrollAnchor(.bottom)
                .scrollDismissesKeyboard(.interactively)
                .onScrollGeometryChange(for: Bool.self) { geo in
                    geo.contentOffset.y + geo.containerSize.height >= geo.contentSize.height - 80
                } action: { _, atBottom in isAtBottom = atBottom }
                .onChange(of: model.rows.count) { scrollIfFollowing(proxy) }
                .onChange(of: model.live) { scrollIfFollowing(proxy) }
                .refreshable { await model.load(app) }
            }
        }
    }

    private var emptyMessage: String {
        if model.aiStatus?.lanes["balanced"]?.isMock == true {
            return "Replies come from a development mock model until an AI provider is configured on your server."
        }
        return "Ask anything, or attach a photo, PDF or voice note."
    }

    /// Follow new output only if the owner is already at the bottom; never yank them away from history.
    private func scrollIfFollowing(_ proxy: ScrollViewProxy) {
        guard isAtBottom, let last = model.rows.last else { return }
        proxy.scrollTo(last.id, anchor: .bottom)
    }

    @ViewBuilder private func rowView(_ row: ConversationRow) -> some View {
        switch row.kind {
        case .local(let e):
            HStack {
                Spacer(minLength: 48)
                VStack(alignment: .trailing, spacing: Theme.Space.xs) {
                    Text(e.body).padding(Theme.Space.m)
                        .background(Theme.accent.opacity(0.18), in: RoundedRectangle(cornerRadius: Theme.cornerRadius, style: .continuous))
                    if e.state == .failed {
                        HStack {
                            Label(e.lastError ?? "Not sent", systemImage: "exclamationmark.circle").foregroundStyle(Theme.danger)
                            Button("Retry") { Task { await model.retrySend(e, app) } }
                            Button("Edit") { Task { await model.discardFailed(e, app) } }
                        }.font(.caption)
                    } else {
                        Label("Waiting to send", systemImage: "clock").font(.caption2).foregroundStyle(.secondary)
                    }
                }
            }
        case .server(let m):
            ChatMessageBubble(message: m, live: model.live[m.id],
                              onConfirm: { Task { await model.confirm(m, app) } },
                              onDismiss: { Task { await model.dismiss(m, app) } },
                              onRetry: { Task { await model.retry(assistant: m, app) } })
        }
    }

    // MARK: status + composer

    @ViewBuilder private var statusBar: some View {
        HStack(spacing: Theme.Space.s) {
            if app.isOffline {
                Label("Offline", systemImage: "wifi.slash")
            } else if let lane = model.aiStatus?.lanes["balanced"] {
                if lane.ready {
                    Label(lane.isMock == true ? "Mock model" : (lane.model ?? "AI"), systemImage: "circle.fill")
                        .foregroundStyle(lane.isMock == true ? .orange : .green)
                } else {
                    Label("AI provider not configured", systemImage: "exclamationmark.triangle")
                        .foregroundStyle(Theme.warning)
                }
            }
            Spacer()
            if model.attachments.contains(where: { if case .uploading = $0.state { true } else { false } }) {
                Text("Uploading…")
            }
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .padding(.horizontal)
        .padding(.top, Theme.Space.xs)
    }

    private var composer: some View {
        HStack(alignment: .bottom, spacing: Theme.Space.s) {
            Menu {
                #if os(iOS)
                Button { Task { await openCamera() } } label: { Label("Take Photo", systemImage: "camera") }
                #endif
                Button { showPhotos = true } label: { Label("Photo Library", systemImage: "photo.on.rectangle") }
                Button { showFiles = true } label: { Label("Choose File", systemImage: "doc") }
                #if os(iOS)
                Button { showRecorder = true } label: { Label("Record Voice Note", systemImage: "mic") }
                #endif
            } label: { Image(systemName: "plus.circle").font(.title2) }
                .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                .disabled(model.attachments.count >= 4)
                .accessibilityLabel("Attach a photo, file or voice note")
            TextField("Message Della…", text: $model.draft, axis: .vertical)
                .lineLimit(1...6)
                .focused($composerFocused)
                .textFieldStyle(.roundedBorder)
                .accessibilityIdentifier("composer")
            #if os(iOS)
            Button { showRecorder = true } label: { Image(systemName: "mic").font(.title3) }
                .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                .accessibilityLabel("Record a voice note")
            #endif
            if model.activeRun != nil {
                Button { Task { await model.stop(app) } } label: { Image(systemName: "stop.circle.fill").font(.title2) }
                    .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                    .accessibilityLabel("Stop generating")
                    .accessibilityIdentifier("stop")
            } else {
                Button {
                    composerFocused = false
                    Task { await model.send(app) }
                } label: { Image(systemName: "arrow.up.circle.fill").font(.title2) }
                    .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                    .disabled(!model.canSend)
                    .accessibilityLabel("Send")
            }
        }
        .padding(.horizontal, Theme.Space.s)
        .padding(.vertical, Theme.Space.xs)
    }

    // MARK: importing

    #if os(iOS)
    private func openCamera() async {
        switch await CameraAccess.request() {
        case .available: showCamera = true
        case .denied: model.actionError = .validation("Camera access is off for Della. Turn it on in iOS Settings › Della › Camera.")
        case .unavailable: model.actionError = .validation("This device has no camera available (the simulator doesn't).")
        }
    }
    #endif

    private func importPhotos() async {
        let items = photoItems
        photoItems = []
        for (i, item) in items.enumerated() {
            guard let raw = try? await item.loadTransferable(type: Data.self) else {
                model.actionError = .validation("That photo couldn't be read. Try another.")
                continue
            }
            guard let jpeg = MediaPrep.jpeg(from: raw) else {
                model.actionError = .validation("That image format isn't supported.")
                continue
            }
            model.attach(kind: "image", filename: "photo-\(i + 1).jpg", data: jpeg, app)
        }
    }

    private func importFile(_ result: Result<[URL], Error>) {
        guard case .success(let urls) = result, let url = urls.first else { return }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        // Copy the bytes now, while access is granted; the original path is never stored.
        guard let data = try? Data(contentsOf: url) else {
            model.actionError = .validation("That file is no longer available. Re-select it.")
            return
        }
        let type = UTType(filenameExtension: url.pathExtension) ?? .data
        guard let kind = MediaPrep.kind(for: type) else {
            model.actionError = .validation("Della supports PDF, plain text and audio files.")
            return
        }
        model.attach(kind: kind, filename: url.lastPathComponent, data: data, app)
    }
}

/// Message bubble with streaming text, status, sources and attachments.
struct ChatMessageBubble: View {
    let message: MessageDTO
    let live: RunTranscript?
    let onConfirm: () -> Void
    let onDismiss: () -> Void
    let onRetry: () -> Void

    private var isUser: Bool { message.role == "user" }
    private var text: String { live?.text ?? message.body }
    private var state: String { live?.state ?? message.status ?? "completed" }
    private var generating: Bool { ["pending", "processing", "queued", "running", "cancel_requested"].contains(state) }

    var body: some View {
        HStack {
            if isUser { Spacer(minLength: 48) }
            VStack(alignment: isUser ? .trailing : .leading, spacing: Theme.Space.xs) {
                if let atts = message.attachments, !atts.isEmpty {
                    ForEach(atts) { MessageAttachmentView(artifact: $0) }
                }
                if !(isUser && message.body == "(attachment)") {
                    bubbleText
                }
                if let p = message.proposal, !generating {
                    ActionProposalCard(proposal: p, state: message.proposalState, messageId: message.id, onConfirm: onConfirm, onDismiss: onDismiss)
                }
                if !isUser, let sources = message.sources, !sources.isEmpty, !generating {
                    Text("Sources: " + sources.map(\.label).joined(separator: ", "))
                        .font(.caption2).foregroundStyle(.secondary)
                }
                footer
            }
            if !isUser { Spacer(minLength: 48) }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(isUser ? "You" : "Della")
    }

    @ViewBuilder private var bubbleText: some View {
        Group {
            if generating && text.isEmpty {
                HStack(spacing: Theme.Space.s) {
                    ProgressView().controlSize(.small)
                    Text(state == "cancel_requested" ? "Stopping…" : "Della is thinking…").foregroundStyle(.secondary)
                }
                .accessibilityLabel("Della is generating a reply")
            } else {
                Text(text + (generating ? " ▍" : ""))
                    .textSelection(.enabled)
                    .accessibilityLabel(generating ? "Della, still writing: \(text)" : text)
            }
        }
        .padding(Theme.Space.m)
        .background(isUser ? Theme.accent.opacity(0.18) : Theme.cardBackground,
                    in: RoundedRectangle(cornerRadius: Theme.cornerRadius, style: .continuous))
        .contextMenu { Button("Copy") { copyToPasteboard(text) } }
    }

    @ViewBuilder private var footer: some View {
        HStack(spacing: Theme.Space.s) {
            switch state {
            case "interrupted":
                Label(live?.errorMessage ?? "Interrupted", systemImage: "exclamationmark.triangle").foregroundStyle(Theme.warning)
                Button("Retry", action: onRetry)
            case "failed":
                Label(live?.errorMessage ?? "Couldn't answer", systemImage: "xmark.octagon").foregroundStyle(Theme.danger)
                Button("Retry", action: onRetry)
            case "cancelled":
                Label("Stopped", systemImage: "stop.circle").foregroundStyle(.secondary)
            default:
                if !isUser && message.isMock { Text("Mock model") }
                if let d = DellaDates.parseInstant(message.createdAt) { Text(d.formatted(date: .omitted, time: .shortened)) }
            }
        }
        .font(.caption2)
        .foregroundStyle(.secondary)
    }
}

func copyToPasteboard(_ s: String) {
    #if os(iOS)
    UIPasteboard.general.string = s
    #else
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(s, forType: .string)
    #endif
}
