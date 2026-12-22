#if os(macOS)
import DellaCore
import SwiftUI

/// Della for Mac: a three-column window. Sidebar sections with live counts, content per section,
/// and the same server, sync cache and rules as the iPhone app.
public struct MacMainView: View {
    @Environment(AppModel.self) private var app
    @Environment(MacNav.self) private var nav
    @State private var counts: BriefingDTO.Counts?

    public init() {}

    public var body: some View {
        Group {
            switch app.phase {
            case .launching:
                ProgressView("Starting Della…")
            case .unpaired, .revoked:
                PairingView().frame(maxWidth: 520, maxHeight: 640)
            case .paired:
                split
                    .overlay { if app.lock.locked { LockScreen(lock: app.lock) } }
            }
        }
        .frame(minWidth: 900, minHeight: 560)
        .task { await app.bootstrap() }  // on the persistent container, not the transient spinner
        .formStyle(.grouped)  // Mac-native sections for every shared form (sheets inherit it)
    }

    private var split: some View {
        @Bindable var nav = nav
        return NavigationSplitView {
            List(selection: $nav.section) {
                Section("Messages") {
                    HStack(spacing: 8) {
                        DellaAvatar(size: 22)
                        Text("Della")
                    }
                    .badge(app.thread.unread)
                    .tag(MacSection.chat)
                    .accessibilityIdentifier("sidebar-della")
                }
                Section("Plan") { row(.today, badge: counts.map { $0.overdue + $0.dueToday }) }
                Section("Tasks") {
                    row(.inbox)
                    row(.upcoming, badge: counts?.next7Days)
                    row(.all)
                    row(.waiting, badge: counts?.waitingOrBlocked)
                    row(.completed)
                }
                Section("Della") {
                    row(.memory)
                    row(.people)
                }
            }
            .navigationSplitViewColumnWidth(min: 190, ideal: 210)
            .safeAreaInset(edge: .bottom) { statusFooter }
        } detail: {
            VStack(spacing: 0) {
                if app.isOffline { OfflineBanner() }
                if let message = app.reminders.banner {
                    ReminderBanner(message: message) { app.reminders.banner = nil }
                }
                detail
            }
        }
        .task(id: "\(app.reminders.changeToken)-\(nav.refreshRequested)") { await refreshCounts() }
        .onChange(of: nav.refreshRequested) { Task { await app.reminders.sync(reason: "mac_manual") } }
        .onChange(of: app.thread.openRequested) { nav.section = .chat }
    }

    private func row(_ s: MacSection, badge: Int? = nil) -> some View {
        Label(s.title, systemImage: s.icon)
            .badge(badge ?? 0)
            .tag(s)
    }

    private var statusFooter: some View {
        VStack(alignment: .leading, spacing: 2) {
            Divider()
            Label(app.isOffline ? "Offline" : "Connected to \(app.serverURL.host() ?? "server")",
                  systemImage: app.isOffline ? "wifi.slash" : "checkmark.circle")
                .font(.caption).foregroundStyle(app.isOffline ? Theme.warning : .secondary)
            Text(app.reminders.cacheSyncedAt.map { "Synced \($0.formatted(.relative(presentation: .named)))" } ?? "Not synced yet")
                .font(.caption2).foregroundStyle(.secondary)
        }
        .padding(10)
    }

    @ViewBuilder private var detail: some View {
        switch nav.section ?? .chat {
        case .today: MacTodayView()
        case .chat: ThreadView()
        case .memory: MemoryView()
        case .people: PeopleView()
        case let s: MacTaskTable(section: s).id(s)
        }
    }

    private func refreshCounts() async {
        guard let api = app.api else { return }
        if let b = try? await api.briefing() { counts = b.counts; app.markOnline() }
    }
}
#endif
