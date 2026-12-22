import DellaCore
import SwiftUI

/// Today's suggestions: rule-based, each with its reason ("Why?") and explicit actions.
/// Nothing is changed unless the owner taps an action.
struct SuggestionsCard: View {
    @Environment(AppModel.self) private var app
    let openTasks: () -> Void
    @State private var data: SuggestionsDTO?
    @State private var expanded: Set<String> = []

    var body: some View {
        Group {
            if let d = data, !d.suggestions.isEmpty {
                VStack(alignment: .leading, spacing: Theme.Space.m) {
                    SectionHeader(title: "Suggestions")
                    ForEach(d.suggestions) { s in row(s) }
                    Text(d.note).font(.caption2).foregroundStyle(.secondary)
                }
                .card()
            }
        }
        .task(id: app.reminders.changeToken) { await load() }
    }

    private func row(_ s: SuggestionDTO) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Text(s.title).font(.body.bold())
            Text(s.body).font(.subheadline).foregroundStyle(.secondary)
            if expanded.contains(s.key) { Text(s.why).font(.caption).foregroundStyle(.secondary) }
            HStack {
                ForEach(s.actions, id: \.self) { a in
                    if let label = label(a) { Button(label) { Task { await act(a, s) } } }
                }
                Button("Why?") { if expanded.contains(s.key) { expanded.remove(s.key) } else { expanded.insert(s.key) } }
                Button("Dismiss") { Task { await dismiss(s) } }
            }
            .buttonStyle(.bordered).font(.caption)
            .frame(minHeight: Theme.minTapTarget)
            .disabled(app.isDemo)
        }
        .accessibilityElement(children: .contain)
    }

    private func label(_ action: String) -> String? {
        switch action {
        case "add_reminder": "Add reminder"
        case "open_task": "Open"
        case "open_tasks": "Review tasks"
        case "confirm_memory": "Still true"
        default: nil
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        data = try? await api.suggestions()
    }

    private func act(_ action: String, _ s: SuggestionDTO) async {
        guard let api = app.api else { return }
        switch action {
        case "add_reminder":
            if let t = s.task {
                _ = try? await api.updateTask(id: t.id, version: t.version, TaskPatchRequest(reminderPolicy: "minimal"))
                await app.reminders.sync(reason: "suggestion")
            }
        case "open_task":
            if let t = s.task { app.reminders.deepLinkTaskId = t.id }
        case "open_tasks":
            openTasks()
        case "confirm_memory":
            if let m = s.memoryId { _ = try? await api.confirmMemory(id: m) }
        default: break
        }
        await load()
    }

    private func dismiss(_ s: SuggestionDTO) async {
        guard let api = app.api else { return }
        try? await api.dismissSuggestion(key: s.key)
        await load()
    }
}
