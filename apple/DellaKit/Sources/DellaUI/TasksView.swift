import DellaCore
import SwiftUI

@MainActor @Observable
final class TasksViewModel {
    enum Filter: String, CaseIterable, Identifiable {
        case all = "All", today = "Today", upcoming = "Upcoming", waiting = "Waiting"
        var id: Self { self }
        var view: String {
            switch self { case .all: "open"; case .today: "today"; case .upcoming: "upcoming"; case .waiting: "waiting" }
        }
    }
    var filter: Filter = .all
    var search = ""
    var project: String?
    var projects: [ProjectDTO] = []
    var state: LoadState<[TaskDTO]> = .idle
    var showEditor = false

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        if state.value == nil { state = .loading }
        do {
            state = .loaded(try await api.tasks(view: filter.view))
            showingCache = false
            app.markOnline()
        } catch let e as DellaError {
            app.report(e)
            if e == .offline, await loadCached(app) { return }
            if state.value == nil || e != .offline { state = .failed(e) }
        } catch { state = .failed(.decoding) }
    }

    var showingCache = false

    /// Offline: show the last synced tasks, filtered on the phone, clearly labelled.
    private func loadCached(_ app: AppModel) async -> Bool {
        let all = await app.reminders.cache.tasks()
        guard !all.isEmpty else { return false }
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = app.homeTimeZone
        let todayKey = homeDateString(app.homeTimeZone)
        func dayKey(_ t: TaskDTO) -> String? {
            switch t.due.kind {
            case .date: return t.due.on
            case .datetime: return t.due.at.flatMap(DellaDates.parseInstant).map { homeDateString(app.homeTimeZone, $0) }
            case .none: return nil
            }
        }
        let open = all.filter(\.isOpen)
        let picked: [TaskDTO] = switch filter {
        case .all: open
        case .today: open.filter { (dayKey($0) ?? "9999") <= todayKey }
        case .upcoming: open.filter { (dayKey($0) ?? "") > todayKey }
        case .waiting: open.filter(\.isWaiting)
        }
        state = .loaded(picked.sorted { (dayKey($0) ?? "~", $0.title) < (dayKey($1) ?? "~", $1.title) })
        showingCache = true
        return true
    }

    func visible(_ tasks: [TaskDTO]) -> [TaskDTO] {
        let tasks = project.map { p in tasks.filter { $0.project == p } } ?? tasks
        let q = search.trimmingCharacters(in: .whitespaces).lowercased()
        return q.isEmpty ? tasks : tasks.filter { $0.title.lowercased().contains(q) || ($0.detail ?? "").lowercased().contains(q) }
    }

    /// Grouped by priority label, highest first (matches the wireframe).
    func grouped(_ tasks: [TaskDTO]) -> [(String, [TaskDTO])] {
        let groups = Dictionary(grouping: visible(tasks)) { $0.priority }
        return groups.keys.sorted(by: >).map { (PriorityLabel.name($0).uppercased(), groups[$0] ?? []) }
    }

    func toggle(_ t: TaskDTO, _ app: AppModel) async {
        if t.isOpen {
            _ = await app.reminders.complete(t)
        } else if let api = app.api {
            do { _ = try await api.reopenTask(id: t.id, version: t.version, reason: "Reopened from task list") } catch let e as DellaError {
                app.reminders.banner = e.userMessage
            } catch {}
            await app.reminders.sync(reason: "task_reopened")
        }
        await load(app)
    }
}

struct TasksView: View {
    @Environment(AppModel.self) private var app
    @State private var model = TasksViewModel()
    @Binding var path: NavigationPath

    init(path: Binding<NavigationPath> = .constant(NavigationPath())) { _path = path }

