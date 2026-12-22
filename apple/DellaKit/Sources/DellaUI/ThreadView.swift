import DellaCore
import PhotosUI
import SwiftUI
import UniformTypeIdentifiers
#if os(iOS)
import UIKit
#else
import AppKit
#endif

/// The one continuous conversation with Della, styled like Messages: blue bubbles for you, grey
/// for Della, centred timestamps, a typing indicator and a rounded message field.
public struct ThreadView: View {
    @Environment(AppModel.self) private var app
    public init() {}
    public var body: some View { MessagesScreen(model: app.thread.conversation, thread: app.thread) }
}

// MARK: - colours

enum Bubble {
    static let blue = Color(red: 0.04, green: 0.52, blue: 1.0)
    static let gray: Color = {
        #if os(iOS)
        Color(uiColor: UIColor { t in
            t.userInterfaceStyle == .dark ? UIColor(red: 0.15, green: 0.15, blue: 0.16, alpha: 1)
                                          : UIColor(red: 0.91, green: 0.91, blue: 0.92, alpha: 1)
        })
        #else
        Color(nsColor: NSColor(name: nil) { a in
            a.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? NSColor(red: 0.23, green: 0.23, blue: 0.24, alpha: 1)
                                                               : NSColor(red: 0.91, green: 0.91, blue: 0.92, alpha: 1)
        })
        #endif
    }()
    #if os(iOS)
    static let maxWidth: CGFloat = 300
    #else
    static let maxWidth: CGFloat = 520
    #endif

    /// Full width at accessibility text sizes so nothing is clipped.
    static func maxWidth(_ size: DynamicTypeSize) -> CGFloat { size.isAccessibilitySize ? .infinity : maxWidth }
}

/// Della's avatar: the app icon's tick on its teal-to-blue gradient.
struct DellaAvatar: View {
    var size: CGFloat = 32
    var body: some View {
        Circle()
            .fill(LinearGradient(colors: [Color(red: 0.13, green: 0.72, blue: 0.74), Color(red: 0.10, green: 0.36, blue: 0.70)],
                                 startPoint: .topLeading, endPoint: .bottomTrailing))
            .overlay(Image(systemName: "checkmark").font(.system(size: size * 0.42, weight: .bold)).foregroundStyle(.white))
            .frame(width: size, height: size)
            .accessibilityHidden(true)
    }
}

/// Rounded bubble with an optional Messages-style tail at the bottom corner on the sender's side.
struct BubbleShape: Shape {
    var tail: Bool
    var outgoing: Bool

    func path(in r: CGRect) -> Path {
        let radius = min(18, r.height / 2)
        let body = Path(roundedRect: r, cornerRadius: radius, style: .continuous)
        guard tail else { return body }
        let x = r.maxX, y = r.maxY
        var t = Path()
        t.move(to: CGPoint(x: x - 16, y: y))
        t.addQuadCurve(to: CGPoint(x: x + 5, y: y + 0.5), control: CGPoint(x: x - 4, y: y + 0.5))
        t.addQuadCurve(to: CGPoint(x: x - 0.5, y: y - 15), control: CGPoint(x: x - 1, y: y - 4))
        t.closeSubpath()
        if !outgoing { t = t.applying(CGAffineTransform(a: -1, b: 0, c: 0, d: 1, tx: r.minX + r.maxX, ty: 0)) }
        return body.union(t)
    }
}

// MARK: - layout

/// One row as Messages lays it out: a centred time header when there was a gap, bubbles grouped
/// with the tail on the last of a run, and "Delivered" under your latest message.
struct ThreadItem: Identifiable {
    let row: ConversationRow
    let outgoing: Bool
    let date: Date
    var header: Date?
    var tail = true
    var topGap: CGFloat = 10
    var delivered = false
    var id: String { row.id }

