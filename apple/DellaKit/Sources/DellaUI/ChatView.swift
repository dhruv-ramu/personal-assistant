import DellaCore
import SwiftUI

/// A chat row: either a server message or a locally-pending outbox entry.
struct ChatRow: Identifiable, Equatable {
    enum Delivery: Equatable { case sent, pending, failed(String) }
    let id: String
    let role: String
    let body: String
    let createdAt: String?
    let delivery: Delivery
    let message: MessageDTO?
    let outboxId: UUID?
}

@MainActor @Observable
final class ChatViewModel {
    var rows: [ChatRow] = []
    var draft = ""
    var loadError: DellaError?
    var actionError: DellaError?
    var isLoading = false
    var laterFeature: LaterFeature?
    private var server: [MessageDTO] = []
    private var lastSeq: Int?

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        isLoading = server.isEmpty
        defer { isLoading = false }
        do {
            let new = try await api.messages(afterSeq: lastSeq)
            server.append(contentsOf: new)
            lastSeq = server.last?.seq ?? lastSeq
            loadError = nil
            app.markOnline()
        } catch let e as DellaError {
            app.report(e)
            loadError = e
        } catch { loadError = .decoding }
        await rebuild(app)
    }

    func send(_ app: AppModel) async {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, let outbox = app.outbox else {
            if app.outbox == nil { actionError = .validation("Demo data is read-only.") }
            return
        }
        draft = ""
        do { _ = try await outbox.enqueue(body: text, domain: "personal") } catch {
            actionError = .validation("Couldn't save the message on this device.")
            draft = text
            return
        }
        await rebuild(app)
        await flush(app)
    }

    /// Sends queued messages in order; stops at the first failure to preserve ordering.
    func flush(_ app: AppModel) async {
        guard let api = app.api, let outbox = app.outbox else { return }
        for entry in await outbox.pending() where entry.state != .failed {
            await outbox.markSending(entry.id)
            do {
                _ = try await api.sendMessage(clientMessageId: entry.id, body: entry.body, domain: entry.domain)
                await outbox.remove(entry.id)
                app.markOnline()
            } catch let e as DellaError {
                await outbox.markFailed(entry.id, error: e.userMessage)
                app.report(e)
                break
            } catch {
                await outbox.markFailed(entry.id, error: "Unexpected error")
                break
            }
        }
        await load(app)
        // The mock model replies asynchronously via the worker; poll briefly for the reply.
        for _ in 0..<4 where rows.last?.role == "user" {
            try? await Task.sleep(for: .seconds(1.5))
            await load(app)
        }
    }

    func retry(_ id: UUID, _ app: AppModel) async {
        await flush(app)
    }

    func confirm(_ message: MessageDTO, _ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            _ = try await api.confirmProposal(messageId: message.id)
            server = []; lastSeq = nil
            await load(app)
        } catch let e as DellaError { actionError = e; app.report(e) } catch { actionError = .decoding }
    }

    func dismiss(_ message: MessageDTO, _ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            try await api.dismissProposal(messageId: message.id)
            server = []; lastSeq = nil
            await load(app)
        } catch let e as DellaError { actionError = e } catch { actionError = .decoding }
    }

    private func rebuild(_ app: AppModel) async {
        let sentIds = Set(server.compactMap(\.clientMessageId).map { $0.lowercased() })
        var out = server.map {
            ChatRow(id: $0.id, role: $0.role, body: $0.body, createdAt: $0.createdAt, delivery: .sent, message: $0, outboxId: nil)
        }
        for e in await app.outbox?.pending() ?? [] where !sentIds.contains(e.id.uuidString.lowercased()) {
            let delivery: ChatRow.Delivery = e.state == .failed ? .failed(e.lastError ?? "Not sent") : .pending
            out.append(ChatRow(id: e.id.uuidString, role: "user", body: e.body, createdAt: nil, delivery: delivery,
                               message: nil, outboxId: e.id))
        }
        rows = out
    }
}

