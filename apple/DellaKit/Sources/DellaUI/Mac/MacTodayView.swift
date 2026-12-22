#if os(macOS)
import DellaCore
import SwiftUI

/// Today dashboard for a wide window: quick add on top, then a responsive grid of cards.
struct MacTodayView: View {
    @Environment(AppModel.self) private var app
    @Environment(MacNav.self) private var nav
    @State private var model = TodayViewModel()

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                header
                QuickAddBar()
                content
            }
            .padding(24)
            .frame(maxWidth: 1200, alignment: .leading)
        }
        .background(Theme.screenBackground)
        .navigationTitle("Today")
        .toolbar {
            ToolbarItem {
                Button { Task { await app.reminders.sync(reason: "mac_today"); await model.load(app) } } label: {
                    Label("Sync", systemImage: "arrow.clockwise")
                }
            }
        }
        .task(id: "\(app.reminders.changeToken)-\(nav.refreshRequested)") { await model.load(app) }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(greeting).font(.largeTitle.bold())
            Text(Date.now.formatted(.dateTime.weekday(.wide).month(.wide).day().year()))
                .font(.title3).foregroundStyle(.secondary)
            if let c = model.briefing.value?.counts {
                HStack(spacing: 18) {
                    stat("\(c.overdue)", "overdue", c.overdue > 0 ? Theme.danger : .secondary)
                    stat("\(c.dueToday)", "due today", .primary)
                    stat("\(c.next7Days)", "this week", .secondary)
                    stat("\(c.unacknowledgedReminders)", "not acknowledged", c.unacknowledgedReminders > 0 ? Theme.warning : .secondary)
                }
                .padding(.top, 6)
            }
        }
    }

    private func stat(_ n: String, _ label: String, _ color: Color) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 4) {
            Text(n).font(.title2.bold().monospacedDigit()).foregroundStyle(color)
            Text(label).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
    }

    private var greeting: String {
        let h = Calendar.current.component(.hour, from: .now)
        return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"
    }

    @ViewBuilder private var content: some View {
        switch model.briefing {
        case .idle, .loading:
            ProgressView().frame(maxWidth: .infinity)
        case .failed(.offline) where model.cachedTasks != nil:
            OfflineTodayCard(tasks: model.cachedTasks ?? [], syncedLabel: app.reminders.cacheSyncedLabel)
        case .failed(let e):
            ErrorBanner(e.userMessage) { Task { await model.load(app) } }
        case .loaded(let b):
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 360), spacing: 16, alignment: .top)], alignment: .leading, spacing: 16) {
                card("Needs attention", count: b.needsAttention.count) {
                    if b.needsAttention.isEmpty { Text("All clear.").foregroundStyle(.secondary) }
                    ForEach(b.needsAttention) { AttentionRow(item: $0, homeTimeZone: app.homeTimeZone) }
                }
                card("Due today", count: b.dueToday.count) {
                    if b.dueToday.isEmpty { Text("Nothing due today.").foregroundStyle(.secondary) }
                    ForEach(b.dueToday) { t in
                        PriorityTaskCard(task: t, homeTimeZone: app.homeTimeZone) { Task { _ = await app.reminders.complete(t); await model.load(app) } }
                    }
                }
                HabitsCard()
                PlanCard()
                SuggestionsCard(openTasks: { nav.section = .all })
                if let cal = b.calendar, cal.status == "connected" || cal.status == "degraded" {
                    GoogleEventsCard(calendar: cal)
                }
                NextUpCard()
                card("This week", count: b.next7Days.count) {
                    if b.next7Days.isEmpty { Text("Nothing scheduled this week.").foregroundStyle(.secondary) }
                    ForEach(b.next7Days.prefix(8)) { PriorityTaskCard(task: $0, homeTimeZone: app.homeTimeZone) }
                    if b.next7Days.count > 8 { Button("Show all") { nav.section = .upcoming }.buttonStyle(.link) }
                }
            }
            Text(b.coverageNote).font(.footnote).foregroundStyle(.secondary)
        }
    }

    private func card<Content: View>(_ title: String, count: Int, @ViewBuilder _ body: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                SectionHeader(title: title)
                Spacer()
                Text("\(count)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            }
            body()
        }
        .card()
    }
}