    var body: some View {
        NavigationStack(path: $path) {
            VStack(spacing: 0) {
                Picker("Filter", selection: $model.filter) {
                    ForEach(TasksViewModel.Filter.allCases) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)
                .padding([.horizontal, .top])
                if model.showingCache {
                    Label("Offline · showing tasks synced \(app.reminders.cacheSyncedLabel)", systemImage: "wifi.slash")
                        .font(.footnote).foregroundStyle(Theme.warning).padding(.top, Theme.Space.s)
                        .accessibilityIdentifier("tasks.offline")
                }
                if app.reminders.hasPendingSync {
                    Label("\(app.reminders.pendingActions.count) change(s) pending sync", systemImage: "arrow.triangle.2.circlepath")
                        .font(.footnote).foregroundStyle(Theme.warning).padding(.top, Theme.Space.s)
                }
                content
            }
            .navigationTitle("Tasks")
            .searchable(text: $model.search, prompt: "Search")
            .navigationDestination(for: TaskDTO.self) { TaskDetailView(taskId: $0.id) }
            .navigationDestination(for: String.self) { TaskDetailView(taskId: $0) }
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button { model.showEditor = true } label: { Image(systemName: "plus") }
                        .accessibilityLabel("Add task")
                }
                if !model.projects.isEmpty {
                    ToolbarItem(placement: .secondaryAction) {
                        Menu {
                            Button("All projects") { model.project = nil }
                            ForEach(model.projects) { p in
                                Button { model.project = p.name } label: {
                                    Label("\(p.name) (\(p.open))", systemImage: model.project == p.name ? "checkmark" : "folder")
                                }
                            }
                        } label: { Label(model.project ?? "Projects", systemImage: "folder") }
                    }
                }
            }
            .task(id: app.reminders.changeToken) { model.projects = (try? await app.api?.projects()) ?? [] }
            .sheet(isPresented: $model.showEditor, onDismiss: { Task { await model.load(app) } }) { TaskEditorView(existing: nil) }
            .task(id: "\(model.filter.rawValue)-\(app.reminders.changeToken)") { await model.load(app) }
            .refreshable { await app.reminders.sync(reason: "pull"); await model.load(app) }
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
        case .loaded(let tasks) where model.visible(tasks).isEmpty:
            EmptyState("Nothing here", message: emptyMessage, systemImage: "checklist",
                       actionTitle: "Add a task") { model.showEditor = true }
        case .loaded(let tasks):
            List {
                ForEach(model.grouped(tasks), id: \.0) { group in
                    Section(group.0) {
                        ForEach(group.1) { t in
                            NavigationLink(value: t) {
                                VStack(alignment: .leading, spacing: Theme.Space.xs) {
                                    PriorityTaskCard(task: t, homeTimeZone: app.homeTimeZone) { Task { await model.toggle(t, app) } }
                                    ReminderSummaryLine(task: t, homeTimeZone: app.homeTimeZone)
                                    TaskTagsLine(task: t, all: tasks)
                                }
                            }
                        }
                    }
                }
                Button { model.showEditor = true } label: { Label("Add a task", systemImage: "plus") }
                    .frame(minHeight: Theme.minTapTarget)
            }
            .listStyle(.plain)
        }
    }

    private var emptyMessage: String {
        if !model.search.isEmpty { return "No tasks match “\(model.search)”." }
        switch model.filter {
        case .today: return "No tasks due today."
        case .upcoming: return "No upcoming deadlines."
        case .waiting: return "Nothing waiting or blocked."
        case .all: return "No open tasks. Add one, or ask Della in Chat."
        }
    }
}

/// "Standard reminders · 2 upcoming" / "No timed reminder".
struct ReminderSummaryLine: View {
    let task: TaskDTO
    let homeTimeZone: TimeZone
    var body: some View {
        if let s = task.reminderSummary, task.isOpen {
            Text(text(s)).font(.caption).foregroundStyle(.secondary)
        }
    }
    private func text(_ s: ReminderSummaryDTO) -> String {
        if s.muted { return "Reminders muted" }
        if s.upcomingCount == 0 { return "No timed reminder" }
        let next = s.nextFireAt.map { " · next \(DellaDates.reminderLabel($0, in: homeTimeZone))" } ?? ""
        return "\(PolicyName.label(s.policy)) · \(s.upcomingCount) upcoming\(next)"
    }
}

enum PolicyName {
    static func label(_ slug: String?) -> String {
        switch slug {
        case nil: "Default reminders"
        case "minimal": "Minimal reminders"
        case "standard": "Standard reminders"
        case "high_attention": "High-attention reminders"
        case "at_deadline": "Reminder at deadline"
        case "date_only_morning": "Morning reminder"
        case "none", "date_only_none": "No reminders"
        case let s?: s
        }
    }
}