    static func layout(_ rows: [ConversationRow]) -> [ThreadItem] {
        var items: [ThreadItem] = rows.map { row in
            switch row.kind {
            case .server(let m):
                ThreadItem(row: row, outgoing: m.role == "user", date: DellaDates.parseInstant(m.createdAt) ?? Date())
            case .local(let e):
                ThreadItem(row: row, outgoing: true, date: e.createdLocallyAt)
            }
        }
        for i in items.indices {
            let prev = i > 0 ? items[i - 1] : nil
            if prev == nil || items[i].date.timeIntervalSince(prev!.date) > 15 * 60 { items[i].header = items[i].date }
            if let prev, items[i].header == nil, prev.outgoing == items[i].outgoing { items[i].topGap = 2 }
            if i + 1 < items.count {
                let next = items[i + 1]
                let sameRun = next.outgoing == items[i].outgoing && next.date.timeIntervalSince(items[i].date) <= 15 * 60
                items[i].tail = !sameRun
            }
        }
        if let last = items.lastIndex(where: { $0.outgoing }), case .server = items[last].row.kind {
            items[last].delivered = true
        }
        return items
    }

    static func headerText(_ d: Date, now: Date = Date()) -> Text {
        let cal = Calendar.current
        let time = d.formatted(date: .omitted, time: .shortened)
        let day: String
        if cal.isDateInToday(d) { day = "Today" }
        else if cal.isDateInYesterday(d) { day = "Yesterday" }
        else if let days = cal.dateComponents([.day], from: cal.startOfDay(for: d), to: cal.startOfDay(for: now)).day, days < 7 {
            day = d.formatted(.dateTime.weekday(.wide))
        } else {
            day = d.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day())
            return Text(day).bold() + Text(" at \(time)")
        }
        return Text(day).bold() + Text(" \(time)")
    }
}

// MARK: - screen

struct MessagesScreen: View {
    @Environment(AppModel.self) private var app
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize
    @Bindable var model: ConversationModel
    let thread: ThreadStore
    @State private var showPhotos = false
    @State private var photoItems: [PhotosPickerItem] = []
    @State private var showFiles = false
    @State private var showCamera = false
    @State private var showRecorder = false
    /// Pinned to the newest message unless the owner scrolls up themselves (like Messages).
    @State private var follow = true
    @State private var pendingCheck: MessageDTO?
    @State private var showSearch = false
    @State private var showPinned = false
    @State private var position = ScrollPosition(edge: .bottom)
    @FocusState private var composerFocused: Bool

