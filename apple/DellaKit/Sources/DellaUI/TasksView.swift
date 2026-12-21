import DellaCore
import SwiftUI

@MainActor @Observable
final class TasksViewModel {
    enum Filter: String, CaseIterable, Identifiable { case today = "Today", upcoming = "Upcoming", all = "All"; var id: Self { self } }
    var filter: Filter = .today
    var state: LoadState<[TaskDTO]> = .idle
    var actionError: DellaError?
    var showEditor = false

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        if state.value == nil { state = .loading }
        do {
            let view = switch filter { case .today: "today"; case .upcoming: "upcoming"; case .all: "all" }
            state = .loaded(try await api.tasks(view: view))
            app.markOnline()
        } catch let e as DellaError {
            app.report(e)
            state = .failed(e)
        } catch { state = .failed(.decoding) }
    }

    func toggle(_ t: TaskDTO, _ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            if t.isOpen { _ = try await api.completeTask(id: t.id, version: t.version) }
            else { _ = try await api.reopenTask(id: t.id, version: t.version, reason: "Reopened from task list") }
            await load(app)
        } catch let e as DellaError {
            actionError = e
            app.report(e)
            if case .conflict = e { await load(app) }
        } catch { actionError = .decoding }
    }
}

struct TasksView: View {
    @Environment(AppModel.self) private var app
    @State private var model = TasksViewModel()

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Picker("Filter", selection: $model.filter) {
                    ForEach(TasksViewModel.Filter.allCases) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)
                .padding([.horizontal, .top])
                if let e = model.actionError {
                    ErrorBanner(e.userMessage).padding(.horizontal).onTapGesture { model.actionError = nil }
                }
                content
            }
            .navigationTitle("Tasks")
            .navigationDestination(for: TaskDTO.self) { TaskDetailView(taskId: $0.id) }
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button { model.showEditor = true } label: { Image(systemName: "plus") }
                        .accessibilityLabel("Add task")
                }
            }
            .sheet(isPresented: $model.showEditor, onDismiss: { Task { await model.load(app) } }) { TaskEditorView() }
            .task(id: model.filter) { await model.load(app) }
            .refreshable { await model.load(app) }
        }
    }

    @ViewBuilder private var content: some View {
        switch model.state {
        case .idle, .loading:
            LoadingSkeleton(rows: 4).padding()
            Spacer()
        case .failed(let e):
            ErrorBanner(e.userMessage) { Task { await model.load(app) } }.padding()
            Spacer()
        case .loaded(let tasks) where tasks.isEmpty:
            EmptyState("Nothing here", message: emptyMessage, systemImage: "checklist",
                       actionTitle: "Add task") { model.showEditor = true }
        case .loaded(let tasks):
            List(tasks) { t in
                NavigationLink(value: t) {
                    PriorityTaskCard(task: t, homeTimeZone: app.homeTimeZone) { Task { await model.toggle(t, app) } }
                }
            }
            .listStyle(.plain)
        }
    }

    private var emptyMessage: String {
        switch model.filter {
        case .today: "No tasks due today."
        case .upcoming: "No upcoming deadlines."
        case .all: "No tasks yet. Add one, or ask Della in Chat."
        }
    }
}

struct TaskDetailView: View {
    @Environment(AppModel.self) private var app
    let taskId: String
    @State private var state: LoadState<TaskDTO> = .idle
    @State private var error: DellaError?
    @State private var busy = false

    var body: some View {
        Group {
            switch state {
            case .idle, .loading: LoadingSkeleton(rows: 5).padding()
            case .failed(let e): ErrorBanner(e.userMessage) { Task { await load() } }.padding()
            case .loaded(let t): detail(t)
            }
        }
        .navigationTitle("Task")
        .inlineNavigationTitle()
        .task { await load() }
    }

