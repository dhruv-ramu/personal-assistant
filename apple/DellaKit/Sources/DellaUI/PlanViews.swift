import DellaCore
import SwiftUI

/// Local calendar date in the owner's home zone, as YYYY-MM-DD.
func homeDateString(_ tz: TimeZone, _ date: Date = .now) -> String {
    var cal = Calendar(identifier: .gregorian)
    cal.timeZone = tz
    let c = cal.dateComponents([.year, .month, .day], from: date)
    return String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0)
}

@MainActor @Observable
final class PlanModel {
    var response: PlanResponseDTO?
    var openTasks: [TaskDTO] = []
    var selection: [String] = []
    var error: DellaError?
    var saving = false

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            async let r = api.plan(date: homeDateString(app.homeTimeZone))
            async let o = api.tasks(view: "open")
            (response, openTasks) = try await (r, o)
            selection = response?.plan?.taskIds ?? response?.suggested.map(\.id) ?? []
            error = nil
        } catch let e as DellaError { error = e; app.report(e) } catch { self.error = .decoding }
    }

    func toggle(_ id: String) {
        if let i = selection.firstIndex(of: id) { selection.remove(at: i) } else if selection.count < 10 { selection.append(id) }
    }

    func confirm(_ app: AppModel) async -> Bool {
        guard let api = app.api else { return false }
        saving = true
        defer { saving = false }
        do {
            response = try await api.savePlan(date: homeDateString(app.homeTimeZone), PlanRequest(taskIds: selection),
                                              version: response?.plan?.version)
            return true
        } catch let e as DellaError { error = e; return false } catch { return false }
    }

    func markReviewed(_ app: AppModel) async {
        guard let api = app.api else { return }
        response = try? await api.reviewPlan(date: homeDateString(app.homeTimeZone))
    }
}

/// Today's plan card: the owner's confirmed shortlist. Planning changes no task.
struct PlanCard: View {
    @Environment(AppModel.self) private var app
    @State private var model = PlanModel()
    @State private var sheet: String?  // "plan" | "review"

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            SectionHeader(title: "Today's plan")
            if let plan = model.response?.plan {
                ForEach(plan.tasks) { t in
                    PriorityTaskCard(task: t, homeTimeZone: app.homeTimeZone) {
                        Task { _ = await app.reminders.complete(t); await model.load(app) }
                    }
                }
                if plan.tasks.isEmpty { Text("Plan confirmed with no tasks.").foregroundStyle(.secondary) }
            } else {
                Text("No plan yet. Della can suggest a few tasks; you choose.").foregroundStyle(.secondary)
            }
            HStack {
                Button(model.response?.plan == nil ? "Plan today" : "Edit plan") { sheet = "plan" }
                Button("Evening review") { sheet = "review" }.disabled(model.response?.plan == nil)
            }
            .buttonStyle(.bordered)
            .frame(minHeight: Theme.minTapTarget)
            .disabled(app.isDemo)
        }
        .card()
        .task(id: app.reminders.changeToken) { await model.load(app) }
        .onChange(of: app.reminders.checkInRoute, initial: true) { _, route in
            guard let route else { return }
            sheet = route == "evening_review" ? "review" : "plan"
            app.reminders.checkInRoute = nil
        }
        .sheet(item: Binding(get: { sheet.map(SheetID.init) }, set: { sheet = $0?.id })) { s in
            if s.id == "plan" { PlanSheet(model: model) } else { ReviewSheet(model: model) }
        }
    }

    struct SheetID: Identifiable { let id: String }
}

struct PlanSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @Bindable var model: PlanModel

    var body: some View {
        NavigationStack {
            List {
                if let s = model.response?.suggested, !s.isEmpty {
                    Section {
                        ForEach(s) { row($0) }
                    } header: { Text("Suggested") } footer: {
                        Text(model.response?.note ?? "")
                    }
                }
                let others = model.openTasks.filter { t in !(model.response?.suggested ?? []).contains { $0.id == t.id } }
                if !others.isEmpty { Section("Other open tasks") { ForEach(others) { row($0) } } }
                if let e = model.error { Section { ErrorBanner(e.userMessage) } }
            }
            .navigationTitle("Plan today")
            .inlineNavigationTitle()
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Confirm (\(model.selection.count))") { Task { if await model.confirm(app) { dismiss() } } }
                        .disabled(model.saving)
                }
            }
        }
    }

    private func row(_ t: TaskDTO) -> some View {
        Button { model.toggle(t.id) } label: {
            HStack {
                Image(systemName: model.selection.contains(t.id) ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(model.selection.contains(t.id) ? Theme.accent : .secondary)
                    .accessibilityHidden(true)
                VStack(alignment: .leading) {
                    Text(t.title)
                    if let d = DellaDates.dueLabel(t.due, homeTimeZone: app.homeTimeZone) {
                        Text(d).font(.caption).foregroundStyle(t.isOverdue ? Theme.danger : .secondary)
                    }
                }
            }
            .frame(minHeight: Theme.minTapTarget)
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(model.selection.contains(t.id) ? .isSelected : [])
    }
}

/// Evening review: the owner ticks what they actually finished. Nothing else changes.
struct ReviewSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @Bindable var model: PlanModel

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(model.response?.plan?.tasks ?? []) { t in
                        PriorityTaskCard(task: t, homeTimeZone: app.homeTimeZone) {
                            Task { _ = await app.reminders.complete(t); await model.load(app) }
                        }
                    }
                } footer: {
                    Text("Tick only what you finished. Unfinished tasks stay as they are.")
                }
            }
            .navigationTitle("Evening review")
            .inlineNavigationTitle()
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { Task { await model.markReviewed(app); dismiss() } }
                }
            }
        }
    }
}