// MARK: - Task detail

struct TaskDetailView: View {
    @Environment(AppModel.self) private var app
    let taskId: String
    @State private var state: LoadState<TaskDTO> = .idle
    @State private var error: DellaError?
    @State private var busy = false
    @State private var editing = false
    @State private var addingSubtask = false

    var body: some View {
        Group {
            switch state {
            case .idle, .loading: LoadingSkeleton(rows: 5).padding()
            case .failed(.notFound):
                // Deleted, or outside this device's domains: neutral, no existence oracle.
                EmptyState("Task no longer available", message: "It may have been deleted or isn't available on this device.",
                           systemImage: "questionmark.folder")
            case .failed(let e): ErrorBanner(e.userMessage) { Task { await load() } }.padding()
            case .loaded(let t): detail(t)
            }
        }
        .navigationTitle("Task")
        .inlineNavigationTitle()
        .toolbar {
            if case .loaded(let t) = state, t.isOpen {
                ToolbarItem(placement: .primaryAction) { Button("Edit") { editing = true } }
            }
        }
        .sheet(isPresented: $editing, onDismiss: { Task { await load() } }) {
            if case .loaded(let t) = state { TaskEditorView(existing: t) }
        }
        .sheet(isPresented: $addingSubtask, onDismiss: { Task { await load() } }) {
            TaskEditorView(existing: nil, parentTaskId: taskId)
        }
        .task(id: app.reminders.changeToken) { await load() }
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
                LabeledContent("Due", value: DellaDates.fullDueLabel(t.due, homeTimeZone: app.homeTimeZone) ?? "No due date")
                if let tz = t.due.timezone, t.due.kind != .none { LabeledContent("Deadline time zone", value: tz) }
                if t.due.kind == .date { Text("Date-only deadline: no time of day was given.").font(.caption).foregroundStyle(.secondary) }
                if let src = t.dueSourceText { LabeledContent("You said", value: "“\(src)”") }
                if t.isOverdue { Label("Overdue", systemImage: "exclamationmark.circle").foregroundStyle(Theme.danger) }
                if let c = t.completedAt { LabeledContent("Completed", value: DellaDates.relative(c)) }
                if let d = t.domain { LabeledContent("Domain", value: d.capitalized) }
                LabeledContent("Version", value: String(t.version))
            }
            remindersSection(t)
            if t.project != nil || t.isHabit == true || t.locationReminder != nil {
                Section("Organize") {
                    if let p = t.project { LabeledContent("Project", value: p) }
                    if t.isHabit == true { Label("Habit", systemImage: "flame") }
                    if let l = t.locationReminder {
                        LabeledContent(l.on == "arrive" ? "When I arrive at" : "When I leave", value: l.label)
                    }
                }
            }
            if t.parentTaskId == nil {
                Section("Subtasks") {
                    ForEach(t.subtasks ?? []) { s in
                        HStack {
                            Button { Task { await toggleSub(s) } } label: {
                                Image(systemName: s.isOpen ? "circle" : "checkmark.circle.fill")
                                    .foregroundStyle(s.isOpen ? Color.secondary : Theme.accent)
                            }
                            .buttonStyle(.borderless)
                            .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                            .accessibilityLabel(s.isOpen ? "Mark \(s.title) complete" : "Reopen \(s.title)")
                            Text(s.title).strikethrough(!s.isOpen).foregroundStyle(s.isOpen ? .primary : .secondary)
                        }
                    }
                    if t.isOpen {
                        Button { addingSubtask = true } label: { Label("Add subtask", systemImage: "plus") }
                            .frame(minHeight: Theme.minTapTarget)
                            .accessibilityIdentifier("task.addSubtask")
                    }
                }
            }
            if let r = t.recurrence {
                Section("Repeat") {
                    LabeledContent("Repeats", value: r.description ?? r.freq.capitalized)
                    if let i = t.occurrenceIndex { LabeledContent("Occurrence", value: "#\(i + 1)") }
                }
            }
            Section("Origin") {
                LabeledContent("Source", value: sourceLabel(t.source.kind))
                LabeledContent("Created", value: DellaDates.relative(t.createdAt))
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
                    .disabled(busy || app.isDemo)
                    .frame(minHeight: Theme.minTapTarget)
                    .accessibilityIdentifier("task.toggle")
            } footer: {
                if t.isOpen { Text("Completing a task cancels its future reminders.") }
            }
        }
    }

    @ViewBuilder private func remindersSection(_ t: TaskDTO) -> some View {
        let rems = (t.reminders ?? []).filter { !["superseded", "cancelled", "obsolete"].contains($0.state) }
        Section {
            if !t.isOpen {
                Text("Completed: no future alerts.").foregroundStyle(.secondary)
            } else if t.notificationsMuted == true {
                Text("Reminders muted for this task.").foregroundStyle(.secondary)
            } else if rems.isEmpty {
                Text("No timed reminder scheduled.").foregroundStyle(.secondary)
            }
            ForEach(rems) { r in
                VStack(alignment: .leading, spacing: Theme.Space.xs) {
                    LabeledContent(kindLabel(r), value: DellaDates.reminderLabel(r.fireAt, in: app.homeTimeZone))
                    Text(r.stateLabel).font(.caption).foregroundStyle(r.state == "fired" ? Theme.warning : .secondary)
                    if r.isActionable, t.isOpen {
                        HStack {
                            Button("Acknowledge") {
                                Task { await app.reminders.acknowledge(reminderId: r.id, taskId: t.id, taskVersion: t.version); await load() }
                            }
                            Button("Snooze reminder 15m") {
                                Task { await app.reminders.snooze(reminderId: r.id, taskId: t.id, taskVersion: t.version); await load() }
                            }
                        }
                        .buttonStyle(.bordered).font(.caption)
                        .disabled(app.isDemo)
                    }
                }
            }
        } header: { Text("Reminders · \(PolicyName.label(t.reminderPolicy))") } footer: {
            Text("Snoozing moves one reminder, not the due date. Acknowledging means you noticed it; it doesn't complete the task.")
        }
    }

    private func kindLabel(_ r: ReminderDTO) -> String {
        switch r.kind {
        case "deadline_offset": r.offsetMinutes.map { ReminderPolicyDTO.offsetLabel($0).capitalizedFirst } ?? "Reminder"
        case "escalation": "Follow-up"
        case "snooze": "Snoozed reminder"
        case "manual": "Reminder"
        case "date_only": "Morning of the due date"
        default: "At the deadline"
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
        busy = true
        defer { busy = false }
        if t.isOpen {
            _ = await app.reminders.complete(t)
        } else if let api = app.api {
            do { _ = try await api.reopenTask(id: t.id, version: t.version, reason: "Reopened from detail"); error = nil } catch let e as DellaError { error = e } catch { self.error = .decoding }
            await app.reminders.sync(reason: "task_reopened")
        }
        await load()
    }

    private func toggleSub(_ s: TaskDTO) async {
        if s.isOpen {
            _ = await app.reminders.complete(s)
        } else if let api = app.api {
            _ = try? await api.reopenTask(id: s.id, version: s.version, reason: "Reopened from parent task")
            await app.reminders.sync(reason: "task_reopened")
        }
        await load()
    }
}

