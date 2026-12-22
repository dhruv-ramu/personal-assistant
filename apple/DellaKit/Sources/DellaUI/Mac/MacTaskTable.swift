#if os(macOS)
import DellaCore
import SwiftUI

/// Sortable task table with an inspector. Keyboard: ⌘N new, ⌘↩ or Space complete, ⌘R sync,
/// double-click edit, ⌥⌘I toggle the inspector.
struct MacTaskTable: View {
    @Environment(AppModel.self) private var app
    @Environment(MacNav.self) private var nav
    let section: MacSection

    struct Row: Identifiable, Hashable {
        let task: TaskDTO
        var id: String { task.id }
        var title: String { task.title }
        var priority: Int { task.priority }
        var dueKey: String {
            switch task.due.kind {
            case .datetime: task.due.at ?? "~"
            case .date: (task.due.on ?? "~") + "T23:59"
            case .none: "~"
            }
        }
        var domain: String { task.domain ?? "" }
    }

    @State private var rows: [Row] = []
    @State private var loading = false
    @State private var error: DellaError?
    @State private var selection: Set<String> = []
    @State private var sortOrder = [KeyPathComparator(\Row.dueKey), KeyPathComparator(\Row.priority, order: .reverse)]
    @State private var search = ""
    @State private var showInspector = true
    @State private var editing: TaskDTO?
    @State private var creating = false
    @State private var fromCache = false

    var body: some View {
        VStack(spacing: 0) {
            if fromCache {
                Label("Offline · showing tasks synced \(app.reminders.cacheSyncedLabel)", systemImage: "wifi.slash")
                    .font(.callout).foregroundStyle(Theme.warning).padding(6)
            }
            if let error { ErrorBanner(error.userMessage) { Task { await load() } }.padding() }
            table
        }
        .navigationTitle(section.title)
        .navigationSubtitle(subtitle)
        .searchable(text: $search, placement: .toolbar, prompt: "Filter \(section.title.lowercased())")
        .toolbar {
            ToolbarItemGroup {
                Button { creating = true } label: { Label("New Task", systemImage: "plus") }
                    .help("New task (⌘N)")
                Button { Task { await completeSelected() } } label: { Label("Complete", systemImage: "checkmark.circle") }
                    .disabled(selection.isEmpty).help("Complete selected (⌘↩)")
                Button { Task { await app.reminders.sync(reason: "mac_toolbar"); await load() } } label: {
                    Label("Sync", systemImage: "arrow.clockwise")
                }.help("Sync now (⌘R)")
                Button { showInspector.toggle() } label: { Label("Inspector", systemImage: "sidebar.right") }
                    .keyboardShortcut("i", modifiers: [.command, .option])
            }
        }
        .formStyle(.grouped)
        .inspector(isPresented: $showInspector) {
            Group {
                if selection.count == 1, let id = selection.first {
                    NavigationStack { TaskDetailView(taskId: id) }.id(id)
                } else {
                    ContentUnavailableView(selection.isEmpty ? "No task selected" : "\(selection.count) tasks selected",
                                           systemImage: "sidebar.right",
                                           description: Text(selection.isEmpty ? "Select a task to see its reminders, history and details." : "Press ⌘↩ to complete them all."))
                }
            }
            .inspectorColumnWidth(min: 300, ideal: 360, max: 480)
        }
        .sheet(isPresented: $creating, onDismiss: { Task { await load() } }) { TaskEditorView(existing: nil).frame(minWidth: 540, minHeight: 660) }
        .sheet(item: $editing, onDismiss: { Task { await load() } }) { t in TaskEditorView(existing: t).frame(minWidth: 540, minHeight: 660) }
        .task(id: app.reminders.changeToken) { await load() }
        .onChange(of: nav.newTaskRequested) { creating = true }
        .onChange(of: nav.completeSelectionRequested) { Task { await completeSelected() } }
        .onChange(of: nav.refreshRequested) { Task { await load() } }
    }

    private var visible: [Row] {
        let q = search.trimmingCharacters(in: .whitespaces).lowercased()
        let filtered = q.isEmpty ? rows : rows.filter { $0.title.lowercased().contains(q) || ($0.task.detail ?? "").lowercased().contains(q) }
        return filtered.sorted(using: sortOrder)
    }

    private var subtitle: String {
        let n = rows.count
        let overdue = rows.filter(\.task.isOverdue).count
        return overdue > 0 ? "\(n) tasks · \(overdue) overdue" : "\(n) tasks"
    }

