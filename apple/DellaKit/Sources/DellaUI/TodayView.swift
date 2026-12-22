import DellaCore
import SwiftUI

@MainActor @Observable
final class TodayViewModel {
    var briefing: LoadState<BriefingDTO> = .idle
    var cachedTasks: [TaskDTO]?
    var laterFeature: LaterFeature?
    var loadedAt: Date?

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        if briefing.value == nil { briefing = .loading }
        do {
            briefing = .loaded(try await api.briefing())
            cachedTasks = nil
            loadedAt = .now
            app.markOnline()
        } catch let e as DellaError {
            app.report(e)
            // Offline: keep showing the last briefing, clearly labelled as cached.
            if briefing.value == nil || e != .offline { briefing = .failed(e) }
            if e == .offline, briefing.value == nil {
                let cached = await app.reminders.cache.tasks().filter(\.isOpen)
                cachedTasks = cached.isEmpty ? nil : cached
            }
        } catch {
            briefing = .failed(.decoding)
        }
    }
}

/// Today: deterministic dashboard over tasks saved in Della. Nothing here is AI-generated, and
/// sources that are not connected say so instead of being left out silently.
struct TodayView: View {
    @Environment(AppModel.self) private var app
    @State private var model = TodayViewModel()
    let openTasks: () -> Void
    let openSettings: () -> Void

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: Theme.Space.l) {
                    header
                    content
                }
                .padding(Theme.Space.l)
            }
            .background(Theme.screenBackground)
            .navigationTitle("Della")
            .navigationDestination(for: TaskDTO.self) { TaskDetailView(taskId: $0.id) }
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button(action: openSettings) { Image(systemName: "gearshape") }
                        .accessibilityLabel("Settings")
                }
            }
            .refreshable { await app.reminders.sync(reason: "pull"); await model.load(app) }
            .task(id: app.reminders.changeToken) { await model.load(app) }
            .sheet(item: $model.laterFeature) { f in FeatureLaterSheet(feature: f.id, gate: f.gate, detail: f.detail) }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Text(Date.now.formatted(.dateTime.weekday(.wide).month(.wide).day())).font(.title2.bold())
            Label(syncLine, systemImage: syncIcon)
                .font(.caption)
                .foregroundStyle(syncWarning ? Theme.warning : .secondary)
                .accessibilityIdentifier("today.sync")
            if app.reminders.permission == .denied || app.reminders.permission == .notDetermined {
                Button {
                    openSettings()
                } label: {
                    Label(app.reminders.permission == .denied ? "iPhone alerts are off — reminders can't reach you"
                                                              : "Set up iPhone alerts", systemImage: "bell.slash")
                        .font(.footnote.bold())
                }
                .buttonStyle(.bordered).tint(Theme.warning)
                .frame(minHeight: Theme.minTapTarget)
            }
        }
        .accessibilityElement(children: .contain)
    }

    private var syncLine: String {
        if app.isDemo { return "Demo data · not connected to a server" }
        if app.isOffline {
            let when = model.loadedAt.map { $0.formatted(.relative(presentation: .named)) } ?? "earlier"
            return "Offline · showing data from \(when)"
        }
        return app.reminders.statusLine
    }
    private var syncWarning: Bool { app.isOffline || app.reminders.isStale || !app.reminders.permission.canSchedule }
    private var syncIcon: String { syncWarning ? "exclamationmark.triangle" : "checkmark.circle" }

    @ViewBuilder private var content: some View {
        switch model.briefing {
        case .idle, .loading:
            LoadingSkeleton(rows: 4).card()
        case .failed(.offline) where model.cachedTasks != nil:
            OfflineTodayCard(tasks: model.cachedTasks ?? [], syncedLabel: app.reminders.cacheSyncedLabel)
        case .failed(let e):
            ErrorBanner(e.userMessage) { Task { await model.load(app) } }
        case .loaded(let b):
            attention(b)
            SuggestionsCard(openTasks: openTasks)
            HabitsCard()
            PlanCard()
            if let cal = b.calendar, cal.status == "connected" || cal.status == "degraded" {
                GoogleEventsCard(calendar: cal)
            }
            NextUpCard()
            todayCard(b)
            upcoming(b)
            sources(b)
        }
    }

    private func attention(_ b: BriefingDTO) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            SectionHeader(title: "Needs attention (\(b.needsAttention.count))")
            if b.needsAttention.isEmpty {
                Text("Nothing overdue and no unacknowledged reminders.").foregroundStyle(.secondary)
            }
            ForEach(b.needsAttention) { item in
                AttentionRow(item: item, homeTimeZone: app.homeTimeZone)
            }
        }
        .card()
    }

    private func todayCard(_ b: BriefingDTO) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            SectionHeader(title: "Today's tasks (\(b.dueToday.count))")
            if b.dueToday.isEmpty { Text("Nothing due today.").foregroundStyle(.secondary) }
            ForEach(b.dueToday.prefix(6)) { t in
                NavigationLink(value: t) { PriorityTaskCard(task: t, homeTimeZone: app.homeTimeZone) }
                    .buttonStyle(.plain)
            }
            Button("View all tasks", action: openTasks).frame(minHeight: Theme.minTapTarget)
        }
        .card()
    }

    private func upcoming(_ b: BriefingDTO) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            SectionHeader(title: "Upcoming")
            Text("Next 7 days (\(b.counts.next7Days)) · Waiting or blocked (\(b.counts.waitingOrBlocked)) · No due date (\(b.counts.openWithoutDue))")
                .font(.subheadline).foregroundStyle(.secondary)
            ForEach(b.next7Days.prefix(3)) { t in
                NavigationLink(value: t) { PriorityTaskCard(task: t, homeTimeZone: app.homeTimeZone) }
                    .buttonStyle(.plain)
            }
        }
        .card()
    }

    private func sources(_ b: BriefingDTO) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Text(b.coverageNote).font(.footnote.bold())
            Text("Calendar, Canvas, Gmail and Slack: not connected.").font(.footnote).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("today.coverage")
    }
}