struct ChatView: View {
    @Environment(AppModel.self) private var app
    @State private var model = ChatViewModel()
    @FocusState private var composerFocused: Bool

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                if let e = model.actionError {
                    ErrorBanner(e.userMessage).padding(.horizontal).onTapGesture { model.actionError = nil }
                }
                messages
                Divider()
                composer
            }
            .navigationTitle("Della")
            .inlineNavigationTitle()
            .task { await model.load(app); await model.flush(app) }
            .sheet(item: $model.laterFeature) { f in FeatureLaterSheet(feature: f.id, gate: f.gate, detail: f.detail) }
        }
    }

    @ViewBuilder private var messages: some View {
        if model.isLoading {
            LoadingSkeleton(rows: 4).padding()
            Spacer()
        } else if model.rows.isEmpty, let e = model.loadError {
            ErrorBanner(e.userMessage) { Task { await model.load(app) } }.padding()
            Spacer()
        } else if model.rows.isEmpty {
            EmptyState("Start a conversation",
                       message: "Try “Remind me to submit the draft tomorrow at 6 PM.” Replies come from a development mock model for now.",
                       systemImage: "bubble.left.and.bubble.right")
        } else {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: Theme.Space.m) {
                        ForEach(model.rows) { row in
                            MessageBubble(row: row,
                                          onConfirm: { m in Task { await model.confirm(m, app) } },
                                          onDismiss: { m in Task { await model.dismiss(m, app) } },
                                          onRetry: { id in Task { await model.retry(id, app) } })
                                .id(row.id)
                        }
                    }
                    .padding()
                }
                .refreshable { await model.load(app) }
                .scrollDismissesKeyboard(.interactively)
                .onChange(of: model.rows.count) { if let last = model.rows.last { proxy.scrollTo(last.id, anchor: .bottom) } }
            }
        }
    }

    /// Sending closes the keyboard so the reply and any proposal card are fully visible.
    private func send() {
        composerFocused = false
        Task { await model.send(app) }
    }

    private var composer: some View {
        HStack(alignment: .bottom, spacing: Theme.Space.s) {
            Button { model.laterFeature = .photo } label: { Image(systemName: "plus.circle").font(.title2) }
                .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                .accessibilityLabel("Attach. Available in Gate B")
            TextField("Message Della…", text: $model.draft, axis: .vertical)
                .lineLimit(1...5)
                .focused($composerFocused)
                .accessibilityIdentifier("composer")
                .textFieldStyle(.roundedBorder)
                .onSubmit { send() }
            Button { model.laterFeature = .voice } label: { Image(systemName: "mic").font(.title3) }
                .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                .accessibilityLabel("Voice note. Available in Gate B")
            Button(action: send) { Image(systemName: "arrow.up.circle.fill").font(.title2) }
                .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                .disabled(model.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                .accessibilityLabel("Send")
        }
        .padding(.horizontal, Theme.Space.s)
        .padding(.vertical, Theme.Space.xs)
    }
}

struct MessageBubble: View {
    let row: ChatRow
    let onConfirm: (MessageDTO) -> Void
    let onDismiss: (MessageDTO) -> Void
    let onRetry: (UUID) -> Void

    private var isUser: Bool { row.role == "user" }

    public var body: some View {
        HStack {
            if isUser { Spacer(minLength: 48) }
            VStack(alignment: isUser ? .trailing : .leading, spacing: Theme.Space.xs) {
                Text(row.body)
                    .textSelection(.enabled)
                    .padding(Theme.Space.m)
                    .background(isUser ? Theme.accent.opacity(0.18) : Theme.cardBackground,
                                in: RoundedRectangle(cornerRadius: Theme.cornerRadius, style: .continuous))
                    .contextMenu { Button("Copy") { copy(row.body) } }
                if let m = row.message, let p = m.proposal {
                    ActionProposalCard(proposal: p, state: m.proposalState,
                                       onConfirm: { onConfirm(m) }, onDismiss: { onDismiss(m) })
                }
                status
            }
            if !isUser { Spacer(minLength: 48) }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(isUser ? "You" : "Della")
    }

    @ViewBuilder private var status: some View {
        switch row.delivery {
        case .sent:
            if let ts = row.createdAt, let d = DellaDates.parseInstant(ts) {
                HStack(spacing: Theme.Space.xs) {
                    if row.message?.isMock == true { Text("Mock model") }
                    Text(d.formatted(date: .omitted, time: .shortened))
                }
                .font(.caption2).foregroundStyle(.secondary)
            }
        case .pending:
            Label("Pending sync", systemImage: "clock").font(.caption2).foregroundStyle(.secondary)
        case .failed(let reason):
            HStack {
                Label("Not sent", systemImage: "exclamationmark.circle").foregroundStyle(Theme.danger)
                if let id = row.outboxId { Button("Retry") { onRetry(id) } }
            }
            .font(.caption)
            .accessibilityHint(reason)
        }
    }

    private func copy(_ s: String) {
        #if os(iOS)
        UIPasteboard.general.string = s
        #else
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(s, forType: .string)
        #endif
    }
}

public struct ActionProposalCard: View {
    @Environment(AppModel.self) private var app
    let proposal: ProposalDTO
    let state: String?
    var messageId: String? = nil
    let onConfirm: () -> Void
    let onDismiss: () -> Void
    @State private var preview: ReminderPreviewDTO?