extension String {
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
}

// MARK: - Create / edit

@MainActor @Observable
final class TaskEditorModel {
    enum DueMode: Int { case none = 0, dateOnly = 1, dateTime = 2 }
    var title = ""
    var detail = ""
    var priority = 2
    var dueMode: DueMode = .dateTime
    var dueDate = Date.now.addingTimeInterval(86_400)
    var timezone = TimeZone.current.identifier
    var domain = "personal"
    var policy = "default"
    // Repeat
    var repeatFreq = "never"   // never | daily | weekly | monthly
    var repeatInterval = 1
    var repeatWeekdays: Set<Int> = []
    var monthDayRule = "last_day"
    var repeatEnd = "never"    // never | count | until
    var repeatCount = 5
    var repeatUntil = Date.now.addingTimeInterval(86_400 * 60)
    // Organize: project, subtask parent, habit, location reminder.
    var project = ""
    var parentTaskId: String?
    var isHabit = false
    var location: LocationReminderDTO?
    var knownProjects: [ProjectDTO] = []
    var policies: [ReminderPolicyDTO] = []
    var preview: ReminderPreviewDTO?
    var previewError: String?
    var error: DellaError?
    var saving = false
    // One key per editor session, so a retry after a lost response can't create a duplicate.
    let clientId = UUID()