    var body: some View {
        VStack(spacing: 0) {
            if let e = model.actionError {
                ErrorBanner(e.userMessage).padding(.horizontal).onTapGesture { model.actionError = nil }
            }
            if let n = model.notice {
                ReminderBanner(message: n) { model.notice = nil }
            }
            if !model.pinned.isEmpty { pinnedStrip }
            #if os(iOS)
            if typeSize.isAccessibilitySize, let s = statusText {
                Text(s).font(.footnote).foregroundStyle(Theme.warning).multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true).padding(.horizontal).padding(.vertical, 4)
                    .accessibilityIdentifier("thread.status")
            }
            #endif
            messages
            if !model.attachments.isEmpty {
                AttachmentTray(drafts: model.attachments, onRemove: { model.remove($0, app) }, onRetry: { model.upload($0.id, app) })
                    .padding(.vertical, Theme.Space.xs)
            }
            composer
        }
        .navigationTitle("Della")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            // The compact avatar header can't grow; at accessibility sizes use the standard title.
            if !typeSize.isAccessibilitySize { ToolbarItem(placement: .principal) { header } }
            ToolbarItem(placement: .topBarTrailing) { searchButton }
        }
        #else
        .navigationSubtitle(statusText ?? "Your assistant")
        .toolbar { ToolbarItem(placement: .primaryAction) { searchButton } }
        #endif
        .task { await model.load(app); await model.flush(app); await model.loadPinned(app) }
        .sheet(isPresented: $showSearch) {
            ThreadSearchSheet { m in showSearch = false; Task { await jump(to: m.id) } }
        }
        .confirmationDialog("Mark this task done?", isPresented: Binding(
            get: { pendingCheck != nil }, set: { if !$0 { pendingCheck = nil } }), titleVisibility: .visible) {
            Button("Mark done") { if let m = pendingCheck { Task { await model.react(m, "check", app) } }; pendingCheck = nil }
            Button("Cancel", role: .cancel) { pendingCheck = nil }
        } message: { Text("Reacting ✅ completes the task this message is about.") }
        .onAppear { thread.isViewing = scenePhase == .active }
        .onDisappear { thread.isViewing = false }
        .onChange(of: scenePhase) { _, phase in thread.isViewing = phase == .active }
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

    /// Honest status: offline, or a development mock model instead of a real one.
    private var statusText: String? {
        if app.isOffline { return "Offline · messages send when you reconnect" }
        if let lane = model.aiStatus?.lanes["balanced"] {
            if !lane.ready { return "AI provider not configured" }
            if lane.isMock == true { return "Mock model" }
        }
        return nil
    }

    #if os(iOS)
    private var header: some View {
        VStack(spacing: 1) {
            DellaAvatar(size: 30)
            Text("Della").font(.caption2.weight(.semibold))
            if let s = statusText { Text(s).font(.caption2).foregroundStyle(Theme.warning) }
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel(statusText.map { "Della, \($0)" } ?? "Della")
    }
    #endif

    private var searchButton: some View {
        Button { showSearch = true } label: { Image(systemName: "magnifyingglass") }
            .accessibilityLabel("Search conversation")
            .keyboardShortcut("f", modifiers: .command)
    }

    /// Pinned messages, like pinned items in Messages: collapsed to one line, tap to expand.
    private var pinnedStrip: some View {
        VStack(alignment: .leading, spacing: 4) {
            Button { withAnimation { showPinned.toggle() } } label: {
                HStack {
                    Label("Pinned (\(model.pinned.count))", systemImage: "pin.fill").font(.footnote.weight(.semibold))
                    Spacer()
                    Image(systemName: showPinned ? "chevron.up" : "chevron.down").font(.caption)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .frame(minHeight: 32)
            if showPinned {
                ForEach(model.pinned) { m in
                    Button { Task { await jump(to: m.id) } } label: {
                        Text(m.body).lineLimit(2).font(.footnote).foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .buttonStyle(.plain)
                    .contextMenu { Button("Unpin") { Task { await model.togglePin(m, app) } } }
                }
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 6)
        .background(.bar)
    }

    /// Scroll to a message, loading older pages if it isn't loaded yet (bounded).
    private func jump(to id: String) async {
        for _ in 0..<20 where !model.messages.contains(where: { $0.id == id }) && model.hasOlder {
            await model.loadOlder(app)
        }
        guard model.messages.contains(where: { $0.id == id }) else { return }
        follow = false
        try? await Task.sleep(nanoseconds: 100_000_000)
        withAnimation { position.scrollTo(id: id, anchor: .center) }
    }

    // MARK: messages

    @ViewBuilder private var messages: some View {
        if model.isLoading {
            LoadingSkeleton(rows: 4).padding()
            Spacer()
        } else if model.rows.isEmpty, let e = model.loadError {
            ErrorBanner(e.userMessage) { Task { await model.load(app) } }.padding()
            Spacer()
        } else {
            let items = ThreadItem.layout(model.rows)
            ScrollView {
                    // Not lazy: pages are 50 messages, and exact heights keep "jump to latest" reliable.
                    VStack(spacing: 0) {
                        if model.hasOlder && !model.rows.isEmpty {
                            Button("Load Earlier Messages") { Task { await model.loadOlder(app) } }
                                .buttonStyle(.borderless).font(.footnote).padding(.vertical, 10)
                        } else {
                            intro
                        }
                        ForEach(items) { item in
                            itemView(item).id(item.id)
                        }
                        Color.clear.frame(height: 10).id(Self.bottomID)
                    }
                }
                .scrollPosition($position)
                .defaultScrollAnchor(.bottom)
                .scrollDismissesKeyboard(.interactively)
                .onScrollGeometryChange(for: ScrollMetrics.self) { g in
                    ScrollMetrics(y: g.contentOffset.y, content: g.contentSize.height, container: g.containerSize.height)
                } action: { old, new in
                    if new.y + new.container >= new.content - 40 {
                        follow = true
                    } else if new.content == old.content && new.container == old.container && new.y < old.y - 24 {
                        follow = false  // the owner scrolled up to read history
                    }
                }
                // Anything that grows the thread: new rows, streaming text, the finished reply.
                .onChange(of: model.rows.count) {
                    if model.rows.suffix(2).contains(where: isOutgoing) { follow = true }
                    if follow { scrollToBottom() }
                }
                .onChange(of: model.live) { if follow { scrollToBottom() } }
                .onChange(of: model.messages) { if follow { scrollToBottom() } }
                .refreshable { await model.load(app) }
        }
    }

    private func isOutgoing(_ row: ConversationRow) -> Bool {
        if case .server(let m) = row.kind { return m.role == "user" }
        return true
    }

    private var intro: some View {
        VStack(spacing: 6) {
            DellaAvatar(size: 64)
            Text("Della").font(.title3.weight(.semibold))
            Text(model.aiStatus?.lanes["balanced"]?.isMock == true
                 ? "Replies come from a development mock model until an AI provider is configured on your server."
                 : "One conversation on your iPhone and Mac. Ask anything, or send a photo, PDF or voice note.")
                .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                .frame(maxWidth: 320)
        }
        .padding(.top, 28).padding(.bottom, 12)
    }

    static let bottomID = "thread.bottom"
    struct ScrollMetrics: Equatable { var y: CGFloat; var content: CGFloat; var container: CGFloat }

    private func scrollToBottom() {
        // Twice: once right after layout, once after late growth (proposal cards, attachments).
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 50_000_000)
            withAnimation(.easeOut(duration: 0.15)) { position.scrollTo(edge: .bottom) }
            try? await Task.sleep(nanoseconds: 300_000_000)
            if follow { position.scrollTo(edge: .bottom) }
        }
    }

    @ViewBuilder private func itemView(_ item: ThreadItem) -> some View {
        VStack(spacing: 0) {
            if let h = item.header {
                ThreadItem.headerText(h)
                    .font(.caption2).foregroundStyle(.secondary)
                    .padding(.top, 14).padding(.bottom, 6)
                    .frame(maxWidth: .infinity)
            }
            switch item.row.kind {
            case .local(let e): localRow(e, item)
            case .server(let m):
                MessageRow(message: m, live: model.live[m.id], tail: item.tail, delivered: item.delivered,
                           onConfirm: { Task { await model.confirm(m, app) } },
                           onDismiss: { Task { await model.dismiss(m, app) } },
                           onRetry: { Task { await model.retry(assistant: m, app) } },
                           onReact: { r in
                               if r == "check", m.refTaskId != nil { pendingCheck = m }  // confirm first
                               else { Task { await model.react(m, r, app) } }
                           },
                           onPin: { Task { await model.togglePin(m, app) } })
            }
        }
        .padding(.top, item.header == nil ? item.topGap : 0)
    }

    private func localRow(_ e: OutboxEntry, _ item: ThreadItem) -> some View {
        HStack(alignment: .center, spacing: 6) {
            Spacer(minLength: 60)
            VStack(alignment: .trailing, spacing: 3) {
                Text(e.body)
                    .foregroundStyle(.white)
                    .padding(.horizontal, 12).padding(.vertical, 7)
                    .background(BubbleShape(tail: item.tail, outgoing: true).fill(Bubble.blue.opacity(e.state == .failed ? 0.55 : 0.75)))
                if e.state == .failed {
                    HStack(spacing: 8) {
                        Text("Not Delivered").foregroundStyle(Theme.danger)
                        Button("Try Again") { Task { await model.retrySend(e, app) } }
                        Button("Edit") { Task { await model.discardFailed(e, app) } }
                    }
                    .font(.caption2).buttonStyle(.borderless)
                } else {
                    Text("Sending…").font(.caption2).foregroundStyle(.secondary)
                }
            }
            .frame(maxWidth: Bubble.maxWidth(typeSize), alignment: .trailing)
            if e.state == .failed {
                Image(systemName: "exclamationmark.circle.fill").foregroundStyle(Theme.danger).accessibilityLabel("Not delivered")
            }
        }
        .padding(.horizontal, 14)
    }

    // MARK: composer

    private var composer: some View {
        HStack(alignment: .bottom, spacing: 8) {
            Menu {
                #if os(iOS)
                Button { Task { await openCamera() } } label: { Label("Camera", systemImage: "camera") }
                #endif
                Button { showPhotos = true } label: { Label("Photos", systemImage: "photo.on.rectangle") }
                Button { showFiles = true } label: { Label("File", systemImage: "doc") }
                #if os(iOS)
                Button { showRecorder = true } label: { Label("Voice Note", systemImage: "waveform") }
                #endif
            } label: {
                Image(systemName: "plus")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(.secondary)
                    .frame(width: 32, height: 32)
                    .background(Circle().fill(Bubble.gray))
                    .frame(minWidth: tap, minHeight: tap)
                    .contentShape(Rectangle())
            }
            .menuIndicator(.hidden)
            #if os(macOS)
            .menuStyle(.borderlessButton)
            .fixedSize()
            #endif
            .frame(minWidth: tap, minHeight: tap)
            .disabled(model.attachments.count >= 4)
            .accessibilityLabel("Attach a photo, file or voice note")

            HStack(alignment: .bottom, spacing: 2) {
                TextField("Message", text: $model.draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .lineLimit(1...8)
                    .focused($composerFocused)
                    .padding(.leading, 14).padding(.vertical, 9)
                    .accessibilityIdentifier("composer")
                    #if os(macOS)
                    .onSubmit { send() }
                    #endif
                trailingButton
            }
            .padding(.trailing, 3)
            .background(RoundedRectangle(cornerRadius: 19, style: .continuous).fill(.background))
            .overlay(RoundedRectangle(cornerRadius: 19, style: .continuous).stroke(Color.secondary.opacity(0.35), lineWidth: 1))
        }
        .padding(.horizontal, 10).padding(.vertical, 8)
        .background(.bar)
    }

    private var tap: CGFloat {
        #if os(iOS)
        Theme.minTapTarget
        #else
        30
        #endif
    }

    @ViewBuilder private var trailingButton: some View {
        if model.activeRun != nil {
            Button { Task { await model.stop(app) } } label: {
                Image(systemName: "stop.circle.fill").font(.system(size: 26)).foregroundStyle(Bubble.blue)
                    .frame(minWidth: tap, minHeight: tap).contentShape(Rectangle())
            }
            .buttonStyle(.borderless)
            .frame(minWidth: tap, minHeight: tap)
            .accessibilityLabel("Stop generating")
            .accessibilityIdentifier("stop")
        } else if model.canSend || model.draft.isEmpty == false {
            Button { send() } label: {
                Image(systemName: "arrow.up.circle.fill").font(.system(size: 26))
                    .foregroundStyle(model.canSend ? Bubble.blue : Color.secondary)
                    .frame(minWidth: tap, minHeight: tap).contentShape(Rectangle())
            }
            .buttonStyle(.borderless)
            .frame(minWidth: tap, minHeight: tap)
            .disabled(!model.canSend)
            .accessibilityLabel("Send")
            .keyboardShortcut(.return, modifiers: .command)
        } else {
            #if os(iOS)
            Button { showRecorder = true } label: {
                Image(systemName: "mic").font(.system(size: 18)).foregroundStyle(.secondary)
                    .frame(minWidth: tap, minHeight: tap).contentShape(Rectangle())
            }
            .buttonStyle(.borderless)
            .frame(minWidth: tap, minHeight: tap)
            .accessibilityLabel("Record a voice note")
            #else
            Color.clear.frame(width: 6, height: tap)
            #endif
        }
    }

    private func send() {
        guard model.canSend else { return }
        follow = true
        #if os(iOS)
        composerFocused = false
        #endif
        Task { await model.send(app) }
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

// MARK: - one message

struct MessageRow: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    let message: MessageDTO
    let live: RunTranscript?
    let tail: Bool
    let delivered: Bool
    let onConfirm: () -> Void
    let onDismiss: () -> Void
    let onRetry: () -> Void
    var onReact: (String?) -> Void = { _ in }
    var onPin: () -> Void = {}

    static let tapbacks: [(String, String)] = [
        ("heart", "❤️"), ("thumbs_up", "👍"), ("thumbs_down", "👎"), ("haha", "😂"), ("exclaim", "‼️"), ("question", "❓"),
    ]
    static func emoji(_ r: String) -> String {
        r == "check" ? "✅" : tapbacks.first { $0.0 == r }?.1 ?? ""
    }

    private var outgoing: Bool { message.role == "user" }
    private var text: String { live?.text ?? message.body }
    private var state: String { live?.state ?? message.status ?? "completed" }
    private var generating: Bool { ["pending", "processing", "queued", "running", "cancel_requested"].contains(state) }

    var body: some View {
        HStack(alignment: .bottom, spacing: 0) {
            if outgoing { Spacer(minLength: 60) }
            VStack(alignment: outgoing ? .trailing : .leading, spacing: 4) {
                if let atts = message.attachments, !atts.isEmpty {
                    ForEach(atts) { MessageAttachmentView(artifact: $0) }
                }
                if generating && text.isEmpty {
                    TypingBubble(stopping: state == "cancel_requested")
                } else if !(outgoing && message.body == "(attachment)") {
                    bubble
                }
                if let p = message.proposal, !generating {
                    ActionProposalCard(proposal: p, state: message.proposalState, messageId: message.id,
                                       onConfirm: onConfirm, onDismiss: onDismiss)
                }
                if !outgoing, let sources = message.sources, !sources.isEmpty, !generating {
                    Text("Sources: " + sources.map(\.label).joined(separator: ", "))
                        .font(.caption2).foregroundStyle(.secondary).padding(.horizontal, 4)
                }
                footer
            }
            .frame(maxWidth: Bubble.maxWidth(typeSize), alignment: outgoing ? .trailing : .leading)
            if !outgoing { Spacer(minLength: 60) }
        }
        .padding(.horizontal, 14)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(outgoing ? "You" : "Della")
    }

    private var rendered: Text {
        if !outgoing, let a = try? AttributedString(markdown: text, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)) {
            return Text(a)
        }
        return Text(text)
    }

    private var bubble: some View {
        rendered
            .foregroundStyle(outgoing ? Color.white : Color.primary)
            .tint(outgoing ? .white : Bubble.blue)
            .padding(.horizontal, 12).padding(.vertical, 7)
            .background(BubbleShape(tail: tail, outgoing: outgoing).fill(outgoing ? Bubble.blue : Bubble.gray))
            #if os(macOS)
            .textSelection(.enabled)
            #endif
            .overlay(alignment: outgoing ? .topLeading : .topTrailing) { reactionBadge }
            .contextMenu { menu }
            .accessibilityLabel(generating ? "Della, still writing: \(text)" : text)
            .accessibilityValue(message.reaction.map { "Reacted \(Self.emoji($0))" } ?? "")
    }

    @ViewBuilder private var reactionBadge: some View {
        if let r = message.reaction {
            Text(Self.emoji(r)).font(.system(size: 14))
                .padding(5)
                .background(Circle().fill(Bubble.gray))
                .overlay(Circle().stroke(Color.primary.opacity(0.08)))
                .offset(x: outgoing ? -10 : 10, y: -12)
                .accessibilityHidden(true)
        }
    }

    @ViewBuilder private var menu: some View {
        if !generating {
            ControlGroup {
                ForEach(Self.tapbacks, id: \.0) { t in
                    Button(t.1) { onReact(message.reaction == t.0 ? nil : t.0) }
                        .accessibilityLabel(t.0.replacingOccurrences(of: "_", with: " "))
                }
            }
            if message.refTaskId != nil {
                Button { onReact("check") } label: { Label("Mark task done ✅", systemImage: "checkmark.circle") }
            }
            if message.proposal != nil, message.proposalState == "proposed" {
                Button { onReact("thumbs_up") } label: { Label("Confirm with 👍", systemImage: "hand.thumbsup") }
            }
            Button { onPin() } label: {
                Label(message.pinned == true ? "Unpin" : "Pin", systemImage: message.pinned == true ? "pin.slash" : "pin")
            }
        }
        Button { copyToPasteboard(text) } label: { Label("Copy", systemImage: "doc.on.doc") }
    }

    @ViewBuilder private var footer: some View {
        switch state {
        case "interrupted", "failed":
            HStack(spacing: 6) {
                Image(systemName: "exclamationmark.circle.fill").foregroundStyle(Theme.danger)
                Text(live?.errorMessage ?? (state == "failed" ? "Couldn't answer" : "Interrupted")).foregroundStyle(.secondary)
                Button("Try Again", action: onRetry).buttonStyle(.borderless)
            }
            .font(.caption2).padding(.horizontal, 4)
        case "cancelled":
            Text("Stopped").font(.caption2).foregroundStyle(.secondary).padding(.horizontal, 4)
        default:
            if !outgoing && message.modelProvider == "della.rules" && tail {
                Text("Automatic · from your tasks").font(.caption).foregroundStyle(.secondary).padding(.horizontal, 4)
                    .fixedSize(horizontal: false, vertical: true)
            } else if delivered {
                Text("Delivered").font(.caption2.weight(.medium)).foregroundStyle(.secondary).padding(.trailing, 4)
            } else if !outgoing && message.isMock && tail && !generating {
                Text("Mock model").font(.caption).foregroundStyle(.secondary).padding(.horizontal, 4)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("message.mock")
            }
        }
    }
}

/// Three pulsing dots in a grey bubble while Della is writing.
struct TypingBubble: View {
    var stopping = false
    @State private var phase = 0.0

    var body: some View {
        HStack(spacing: 5) {
            ForEach(0..<3) { i in
                Circle().fill(Color.secondary)
                    .frame(width: 8, height: 8)
                    .opacity(0.35 + 0.65 * max(0, sin(phase - Double(i) * 0.9)))
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 12)
        .background(BubbleShape(tail: true, outgoing: false).fill(Bubble.gray))
        .onAppear { withAnimation(.linear(duration: 1.2).repeatForever(autoreverses: false)) { phase = .pi * 2 } }
        .accessibilityElement()
        .accessibilityLabel(stopping ? "Stopping" : "Della is typing")
    }
}


/// Search the whole conversation (server-side, every page), like Messages search.
struct ThreadSearchSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let onSelect: (MessageDTO) -> Void
    @State private var query = ""
    @State private var results: [MessageDTO] = []
    @State private var searched = false

    var body: some View {
        NavigationStack {
            List {
                if searched && results.isEmpty {
                    Text("No messages match “\(query)”.").foregroundStyle(.secondary)
                }
                ForEach(results) { m in
                    Button { onSelect(m) } label: {
                        VStack(alignment: .leading, spacing: 3) {
                            HStack {
                                Text(m.role == "user" ? "You" : "Della").font(.subheadline.weight(.semibold))
                                Spacer()
                                if let d = DellaDates.parseInstant(m.createdAt) {
                                    Text(d.formatted(date: .abbreviated, time: .shortened)).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                            Text(m.body).font(.body).lineLimit(4).foregroundStyle(.primary)
                        }
                    }
                    .buttonStyle(.plain)
                }
            }
            .searchable(text: $query, prompt: "Search messages")
            .navigationTitle("Search")
            .inlineNavigationTitle()
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } } }
            .task(id: query) {
                let q = query.trimmingCharacters(in: .whitespaces)
                guard q.count >= 2, let api = app.api else { results = []; searched = false; return }
                try? await Task.sleep(nanoseconds: 250_000_000)  // debounce typing
                guard !Task.isCancelled else { return }
                results = (try? await api.threadSearch(q)) ?? []
                searched = true
            }
        }
        #if os(macOS)
        .frame(minWidth: 480, minHeight: 520)
        #endif
    }
}