    public var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            Label(kindLabel.0, systemImage: kindLabel.1)
                .font(.caption.bold()).foregroundStyle(Theme.accent)
            if let title = proposal.title ?? proposal.taskTitle { Text(title).font(.headline) }
            if proposal.type == "task_proposal" { taskDetails }
            if isUpdate { updateDetails }
            if let s = proposal.subject, let o = proposal.object { Text("\(s) — \(o)").font(.subheadline) }
            switch state {
            case "proposed":
                HStack {
                    Button(confirmTitle, action: onConfirm)
                        .buttonStyle(.borderedProminent).tint(Theme.accent)
                        .accessibilityIdentifier("confirm:\(proposal.title ?? proposal.taskTitle ?? proposal.subject ?? "")")
                    Button("Cancel", action: onDismiss).buttonStyle(.bordered)
                }
                .frame(minHeight: Theme.minTapTarget)
                if proposal.type == "task_proposal" {
                    Text("Want different details? Cancel and add it in Tasks.").font(.caption2).foregroundStyle(.secondary)
                }
            case "confirmed":
                Label(messageId.flatMap { app.reminders.proposalOutcomes[$0] } ?? "Saved", systemImage: "checkmark.circle.fill")
                    .foregroundStyle(Theme.accent).font(.subheadline)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("proposal.outcome")
            case "dismissed":
                Text("Dismissed").foregroundStyle(.secondary).font(.subheadline)
            default:
                EmptyView()
            }
        }
        .card()
        .overlay(RoundedRectangle(cornerRadius: Theme.cornerRadius).strokeBorder(Theme.accent.opacity(0.4)))
        .task(id: state) {
            guard state == "proposed", proposal.type == "task_proposal", let due = proposal.due, let api = app.api else { return }
            preview = try? await api.previewReminders(ReminderPreviewRequest(due: due, priority: proposal.priority ?? 2,
                                                                             reminderPolicy: proposal.reminderPolicy))
        }
    }

    private var isUpdate: Bool { proposal.type == "task_update_proposal" }

    private var kindLabel: (String, String) {
        switch proposal.type {
        case "task_proposal": ("Task proposal", "checklist")
        case "task_update_proposal": ("Change to a task", "pencil.and.list.clipboard")
        default: ("Memory proposal", "brain")
        }
    }

    private var confirmTitle: String {
        switch proposal.type {
        case "task_proposal": "Create task"
        case "task_update_proposal": proposal.changes?.markDone == true ? "Mark done" : "Update task"
        default: "Save"
        }
    }

    /// Before → after for each proposed change, so nothing changes without the owner seeing it.
    @ViewBuilder private var updateDetails: some View {
        if let c = proposal.changes {
            VStack(alignment: .leading, spacing: 4) {
                if c.markDone == true { Text("Mark as done").font(.subheadline) }
                if let t = c.title { change("Title", from: proposal.taskTitle, to: t) }
                if let d = c.due {
                    change("Due", from: proposal.before?["due"],
                           to: DellaDates.fullDueLabel(d, homeTimeZone: app.homeTimeZone) ?? "No date")
                }
                if let p = c.priority { change("Priority", from: proposal.before?["priority"].flatMap(Int.init).map(Self.priority), to: Self.priority(p)) }
                if let r = c.repeat {
                    change("Repeats", from: proposal.before?["repeat"].map(Self.repeatLabel),
                           to: r == "none" ? "Doesn't repeat" : Self.repeatLabel(r) + ((c.repeatInterval ?? 1) > 1 ? " (every \(c.repeatInterval ?? 1))" : ""))
                }
            }
            .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func change(_ label: String, from: String?, to: String) -> some View {
        (Text("\(label): ").bold() + Text(to) + Text(from.map { "  (was \($0))" } ?? "").foregroundColor(.secondary))
            .font(.subheadline)
    }

    static func priority(_ p: Int) -> String { ["Lowest", "Low", "Normal", "High", "Urgent"][max(0, min(4, p))] }
    static func repeatLabel(_ r: String) -> String {
        ["daily": "Daily", "weekly": "Weekly", "monthly": "Monthly", "none": "Doesn't repeat"][r] ?? r
    }

    @ViewBuilder private var taskDetails: some View {
        if let due = proposal.due, let label = DellaDates.fullDueLabel(due, homeTimeZone: app.homeTimeZone) {
            Text("Due: \(label)").font(.subheadline).fixedSize(horizontal: false, vertical: true)
            if let tz = due.timezone {
                // "America/Los_Angeles" is one unbreakable word; let it wrap at large text sizes.
                Text(tz.replacingOccurrences(of: "_", with: " ").replacingOccurrences(of: "/", with: "/\u{200B}"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    .accessibilityLabel(tz.replacingOccurrences(of: "_", with: " "))
            }
        } else {
            Text("No due date").font(.subheadline)
        }
        if let src = proposal.dueSourceText {
            Text("From “\(src)”").font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        if let p = preview, state == "proposed" {
            Text(p.reminders.isEmpty ? "Reminder: none scheduled"
                 : "Reminder: " + p.reminders.map { DellaDates.reminderLabel($0.fireAt, in: app.homeTimeZone) }.joined(separator: ", "))
                .font(.caption)
        }
    }
}

struct Chat_Previews: PreviewProvider {
    static var previews: some View {
        ChatView().environment(AppModel.demo())
    }
}