    func populate(from t: TaskDTO?, homeTZ: String) {
        timezone = homeTZ
        guard let t else { return }
        title = t.title; detail = t.detail ?? ""; priority = t.priority; domain = t.domain ?? "personal"
        policy = t.reminderPolicy ?? "default"
        project = t.project ?? ""; parentTaskId = t.parentTaskId; isHabit = t.isHabit ?? false; location = t.locationReminder
        if let r = t.recurrence {
            repeatFreq = r.freq; repeatInterval = r.interval; repeatWeekdays = Set(r.weekdays); monthDayRule = r.monthDayRule
            if let c = r.count { repeatEnd = "count"; repeatCount = c }
            if let u = r.until, let c = DellaDates.parseDay(u),
               let d = Calendar(identifier: .gregorian).date(from: c) { repeatEnd = "until"; repeatUntil = d }
        }
        switch t.due.kind {
        case .none: dueMode = .none
        case .date:
            dueMode = .dateOnly
            timezone = t.due.timezone ?? homeTZ
            if let on = t.due.on, let c = DellaDates.parseDay(on) {
                var cal = Calendar(identifier: .gregorian); cal.timeZone = TimeZone(identifier: timezone) ?? .current
                dueDate = cal.date(from: DateComponents(year: c.year, month: c.month, day: c.day, hour: 12)) ?? dueDate
            }
        case .datetime:
            dueMode = .dateTime
            timezone = t.due.timezone ?? homeTZ
            dueDate = t.due.at.flatMap(DellaDates.parseInstant) ?? dueDate
        }
    }

    /// The date pickers show wall-clock values in the *chosen* zone, not the phone's zone.
    var zone: TimeZone { TimeZone(identifier: timezone) ?? .current }

    var due: DueDTO {
        switch dueMode {
        case .dateOnly:
            var cal = Calendar(identifier: .gregorian); cal.timeZone = zone
            let c = cal.dateComponents([.year, .month, .day], from: dueDate)
            return DueDTO(kind: .date, on: String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0), timezone: timezone)
        case .dateTime:
            return DueDTO(kind: .datetime, at: dueDate.formatted(Date.ISO8601FormatStyle(timeZone: zone)), timezone: timezone)
        case .none:
            return .none
        }
    }

    var policySlug: String? { policy == "default" ? nil : policy }

    var recurrence: RecurrenceDTO? {
        guard repeatFreq != "never", dueMode != .none else { return nil }
        var until: String?
        if repeatEnd == "until" {
            let c = Calendar(identifier: .gregorian).dateComponents([.year, .month, .day], from: repeatUntil)
            until = String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0)
        }
        return RecurrenceDTO(freq: repeatFreq, interval: repeatInterval,
                             weekdays: repeatFreq == "weekly" ? repeatWeekdays.sorted() : [],
                             monthDayRule: monthDayRule, count: repeatEnd == "count" ? repeatCount : nil, until: until)
    }
    var applicablePolicies: [ReminderPolicyDTO] {
        policies.filter { dueMode == .dateOnly ? $0.appliesTo == "date_only" : $0.appliesTo == "timed" }
    }

    func loadPolicies(_ app: AppModel) async {
        policies = (try? await app.api?.reminderPolicies()) ?? []
        knownProjects = (try? await app.api?.projects()) ?? []
    }

    func refreshPreview(_ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            preview = try await api.previewReminders(ReminderPreviewRequest(due: due, priority: priority, reminderPolicy: policySlug))
            previewError = nil
        } catch let e as DellaError {
            preview = nil
            // Invalid zone / nonexistent DST time surface here, before saving.
            previewError = e == .offline ? "Reminder times will be calculated when online." : e.userMessage
        } catch { preview = nil }
    }

    var request: TaskCreateRequest {
        TaskCreateRequest(title: title.trimmingCharacters(in: .whitespaces), detail: detail.isEmpty ? nil : detail,
                          priority: priority, due: due, securityDomain: domain, reminderPolicy: policySlug,
                          recurrence: recurrence, project: cleanProject, parentTaskId: parentTaskId,
                          isHabit: recurrence != nil && isHabit, locationReminder: location)
    }

    var cleanProject: String? {
        let p = project.trimmingCharacters(in: .whitespaces)
        return p.isEmpty ? nil : p
    }

    var canSave: Bool { !saving && !title.trimmingCharacters(in: .whitespaces).isEmpty && (previewError == nil || previewError?.hasPrefix("Reminder times will") == true) }
}

