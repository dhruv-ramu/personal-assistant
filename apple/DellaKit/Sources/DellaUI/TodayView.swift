import DellaCore
import SwiftUI

@MainActor @Observable
final class TodayViewModel {
    var tasks: LoadState<[TaskDTO]> = .idle
    var integrations: [IntegrationDTO] = []
    var laterFeature: LaterFeature?

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        if tasks.value == nil { tasks = .loading }
        do {
            async let open = api.tasks(view: "open")
            async let ints = api.integrations()
            let (o, i) = try await (open, ints)
            tasks = .loaded(o)
            integrations = i
            app.markOnline()
        } catch let e as DellaError {
            app.report(e)
            if tasks.value == nil || e != .offline { tasks = .failed(e) }
        } catch {
            tasks = .failed(.decoding)
        }
    }

    var attentionCount: Int { (tasks.value ?? []).filter { $0.isOverdue || $0.priority >= 3 }.count }
    var priority: [TaskDTO] { Array((tasks.value ?? []).filter(\.isOpen).prefix(3)) }
    var anySourceLinked: Bool { integrations.contains(where: \.connected) }
}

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
                    NextEventCard { model.laterFeature = .calendar }
                    priorityCard
                    captureCard
                }
                .padding(Theme.Space.l)
            }
            .background(Theme.screenBackground)
            .navigationTitle("Della")
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button(action: openSettings) { Image(systemName: "gearshape") }
                        .accessibilityLabel("Settings")
                }
            }
            .refreshable { await model.load(app) }
            .task { await model.load(app) }
            .sheet(item: $model.laterFeature) { f in FeatureLaterSheet(feature: f.id, gate: f.gate, detail: f.detail) }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Text(greeting).font(.title.bold())
            Text("\(Date.now.formatted(.dateTime.weekday(.wide))) · \(attentionText)")
                .foregroundStyle(.secondary)
            SourceStatus(app.isOffline ? .offline : app.isDemo ? .demo : model.anySourceLinked ? .fresh("recently") : .notLinked)
        }
        .accessibilityElement(children: .combine)
    }

    private var attentionText: String {
        switch model.attentionCount {
        case 0: "nothing needs attention"
        case 1: "1 item needs attention"
        default: "\(model.attentionCount) items need attention"
        }
    }

    private var greeting: String {
        let h = Calendar.current.component(.hour, from: .now)
        return h < 12 ? "Good morning." : h < 18 ? "Good afternoon." : "Good evening."
    }

    @ViewBuilder private var priorityCard: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            SectionHeader(title: "Priority tasks")
            switch model.tasks {
            case .idle, .loading:
                LoadingSkeleton(rows: 2)
            case .failed(let e):
                ErrorBanner(e.userMessage) { Task { await model.load(app) } }
            case .loaded:
                if model.priority.isEmpty {
                    Text("No open tasks. Add one in Tasks or ask in Chat.").foregroundStyle(.secondary)
                } else {
                    ForEach(model.priority) { PriorityTaskCard(task: $0, homeTimeZone: app.homeTimeZone) }
                }
            }
            Button("Open tasks", action: openTasks).frame(minHeight: Theme.minTapTarget)
        }
        .card()
    }

    private var captureCard: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            SectionHeader(title: "Capture")
            HStack(spacing: Theme.Space.s) {
                captureButton("Voice", "mic", .voice)
                captureButton("Photo", "camera", .photo)
            }
            Text("Type notes in Chat. Voice and photo capture arrive in Gate B.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .card()
    }

    private func captureButton(_ title: String, _ icon: String, _ feature: LaterFeature) -> some View {
        Button { model.laterFeature = feature } label: {
            Label(title, systemImage: icon).frame(maxWidth: .infinity, minHeight: Theme.minTapTarget)
        }
        .buttonStyle(.bordered)
        .accessibilityHint("Not available yet. Opens details.")
    }
}

struct Today_Previews: PreviewProvider {
    static var previews: some View {
        TodayView(openTasks: {}, openSettings: {}).environment(AppModel.demo())
    }
}