    private func detail(_ t: TaskDTO) -> some View {
        Form {
            Section {
                Text(t.title).font(.title3.bold())
                if let d = t.detail { Text(d) }
            }
            Section("Status") {
                LabeledContent("State", value: t.state.capitalized)
                LabeledContent("Priority", value: PriorityLabel.name(t.priority))
                LabeledContent("Due", value: DellaDates.dueLabel(t.due, homeTimeZone: app.homeTimeZone) ?? "No due date")
                if t.due.kind == .date { Text("Date-only deadline: no time of day was given.").font(.caption).foregroundStyle(.secondary) }
                if t.isOverdue { Label("Overdue", systemImage: "exclamationmark.circle").foregroundStyle(Theme.danger) }
                if let d = t.domain { LabeledContent("Domain", value: d.capitalized) }
            }
            Section("Origin") {
                LabeledContent("Source", value: sourceLabel(t.source.kind))
                LabeledContent("Created", value: DellaDates.relative(t.createdAt))
            }
            if let r = t.reminders, !r.isEmpty {
                Section {
                    ForEach(r, id: \.id) { rem in
                        LabeledContent(rem.kind.capitalized, value: "\(rem.state) · \(DellaDates.instantLabel(rem.fireAt, in: app.homeTimeZone))")
                    }
                } header: { Text("Reminders") } footer: {
                    Text("Gate A records reminders on the server only. Phone notifications arrive in Gate B.")
                }
            }
            if let h = t.history, !h.isEmpty {
                Section("History") {
                    ForEach(Array(h.enumerated()), id: \.offset) { _, e in
                        LabeledContent("\(e.type.capitalized) · v\(e.version)", value: DellaDates.relative(e.occurredAt))
                    }
                }
            }
            if let error { Section { ErrorBanner(error.userMessage) } }
            Section {
                Button(t.isOpen ? "Mark complete" : "Reopen") { Task { await toggle(t) } }
                    .disabled(busy)
                    .frame(minHeight: Theme.minTapTarget)
            }
        }
    }

    private func sourceLabel(_ kind: String) -> String {
        switch kind {
        case "direct_user": "Created by you"
        case "chat_proposal": "Confirmed from chat"
        case "dev_seed": "Sample data"
        default: kind
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        do { state = .loaded(try await api.task(id: taskId)) } catch let e as DellaError { app.report(e); state = .failed(e) } catch { state = .failed(.decoding) }
    }

    private func toggle(_ t: TaskDTO) async {
        guard let api = app.api else { return }
        busy = true
        defer { busy = false }
        do {
            if t.isOpen { _ = try await api.completeTask(id: t.id, version: t.version) }
            else { _ = try await api.reopenTask(id: t.id, version: t.version, reason: "Reopened from detail") }
            error = nil
        } catch let e as DellaError { error = e } catch { self.error = .decoding }
        await load()
    }
}

struct TaskEditorView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var title = ""
    @State private var priority = 2
    @State private var dueMode = 0  // 0 none, 1 date only, 2 date and time
    @State private var dueDate = Date.now.addingTimeInterval(86_400)
    @State private var domain = "personal"
    @State private var error: DellaError?
    @State private var saving = false
    // One key per editor session, so a retry after a lost response can't create a duplicate.
    @State private var idempotencyKey = "ios:\(UUID().uuidString.lowercased())"

    var body: some View {
        NavigationStack {
            Form {
                TextField("Title", text: $title)
                Picker("Priority", selection: $priority) {
                    ForEach((0...4).reversed(), id: \.self) { Text(PriorityLabel.name($0)).tag($0) }
                }
                Picker("Due", selection: $dueMode) {
                    Text("None").tag(0); Text("Date").tag(1); Text("Date & time").tag(2)
                }
                if dueMode == 1 { DatePicker("Date", selection: $dueDate, displayedComponents: .date) }
                if dueMode == 2 { DatePicker("When", selection: $dueDate) }
                Picker("Domain", selection: $domain) {
                    ForEach(app.me?.domains ?? [MeDTO.Domain(slug: "personal", label: "Personal")], id: \.slug) { Text($0.label).tag($0.slug) }
                }
                if let error { Section { ErrorBanner(error.userMessage) } }
            }
            .navigationTitle("New task")
            .inlineNavigationTitle()
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { Task { await save() } }
                        .disabled(saving || title.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
    }

    private var due: DueDTO {
        let tz = TimeZone.current
        switch dueMode {
        case 1:
            var cal = Calendar(identifier: .gregorian); cal.timeZone = tz
            let c = cal.dateComponents([.year, .month, .day], from: dueDate)
            let on = String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0)
            return DueDTO(kind: .date, on: on, timezone: tz.identifier)
        case 2:
            let at = dueDate.formatted(Date.ISO8601FormatStyle(timeZone: tz))
            return DueDTO(kind: .datetime, at: at, timezone: tz.identifier)
        default:
            return .none
        }
    }

    private func save() async {
        guard let api = app.api else { return }
        saving = true
        defer { saving = false }
        do {
            _ = try await api.createTask(TaskCreateRequest(title: title, priority: priority, due: due, securityDomain: domain),
                                         idempotencyKey: idempotencyKey)
            dismiss()
        } catch let e as DellaError { error = e; app.report(e) } catch { self.error = .decoding }
    }
}

struct Tasks_Previews: PreviewProvider {
    static var previews: some View {
        TasksView().environment(AppModel.demo())
    }
}
