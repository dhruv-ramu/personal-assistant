#if os(macOS)
import DellaCore
import Observation
import SwiftUI

public enum MacSection: String, Hashable, CaseIterable, Identifiable, Sendable {
    case today, inbox, upcoming, all, waiting, completed, chat, memory, people
    public var id: String { rawValue }

    var title: String {
        switch self {
        case .today: "Today"
        case .inbox: "Inbox"
        case .upcoming: "Upcoming"
        case .all: "All Tasks"
        case .waiting: "Waiting"
        case .completed: "Completed"
        case .chat: "Chat"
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
        case .chat: "bubble.left.and.bubble.right"
        case .memory: "brain"
        case .people: "person.2"
        }
    }

    var shortcut: KeyEquivalent? {
        switch self {
        case .today: "1"
        case .inbox: "2"
        case .upcoming: "3"
        case .all: "4"
        case .chat: "5"
        case .memory: "6"
        default: nil
        }
    }

    var isTaskList: Bool { [.inbox, .upcoming, .all, .waiting, .completed].contains(self) }
}

/// Window-wide navigation and command state (shared by menus, toolbar and views).
@MainActor @Observable
public final class MacNav {
    public var section: MacSection? = .today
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
public struct MacSettingsView: View {
    @Environment(AppModel.self) private var app
    public init() {}
    public var body: some View {
        Group {
            if app.phase == .paired { SettingsView() } else { Text("Pair this Mac first.").padding(40) }
        }
        .formStyle(.grouped)
        .frame(minWidth: 520, minHeight: 560)
    }
}
#endif
