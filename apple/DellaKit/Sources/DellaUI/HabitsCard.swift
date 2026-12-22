import DellaCore
import SwiftUI

/// Today's habits with streaks. Tapping the circle completes today's occurrence (same path as
/// completing any task, so reminders are cancelled and the next occurrence appears).
struct HabitsCard: View {
    @Environment(AppModel.self) private var app
    @State private var habits: [HabitDTO] = []

    var body: some View {
        Group {
            if !habits.isEmpty {
                VStack(alignment: .leading, spacing: Theme.Space.s) {
                    SectionHeader(title: "Habits")
                    ForEach(habits) { h in
                        HStack(spacing: Theme.Space.s) {
                            Button { Task { await complete(h) } } label: {
                                Image(systemName: h.doneToday ? "checkmark.circle.fill" : "circle")
                                    .font(.title3)
                                    .foregroundStyle(h.doneToday ? Theme.accent : Color.secondary)
                            }
                            .buttonStyle(.borderless)
                            .disabled(h.doneToday || app.isDemo)
                            .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                            .accessibilityLabel(h.doneToday ? "\(h.task.title), done today" : "Mark \(h.task.title) done")
                            VStack(alignment: .leading, spacing: 2) {
                                Text(h.task.title)
                                Text(h.task.recurrence?.description ?? "").font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            VStack(alignment: .trailing, spacing: 2) {
                                Label("\(h.streak)", systemImage: "flame.fill")
                                    .foregroundStyle(h.streak > 0 ? Color.orange : Color.secondary)
                                    .accessibilityLabel("\(h.streak) day streak")
                                if h.best > h.streak { Text("Best \(h.best)").font(.caption2).foregroundStyle(.secondary) }
                            }
                        }
                    }
                }
                .card()
            }
        }
        .task(id: app.reminders.changeToken) { await load() }
    }

    private func load() async {
        guard let api = app.api else { return }
        habits = (try? await api.habits()) ?? habits
    }

    private func complete(_ h: HabitDTO) async {
        _ = await app.reminders.complete(h.task)
        await load()
    }
}