    private var table: some View {
        Table(visible, selection: $selection, sortOrder: $sortOrder) {
            TableColumn("") { (r: Row) in
                Button { Task { await toggle(r.task) } } label: {
                    Image(systemName: r.task.isOpen ? "circle" : "checkmark.circle.fill")
                        .foregroundStyle(r.task.isOpen ? Color.secondary : Theme.accent)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(r.task.isOpen ? "Complete \(r.title)" : "Reopen \(r.title)")
            }
            .width(24)
            TableColumn("Task", value: \Row.title) { (r: Row) in
                VStack(alignment: .leading, spacing: 2) {
                    Text(r.title).strikethrough(!r.task.isOpen).foregroundStyle(r.task.isOpen ? .primary : .secondary)
                    if let d = r.task.detail, !d.isEmpty { Text(d).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                }
            }
            .width(min: 220, ideal: 380)
            TableColumn("Due", value: \Row.dueKey) { (r: Row) in
                Text(DellaDates.dueLabel(r.task.due, homeTimeZone: app.homeTimeZone) ?? "—")
                    .foregroundStyle(r.task.isOverdue ? Theme.danger : .primary)
                    .monospacedDigit()
            }
            .width(min: 120, ideal: 150)
            TableColumn("Priority", value: \Row.priority) { (r: Row) in
                Text(PriorityLabel.name(r.priority)).foregroundStyle(r.priority >= 3 ? Theme.warning : .secondary)
            }
            .width(min: 70, ideal: 80)
            TableColumn("Reminders") { (r: Row) in
                if let s = r.task.reminderSummary, r.task.isOpen {
                    Text(s.muted ? "Muted" : s.upcomingCount == 0 ? "—" : "\(s.upcomingCount) upcoming")
                        .foregroundStyle(.secondary)
                }
            }
            .width(min: 90, ideal: 100)
            TableColumn("Repeats") { (r: Row) in
                if r.task.recurrence != nil { Image(systemName: "repeat").foregroundStyle(.secondary).help(r.task.recurrence?.description ?? "") }
            }
            .width(50)
            TableColumn("Area", value: \Row.domain) { (r: Row) in Text(r.domain.capitalized).foregroundStyle(.secondary) }
                .width(min: 80, ideal: 100)
        }
        .contextMenu(forSelectionType: String.self) { ids in
            if let id = ids.first, let t = rows.first(where: { $0.id == id })?.task {
                Button(t.isOpen ? "Complete" : "Reopen") { Task { await toggle(t) } }
                Button("Edit…") { editing = t }
                Divider()
                Button("Copy Title") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(t.title, forType: .string)
                }
            }
        } primaryAction: { ids in
            if let id = ids.first, let t = rows.first(where: { $0.id == id })?.task { editing = t }
        }
        .onKeyPress(.space) {
            Task { await completeSelected() }
            return .handled
        }
        .overlay {
            if !loading, visible.isEmpty, error == nil {
                ContentUnavailableView(search.isEmpty ? emptyTitle : "No matches", systemImage: section.icon,
                                       description: Text(search.isEmpty ? "Press ⌘N to add a task." : "Try another word."))
            }
        }
    }

    private var emptyTitle: String {
        switch section {
        case .inbox: "Inbox zero"
        case .waiting: "Nothing waiting"
        case .completed: "Nothing completed yet"
        case .upcoming: "Nothing upcoming"
        default: "No tasks"
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        loading = true
        defer { loading = false }
        do {
            let view = switch section {
            case .upcoming: "upcoming"
            case .waiting: "waiting"
            case .completed: "completed"
            default: "open"
            }
            var tasks = try await api.tasks(view: view)
            if section == .inbox { tasks = tasks.filter { $0.due.kind == .none || $0.state == "captured" } }
            rows = tasks.map(Row.init)
            fromCache = false
            error = nil
            app.markOnline()
        } catch let e as DellaError {
            app.report(e)
            if e == .offline {
                let cached = await app.reminders.cache.tasks()
                let picked: [TaskDTO] = switch section {
                case .completed: cached.filter { !$0.isOpen }
                case .waiting: cached.filter(\.isWaiting)
                case .inbox: cached.filter { $0.isOpen && $0.due.kind == .none }
                default: cached.filter(\.isOpen)
                }
                rows = picked.map(Row.init)
                fromCache = true
            } else { error = e }
        } catch { self.error = .decoding }
        selection = selection.filter { id in rows.contains { $0.id == id } }
    }

    private func toggle(_ t: TaskDTO) async {
        if t.isOpen { _ = await app.reminders.complete(t) }
        else { _ = try? await app.api?.reopenTask(id: t.id, version: t.version, reason: "Reopened on Mac") }
        await load()
    }

    private func completeSelected() async {
        for t in rows.map(\.task) where selection.contains(t.id) && t.isOpen { _ = await app.reminders.complete(t) }
        await load()
    }
}
#endif