/// Today's events from the connected Google Calendar, with freshness. Read-only.
struct GoogleEventsCard: View {
    let calendar: CalendarBriefingDTO
    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            SectionHeader(title: "Google Calendar today")
            if calendar.events.isEmpty { Text("No events today.").foregroundStyle(.secondary) }
            ForEach(calendar.events) { e in
                VStack(alignment: .leading) {
                    Text(e.summary)
                    Text(e.allDayDate != nil ? "All day" : (e.startAt.flatMap(DellaDates.parseInstant)?.formatted(date: .omitted, time: .shortened) ?? ""))
                        .font(.caption).foregroundStyle(.secondary)
                }
                .accessibilityElement(children: .combine)
            }
            Text(calendar.status == "degraded" ? "Sync delayed — may be out of date" :
                 "Synced \(calendar.lastSuccessfulSyncAt.map(DellaDates.relative) ?? "recently")")
                .font(.caption2).foregroundStyle(calendar.status == "degraded" ? Theme.warning : .secondary)
        }
        .card()
    }
}

/// One "needs attention" row with real actions. Acknowledge never completes the task.
struct AttentionRow: View {
    @Environment(AppModel.self) private var app
    let item: BriefingDTO.Attention
    let homeTimeZone: TimeZone

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            NavigationLink(value: item.task) {
                HStack(alignment: .firstTextBaseline) {
                    Image(systemName: item.type == "overdue_task" ? "exclamationmark.circle.fill" : "bell.badge")
                        .foregroundStyle(item.type == "overdue_task" ? Theme.danger : Theme.warning)
                        .accessibilityHidden(true)
                    VStack(alignment: .leading) {
                        Text(item.task.title).font(.body)
                        Text(detail).font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            .buttonStyle(.plain)
            if let r = item.reminder, r.isActionable {
                HStack {
                    Button("Acknowledge") {
                        Task { await app.reminders.acknowledge(reminderId: r.id, taskId: item.task.id, taskVersion: item.task.version) }
                    }
                    Button("Snooze 15m") {
                        Task { await app.reminders.snooze(reminderId: r.id, taskId: item.task.id, taskVersion: item.task.version) }
                    }
                }
                .buttonStyle(.bordered)
                .frame(minHeight: Theme.minTapTarget)
                .disabled(app.isDemo)
            }
        }
        .accessibilityElement(children: .contain)
    }

    private var detail: String {
        if item.type == "overdue_task" {
            return "Overdue · " + (DellaDates.dueLabel(item.task.due, homeTimeZone: homeTimeZone) ?? "")
        }
        let when = item.reminder.map { DellaDates.reminderLabel($0.fireAt, in: homeTimeZone) } ?? ""
        return "\(item.label ?? "Not acknowledged") · reminder \(when)"
    }
}

/// Offline Today: last synced open tasks only. Overdue flags are as of that sync.
struct OfflineTodayCard: View {
    @Environment(AppModel.self) private var app
    let tasks: [TaskDTO]
    let syncedLabel: String

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            Label("Offline · showing tasks synced \(syncedLabel). Reminders already on this iPhone still fire.",
                  systemImage: "wifi.slash")
                .font(.footnote).foregroundStyle(Theme.warning)
                .accessibilityIdentifier("today.offline")
            let overdue = tasks.filter(\.isOverdue)
            if !overdue.isEmpty {
                SectionHeader(title: "Overdue at last sync (\(overdue.count))")
                ForEach(overdue) { PriorityTaskCard(task: $0, homeTimeZone: app.homeTimeZone) }
            }
            SectionHeader(title: "Open tasks (\(tasks.count))")
            ForEach(tasks.filter { !$0.isOverdue }.prefix(10)) { PriorityTaskCard(task: $0, homeTimeZone: app.homeTimeZone) }
        }
        .card()
    }
}

struct Today_Previews: PreviewProvider {
    static var previews: some View {
        TodayView(openTasks: {}, openSettings: {}).environment(AppModel.demo())
    }
}