/// "What needs doing?" with one-click due choices. Return saves; the server plans reminders.
struct QuickAddBar: View {
    @Environment(AppModel.self) private var app
    @State private var text = ""
    @State private var due: QuickDue = .none
    @State private var priority = 2
    @State private var note: String?
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                Image(systemName: "plus.circle.fill").foregroundStyle(Theme.accent).font(.title2)
                TextField("What needs doing?", text: $text)
                    .textFieldStyle(.plain).font(.title3)
                    .focused($focused)
                    .onSubmit { Task { await save() } }
                Picker("Due", selection: $due) {
                    ForEach(QuickDue.allCases) { Text($0.label).tag($0) }
                }
                .pickerStyle(.segmented).frame(width: 300).labelsHidden()
                Toggle(isOn: Binding(get: { priority >= 3 }, set: { priority = $0 ? 3 : 2 })) {
                    Image(systemName: "exclamationmark")
                }
                .toggleStyle(.button).help("High priority")
            }
            .padding(12)
            .background(Theme.cardBackground, in: RoundedRectangle(cornerRadius: 12))
            if let note { Text(note).font(.caption).foregroundStyle(.secondary).padding(.leading, 4) }
        }
    }

    private func save() async {
        guard let api = app.api else { return }
        let title = text.trimmingCharacters(in: .whitespaces)
        guard !title.isEmpty else { return }
        let req = TaskCreateRequest(title: title, priority: priority, due: due.dto(app.homeTimeZone))
        do {
            let t = try await api.createTask(req, idempotencyKey: "mac:\(UUID().uuidString.lowercased())")
            note = "Added “\(t.title)”" + (DellaDates.fullDueLabel(t.due, homeTimeZone: app.homeTimeZone).map { ", due \($0)" } ?? "")
            text = ""; due = .none; priority = 2
            await app.reminders.sync(reason: "mac_quick_add")
        } catch DellaError.offline {
            await app.reminders.queueCreate(req, id: UUID())
            text = ""
        } catch let e as DellaError { note = e.userMessage } catch {}
        focused = true
    }
}

enum QuickDue: String, CaseIterable, Identifiable {
    case none, today, tomorrow, nextWeek
    var id: String { rawValue }
    var label: String {
        switch self { case .none: "No date"; case .today: "Today"; case .tomorrow: "Tomorrow"; case .nextWeek: "Next week" }
    }

    /// Date-only deadlines in the owner's home zone: a quick add never invents a time.
    func dto(_ tz: TimeZone, now: Date = .now) -> DueDTO {
        let days: Int
        switch self {
        case .none: return .none
        case .today: days = 0
        case .tomorrow: days = 1
        case .nextWeek: days = 7
        }
        return DueDTO(kind: .date, on: homeDateString(tz, now.addingTimeInterval(TimeInterval(days * 86_400))), timezone: tz.identifier)
    }
}

/// Floating Quick Capture window (⇧⌘N or from the menu bar).
public struct MacQuickCaptureView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismissWindow) private var dismissWindow
    @State private var text = ""
    @State private var due: QuickDue = .none
    @State private var result: String?
    @State private var busy = false
    @FocusState private var focused: Bool
    /// Set when hosted in the hotkey panel (AppKit); otherwise the SwiftUI window is dismissed.
    private let onDone: (() -> Void)?

    public init(onDone: (() -> Void)? = nil) { self.onDone = onDone }

    private func close() { if let onDone { onDone() } else { dismissWindow() } }

    public var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            TextField("Capture a task, or ask Della…", text: $text, axis: .vertical)
                .textFieldStyle(.plain).font(.title2).lineLimit(1...4)
                .focused($focused)
                .onSubmit { Task { await saveTask() } }
            HStack {
                Picker("Due", selection: $due) { ForEach(QuickDue.allCases) { Text($0.label).tag($0) } }
                    .pickerStyle(.segmented).labelsHidden().frame(width: 300)
                Spacer()
                Button("Ask Della") { Task { await ask() } }
                    .keyboardShortcut(.return, modifiers: .command)
                    .help("Send to chat; Della can propose a task with a proper deadline (⌘↩)")
                Button("Add Task") { Task { await saveTask() } }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent).tint(Theme.accent)
            }
            .disabled(busy || app.api == nil || text.trimmingCharacters(in: .whitespaces).isEmpty)
            if let result { Text(result).font(.callout).foregroundStyle(.secondary) }
            if app.api == nil { Text("Open Della and pair this Mac first.").font(.callout).foregroundStyle(Theme.warning) }
        }
        .padding(18)
        .frame(width: 560)
        .onAppear { focused = true }
        .task { if app.phase == .launching { await app.bootstrap() } }
    }

    private func saveTask() async {
        guard let api = app.api else { return }
        let title = text.trimmingCharacters(in: .whitespaces)
        guard !title.isEmpty else { return }
        busy = true
        defer { busy = false }
        do {
            _ = try await api.createTask(TaskCreateRequest(title: title, due: due.dto(app.homeTimeZone)),
                                         idempotencyKey: "mac-capture:\(UUID().uuidString.lowercased())")
            text = ""
            result = "Added."
            await app.reminders.sync(reason: "mac_capture")
            close()
        } catch let e as DellaError { result = e.userMessage } catch {}
    }

    private func ask() async {
        guard let api = app.api else { return }
        busy = true
        defer { busy = false }
        do {
            _ = try await api.submitTurn(TurnRequest(conversationId: nil, clientEventId: UUID(), text: text,
                                                     timezone: app.homeTimeZone.identifier))
            text = ""
            result = "Sent to Della. Open Chat to see the reply and confirm any proposal."
        } catch let e as DellaError { result = e.userMessage } catch {}
    }
}
#endif