struct TaskEditorView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let existing: TaskDTO?
    /// Set when adding a subtask from a task's detail screen.
    var parentTaskId: String? = nil
    @State private var model = TaskEditorModel()
    @State private var pickingPlace = false

    private static let zones = ["America/Los_Angeles", "Asia/Kolkata", "America/New_York", "Europe/London", "UTC"]

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("What needs to get done?", text: $model.title, axis: .vertical)
                        .lineLimit(1...4)
                        .accessibilityIdentifier("editor.title")
                    TextField("Notes (optional)", text: $model.detail, axis: .vertical)
                }
                Section("Due") {
                    Picker("Due", selection: $model.dueMode) {
                        Text("Date & time").tag(TaskEditorModel.DueMode.dateTime)
                        Text("Date only").tag(TaskEditorModel.DueMode.dateOnly)
                        Text("None").tag(TaskEditorModel.DueMode.none)
                    }
                    .pickerStyle(.segmented)
                    if model.dueMode == .dateOnly {
                        DatePicker("Date", selection: $model.dueDate, displayedComponents: .date)
                            .environment(\.timeZone, model.zone)
                    }
                    if model.dueMode == .dateTime {
                        DatePicker("When", selection: $model.dueDate)
                            .environment(\.timeZone, model.zone)
                    }
                    if model.dueMode != .none {
                        Picker("Time zone", selection: $model.timezone) {
                            ForEach(zoneChoices, id: \.self) { Text($0).tag($0) }
                        }
                    }
                }
                Section {
                    Picker("Priority", selection: $model.priority) {
                        ForEach((0...4).reversed(), id: \.self) { Text(PriorityLabel.name($0)).tag($0) }
                    }
                    Picker("Category", selection: $model.domain) {
                        ForEach(app.me?.domains ?? [MeDTO.Domain(slug: "personal", label: "Personal")], id: \.slug) { Text($0.label).tag($0.slug) }
                    }
                }
                if model.dueMode != .none {
                    Section {
                        Picker("Reminders", selection: $model.policy) {
                            Text("Default").tag("default")
                            ForEach(model.applicablePolicies) { Text($0.name).tag($0.slug) }
                        }
                        reminderPreview
                    } header: { Text("Reminders") } footer: {
                        Text("These are the exact times Della will schedule. Times already in the past are skipped, never sent all at once.")
                    }
                }
                if model.dueMode != .none { repeatSection }
                organizeSection
                locationSection
                if let e = model.error { Section { ErrorBanner(e.userMessage) { Task { await save() } } } }
            }
            .macGroupedForm()
            .navigationTitle(existing == nil ? "New task" : "Edit task")
            .inlineNavigationTitle()
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { Task { await save() } }
                        .disabled(!model.canSave)
                        .accessibilityIdentifier("editor.save")
                }
            }
            .task {
                model.populate(from: existing, homeTZ: app.me?.homeTimezone ?? TimeZone.current.identifier)
                if existing == nil, let parentTaskId { model.parentTaskId = parentTaskId }
                await model.loadPolicies(app)
            }
            .sheet(isPresented: $pickingPlace) {
                LocationPickerView { place in
                    model.location = place
                    pickingPlace = false
                    #if os(iOS)
                    Task { await LocationAccess.shared.requestIfNeeded() }
                    #endif
                }
            }
            .task(id: previewKey) {
                try? await Task.sleep(for: .milliseconds(300))  // debounce typing/scrolling
                await model.refreshPreview(app)
            }
        }
    }

    @ViewBuilder private var organizeSection: some View {
        Section {
            HStack {
                TextField("Project (optional)", text: $model.project)
                    .accessibilityIdentifier("editor.project")
                if !model.knownProjects.isEmpty {
                    Menu {
                        ForEach(model.knownProjects) { p in Button(p.name) { model.project = p.name } }
                    } label: { Image(systemName: "folder") }
                        .accessibilityLabel("Choose an existing project")
                }
            }
            if model.parentTaskId != nil {
                Label("Subtask", systemImage: "arrow.turn.down.right").foregroundStyle(.secondary)
            }
            if model.recurrence != nil {
                Toggle("Track as a habit", isOn: $model.isHabit)
                    .accessibilityIdentifier("editor.habit")
            }
        } header: { Text("Organize") } footer: {
            if model.recurrence != nil { Text("Habits show a streak on Today: each on-time completion adds a day; a missed day resets it.") }
        }
    }

    @ViewBuilder private var locationSection: some View {
        Section {
            if let loc = model.location {
                LabeledContent("Place", value: loc.label)
                Picker("Remind me when I", selection: Binding(
                    get: { loc.on }, set: { model.location?.on = $0 })) {
                    Text("Arrive").tag("arrive"); Text("Leave").tag("leave")
                }
                Button("Remove place", role: .destructive) { model.location = nil }
            } else {
                Button { pickingPlace = true } label: { Label("Remind me at a place…", systemImage: "mappin.and.ellipse") }
                    .frame(minHeight: Theme.minTapTarget)
                    .accessibilityIdentifier("editor.location")
            }
        } header: { Text("Location") } footer: {
            Text("Alerts on your iPhone when you arrive or leave. Your location stays on the phone; only the place you pick is saved.")
        }
    }

    @ViewBuilder private var repeatSection: some View {
        Section {
            Picker("Repeat", selection: $model.repeatFreq) {
                Text("Never").tag("never"); Text("Daily").tag("daily"); Text("Weekly").tag("weekly"); Text("Monthly").tag("monthly")
            }
            .accessibilityIdentifier("editor.repeat")
            if model.repeatFreq != "never" {
                Stepper("Every \(model.repeatInterval) \(unit)", value: $model.repeatInterval, in: 1...12)
                if model.repeatFreq == "weekly" {
                    HStack {
                        ForEach(Array(["M", "T", "W", "T", "F", "S", "S"].enumerated()), id: \.offset) { i, d in
                            let on = model.repeatWeekdays.contains(i)
                            Button(d) { if on { model.repeatWeekdays.remove(i) } else { model.repeatWeekdays.insert(i) } }
                                .buttonStyle(.bordered).tint(on ? Theme.accent : .secondary)
                                .accessibilityLabel(Calendar.current.weekdaySymbols[(i + 1) % 7])
                                .accessibilityAddTraits(on ? .isSelected : [])
                        }
                    }
                }
                if model.repeatFreq == "monthly" {
                    Picker("Short months", selection: $model.monthDayRule) {
                        Text("Use last day").tag("last_day"); Text("Skip").tag("skip")
                    }
                }
                Picker("Ends", selection: $model.repeatEnd) {
                    Text("Never").tag("never"); Text("After a number").tag("count"); Text("On a date").tag("until")
                }
                if model.repeatEnd == "count" { Stepper("\(model.repeatCount) times", value: $model.repeatCount, in: 1...1000) }
                if model.repeatEnd == "until" { DatePicker("End date", selection: $model.repeatUntil, displayedComponents: .date) }
            }
        } header: { Text("Repeat") } footer: {
            if model.repeatFreq != "never" {
                Text("The next one is created when you complete this one. Completing one never completes the others.")
            }
        }
    }

    private var unit: String {
        switch model.repeatFreq {
        case "daily": model.repeatInterval == 1 ? "day" : "days"
        case "weekly": model.repeatInterval == 1 ? "week" : "weeks"
        default: model.repeatInterval == 1 ? "month" : "months"
        }
    }

    private var zoneChoices: [String] {
        var z = Self.zones
        for extra in [app.me?.homeTimezone, TimeZone.current.identifier, model.timezone].compactMap({ $0 }) where !z.contains(extra) {
            z.insert(extra, at: 0)
        }
        return z
    }

    private var previewKey: String { "\(model.dueMode.rawValue)|\(model.dueDate.timeIntervalSince1970)|\(model.timezone)|\(model.policy)|\(model.priority)" }

    @ViewBuilder private var reminderPreview: some View {
        if let msg = model.previewError {
            Text(msg).font(.footnote).foregroundStyle(Theme.warning)
        } else if let p = model.preview {
            if p.reminders.isEmpty {
                Text("No timed reminder scheduled").font(.footnote).foregroundStyle(.secondary)
            } else {
                Text(p.reminders.map { DellaDates.reminderLabel($0.fireAt, in: app.homeTimeZone) + ($0.escalationStage > 0 ? " (follow-up)" : "") }
                    .joined(separator: " · "))
                    .font(.footnote)
                    .accessibilityIdentifier("editor.preview")
            }
            if !p.skipped.isEmpty {
                Text("\(p.skipped.count) earlier reminder(s) skipped (already past or in quiet hours).")
                    .font(.caption).foregroundStyle(.secondary)
            }
        } else {
            ProgressView().accessibilityLabel("Calculating reminder times")
        }
    }

    private func save() async {
        guard let api = app.api else { return }
        model.saving = true
        defer { model.saving = false }
        do {
            if let t = existing {
                let r = model.request
                _ = try await api.updateTask(id: t.id, version: t.version,
                                             {
                                                 var p = TaskPatchRequest(title: r.title, detail: r.detail, priority: r.priority, due: r.due,
                                                                          securityDomain: r.securityDomain, reminderPolicy: r.reminderPolicy ?? t.reminderPolicy,
                                                                          recurrence: recurrenceChange(from: t))
                                                 p.project = .some(model.cleanProject)
                                                 p.locationReminder = .some(model.location)
                                                 p.isHabit = model.recurrence != nil && model.isHabit
                                                 return p
                                             }())
                // If-Match makes a retried edit safe: a replay after success is a visible conflict.
            } else {
                _ = try await api.createTask(model.request, idempotencyKey: "ios:\(model.clientId.uuidString.lowercased())")
            }
            await app.reminders.sync(reason: "task_saved")
            dismiss()
        } catch DellaError.offline where existing == nil {
            // Keep the text, store the request on this phone, and say it isn't on the server yet.
            await app.reminders.queueCreate(model.request, id: model.clientId)
            app.report(DellaError.offline)
            dismiss()
        } catch let e as DellaError {
            model.error = e  // entered text is preserved; Retry is offered
            app.report(e)
        } catch { model.error = .decoding }
    }
}

extension TaskEditorView {
    /// Only send `recurrence` when it changed: nil = untouched, .some(nil) = stop repeating.
    func recurrenceChange(from t: TaskDTO) -> RecurrenceDTO?? {
        let new = model.recurrence
        var old = t.recurrence
        old?.description = nil
        return new == old ? nil : .some(new)
    }
}

struct Tasks_Previews: PreviewProvider {
    static var previews: some View {
        TasksView().environment(AppModel.demo())
    }
}


/// Project, subtask-of, habit and place tags under a task row.
struct TaskTagsLine: View {
    let task: TaskDTO
    let all: [TaskDTO]
    var body: some View {
        let parent = task.parentTaskId.flatMap { id in all.first { $0.id == id }?.title }
        if task.project != nil || parent != nil || task.isHabit == true || task.locationReminder != nil {
            HStack(spacing: 8) {
                if let p = task.project { Label(p, systemImage: "folder") }
                if let parent { Label("in \(parent)", systemImage: "arrow.turn.down.right") }
                if task.isHabit == true { Label("Habit", systemImage: "flame") }
                if let l = task.locationReminder { Label(l.label, systemImage: "mappin") }
            }
            .font(.caption).foregroundStyle(.secondary).lineLimit(1)
        }
    }
}
