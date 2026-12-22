#if os(macOS)
import DellaCore
import Observation
import SwiftUI
import UserNotifications

public enum MacSection: String, Hashable, CaseIterable, Identifiable, Sendable {
    case chat, today, inbox, upcoming, all, waiting, completed, memory, people
    public var id: String { rawValue }

    var title: String {
        switch self {
        case .today: "Today"
        case .inbox: "Inbox"
        case .upcoming: "Upcoming"
        case .all: "All Tasks"
        case .waiting: "Waiting"
        case .completed: "Completed"
        case .chat: "Della"
        case .memory: "Memory"
        case .people: "People"
        }
    }

    var icon: String {
        switch self {
        case .today: "sun.max"
        case .inbox: "tray"
        case .upcoming: "calendar"
        case .all: "checklist"
        case .waiting: "hourglass"
        case .completed: "checkmark.circle"
        case .chat: "message"
        case .memory: "brain"
        case .people: "person.2"
        }
    }

    var shortcut: KeyEquivalent? {
        switch self {
        case .chat: "1"
        case .today: "2"
        case .inbox: "3"
        case .upcoming: "4"
        case .all: "5"
        case .memory: "6"
        default: nil
        }
    }

    var isTaskList: Bool { [.inbox, .upcoming, .all, .waiting, .completed].contains(self) }
}

/// Window-wide navigation and command state (shared by menus, toolbar and views).
@MainActor @Observable
public final class MacNav {
    public var section: MacSection? = .chat
    public var newTaskRequested = 0
    public var refreshRequested = 0
    public var completeSelectionRequested = 0
    public init() {}
}

/// Menu-bar commands with keyboard shortcuts.
public struct DellaCommands: Commands {
    let nav: MacNav
    let openCapture: () -> Void
    public init(nav: MacNav, openCapture: @escaping () -> Void) { self.nav = nav; self.openCapture = openCapture }

    public var body: some Commands {
        CommandGroup(replacing: .newItem) {
            Button("New Task") { nav.newTaskRequested += 1 }.keyboardShortcut("n")
            Button("Quick Capture…") { openCapture() }.keyboardShortcut("n", modifiers: [.command, .shift])
        }
        CommandMenu("Go") {
            ForEach(MacSection.allCases) { s in
                if let key = s.shortcut {
                    Button(s.title) { nav.section = s }.keyboardShortcut(key)
                } else {
                    Button(s.title) { nav.section = s }
                }
            }
        }
        CommandMenu("Task") {
            Button("Complete Selected") { nav.completeSelectionRequested += 1 }.keyboardShortcut(.return, modifiers: .command)
            Divider()
            Button("Sync Now") { nav.refreshRequested += 1 }.keyboardShortcut("r")
        }
    }
}
#endif

#if os(macOS)
/// Settings window (⌘,): the same settings as on iPhone, sized for a Mac window.
/// Messages-style notification settings for this Mac.
struct MacNotificationSettings: View {
    @Environment(AppModel.self) private var app
    @AppStorage("della.mac.reminderAlerts") private var reminderAlerts = true
    @AppStorage("della.mac.hotkey") private var hotkey = true
    @State private var status: UNAuthorizationStatus?

    var body: some View {
        Form {
            Section {
                LabeledContent("Notifications") {
                    switch status {
                    case .authorized, .provisional: Text("Allowed").foregroundStyle(.secondary)
                    case .denied: Button("Open System Settings…") { openSystemSettings() }
                    default: Button("Allow Notifications") { Task { await request() } }
                    }
                }
                Text("Della's replies arrive as banners with Reply, like Messages, while Della is running (it stays in the menu bar when you close the window). Unread replies show on the Dock icon.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section {
                Toggle("Quick Capture hotkey (⌃⌥Space)", isOn: $hotkey)
                    .onChange(of: hotkey) { NotificationCenter.default.post(name: .init("della.hotkeyChanged"), object: nil) }
                Text("Opens a capture box over any app. Selected text in any app can also go to Della from the Services menu (right-click › Services › Send to Della / Add as Della Task).")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section {
                Toggle("Reminder alerts on this Mac", isOn: $reminderAlerts)
                Text("Shows the same reminders as your iPhone, with Acknowledge and Snooze. Your iPhone stays the device Della reports reminders to. Takes effect the next time you open Della.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .task { status = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus }
    }

    private func request() async {
        _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])
        status = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
    }

    private func openSystemSettings() {
        if let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") {
            NSWorkspace.shared.open(url)
        }
    }
}

public struct MacSettingsView: View {
    @Environment(AppModel.self) private var app
    public init() {}
    public var body: some View {
        Group {
            if app.phase == .paired {
                TabView {
                    MacNotificationSettings().tabItem { Label("Notifications", systemImage: "bell.badge") }
                    SettingsView().tabItem { Label("Della", systemImage: "gearshape") }
                }
            } else { Text("Pair this Mac first.").padding(40) }
        }
        .formStyle(.grouped)
        .frame(minWidth: 520, minHeight: 560)
    }
}
#endif
