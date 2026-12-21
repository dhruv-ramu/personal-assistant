import DellaCore
import SwiftUI

public struct RootView: View {
    @Environment(AppModel.self) private var app
    public init() {}

    public var body: some View {
        Group {
            switch app.phase {
            case .launching:
                ProgressView("Starting Della…")
            case .unpaired, .revoked:
                PairingView()
            case .paired:
                MainTabs()
            }
        }
        .task { if app.phase == .launching { await app.bootstrap() } }
    }
}

public enum AppTab: Hashable { case today, chat, tasks, memory, people }

struct MainTabs: View {
    @Environment(AppModel.self) private var app
    @State private var tab: AppTab = .today
    @State private var showSettings = false

    var body: some View {
        VStack(spacing: 0) {
            if app.isOffline { OfflineBanner() }
            if app.isDemo {
                Text("Demo data · not connected to a server")
                    .font(.caption.bold()).frame(maxWidth: .infinity).padding(Theme.Space.xs)
                    .background(Theme.accent.opacity(0.15))
            }
            TabView(selection: $tab) {
                Tab("Today", systemImage: "sun.max", value: .today) {
                    TodayView(openTasks: { tab = .tasks }, openSettings: { showSettings = true })
                }
                Tab("Chat", systemImage: "bubble.left.and.bubble.right", value: .chat) { ConversationListView() }
                Tab("Tasks", systemImage: "checklist", value: .tasks) { TasksView() }
                Tab("Memory", systemImage: "brain", value: .memory) { MemoryView() }
                Tab("People", systemImage: "person.2", value: .people) { PeopleView() }
            }
            .tint(Theme.accent)
        }
        .sheet(isPresented: $showSettings) { SettingsView() }
    }
}

struct AppDemo_Previews: PreviewProvider {
    static var previews: some View {
        RootView().environment(AppModel.demo())
    }
}
