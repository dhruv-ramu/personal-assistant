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
                    .overlay { if app.lock.locked { LockScreen(lock: app.lock) } }
            }
        }
        .task { if app.phase == .launching { await app.bootstrap() } }
    }
}

public enum AppTab: Hashable { case today, chat, tasks, memory, people }

struct MainTabs: View {
    @Environment(AppModel.self) private var app
    @State private var tab: AppTab = .chat
    @State private var showSettings = false
    @State private var tasksPath = NavigationPath()

    var body: some View {
        VStack(spacing: 0) {
            if app.isOffline { OfflineBanner() }
            if app.isDemo {
                Text("Demo data · not connected to a server")
                    .font(.caption.bold()).frame(maxWidth: .infinity).padding(Theme.Space.xs)
                    .background(Theme.accent.opacity(0.15))
            }
            if let message = app.reminders.banner {
                ReminderBanner(message: message) { app.reminders.banner = nil }
            }
            TabView(selection: $tab) {
                Tab("Della", systemImage: "message.fill", value: .chat) {
                    NavigationStack { ThreadView() }
                }
                .badge(app.thread.unread)
                Tab("Today", systemImage: "sun.max", value: .today) {
                    TodayView(openTasks: { tab = .tasks }, openSettings: { showSettings = true })
                }
                Tab("Tasks", systemImage: "checklist", value: .tasks) { TasksView(path: $tasksPath) }
                Tab("Memory", systemImage: "brain", value: .memory) { MemoryView() }
                Tab("People", systemImage: "person.2", value: .people) { PeopleView() }
            }
            .tint(Theme.accent)
        }
        .sheet(isPresented: $showSettings) { SettingsView() }
        // Notification tap / "Open Task": route to Task Detail (auth is already required to be here).
        .onChange(of: app.thread.openRequested) { showSettings = false; tab = .chat }
        .onChange(of: app.reminders.checkInRoute, initial: true) { _, route in
            if route != nil { showSettings = false; tab = .today }
        }
        .onChange(of: app.reminders.deepLinkTaskId, initial: true) { _, id in
            guard let id else { return }
            showSettings = false
            tab = .tasks
            tasksPath = NavigationPath([id])
            app.reminders.deepLinkTaskId = nil
        }
    }
}

/// Dismissible in-app message for reminder events and offline/pending-sync states.
struct ReminderBanner: View {
    let message: String
    let dismiss: () -> Void
    var body: some View {
        HStack(alignment: .top) {
            Image(systemName: "bell").accessibilityHidden(true)
            Text(message).font(.footnote).frame(maxWidth: .infinity, alignment: .leading)
            Button(action: dismiss) { Image(systemName: "xmark") }
                .accessibilityLabel("Dismiss")
                .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
        }
        .padding(.horizontal, Theme.Space.m)
        .background(Theme.accent.opacity(0.12))
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("reminder.banner")
    }
}

struct AppDemo_Previews: PreviewProvider {
    static var previews: some View {
        RootView().environment(AppModel.demo())
    }
}
