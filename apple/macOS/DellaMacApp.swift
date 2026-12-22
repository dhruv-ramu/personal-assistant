import DellaCore
import DellaUI
import SwiftUI

/// Della menu-bar companion for the Mac: today's counts, what needs attention, and quick capture.
/// Pairs like any device (its own revocable session, Keychain-stored). Reads and writes only
/// through the same authenticated API; it never opens local files on its own.
@main
struct DellaMacApp: App {
    @State private var model: AppModel = {
        #if DEBUG
        if CommandLine.arguments.contains("-uitest-reset") { try? KeychainCredentialStore().clear() }
        #endif
        let configured = Bundle.main.object(forInfoDictionaryKey: "DellaDefaultServerURL") as? String
        let server = configured.flatMap(URL.init(string:)) ?? URL(string: "http://localhost:8000")!
        let dir = try? FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
        // The iPhone is the alert device; the Mac doesn't schedule duplicate notifications.
        return AppModel(store: KeychainCredentialStore(), defaultServerURL: server, outbox: nil,
                        notificationCenter: InMemoryNotificationCenter(permission: .denied),
                        actionQueue: ReminderActionQueue(directory: dir), cache: SyncStore(directory: dir))
    }()
    @State private var nav = MacNav()
    @Environment(\.openWindow) private var openWindow

    var body: some Scene {
        WindowGroup("Della", id: "main") {
            MacMainView()
                .environment(model)
                .environment(nav)
        }
        .defaultSize(width: 1180, height: 760)
        .commands { DellaCommands(nav: nav) { openWindow(id: "capture") } }

        Window("Quick Capture", id: "capture") {
            MacQuickCaptureView().environment(model)
        }
        .windowResizability(.contentSize)
        .defaultPosition(.top)

        Settings {
            MacSettingsView().environment(model)
        }

        MenuBarExtra("Della", systemImage: "checklist") {
            MacMenuView().environment(model).environment(nav).frame(width: 340)
        }
        .menuBarExtraStyle(.window)
    }
}

struct MacMenuView: View {
    @Environment(AppModel.self) private var app
    @State private var briefing: BriefingDTO?
    @State private var error: String?
    @State private var newTask = ""
    @State private var saved: String?
    @State private var folder = FolderIndex()
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            switch app.phase {
            case .launching:
                ProgressView().task { await app.bootstrap() }
            case .unpaired, .revoked:
                PairingView().frame(height: 460)
            case .paired:
                paired
            }
        }
        .padding(12)
    }

    @ViewBuilder private var paired: some View {
        HStack {
            Text("Della").font(.headline)
            Spacer()
            Button("Open Della") { openWindow(id: "main"); NSApp.activate() }.buttonStyle(.borderless).font(.caption)
            Button("Capture") { openWindow(id: "capture"); NSApp.activate() }.buttonStyle(.borderless).font(.caption)
            Button { Task { await load() } } label: { Image(systemName: "arrow.clockwise") }
                .buttonStyle(.borderless).help("Refresh")
        }
        if let b = briefing {
            Text("\(b.counts.overdue) overdue · \(b.counts.dueToday) due today · \(b.counts.unacknowledgedReminders) not acknowledged")
                .font(.subheadline)
            ForEach((b.needsAttention.map(\.task) + b.dueToday).prefix(6)) { t in
                HStack(alignment: .firstTextBaseline) {
                    Image(systemName: t.isOverdue ? "exclamationmark.circle" : "circle").foregroundStyle(t.isOverdue ? .red : .secondary)
                    VStack(alignment: .leading) {
                        Text(t.title).lineLimit(2)
                        if let d = DellaDates.dueLabel(t.due, homeTimeZone: app.homeTimeZone) { Text(d).font(.caption).foregroundStyle(.secondary) }
                    }
                }
            }
            Text(b.coverageNote).font(.caption2).foregroundStyle(.secondary)
        } else if let error {
            Text(error).font(.caption).foregroundStyle(.orange)
        } else {
            ProgressView()
        }
        Divider()
        HStack {
            TextField("Quick add a task…", text: $newTask).onSubmit { Task { await add() } }
            Button("Add") { Task { await add() } }.disabled(newTask.trimmingCharacters(in: .whitespaces).isEmpty)
        }
        Button("Capture clipboard as a task") { Task { await captureClipboard() } }
            .buttonStyle(.borderless).font(.caption)
        if let saved { Text(saved).font(.caption).foregroundStyle(.secondary) }
        Divider()
        VStack(alignment: .leading, spacing: 4) {
            Text("Folder on this Mac").font(.subheadline.bold())
            if let name = folder.rootName {
                Text(name).font(.caption)
                HStack {
                    Button("Rescan") { folder.scan() }
                    Button("Send \(folder.pending.count) to Della") { Task { if let api = app.api { await folder.sendPending(api: api) } } }
                        .disabled(folder.pending.isEmpty || folder.busy)
                    Button("Forget") { folder.forgetFolder() }
                }
                .buttonStyle(.borderless).font(.caption)
            } else {
                Button("Choose a folder to index…") { folder.chooseFolder() }.buttonStyle(.borderless).font(.caption)
            }
            if let s = folder.status { Text(s).font(.caption2).foregroundStyle(.secondary) }
        }
        Divider()
        HStack {
            Button("Sign out this Mac") { Task { await app.signOut() } }.buttonStyle(.borderless)
            Spacer()
            Button("Quit") { NSApplication.shared.terminate(nil) }.buttonStyle(.borderless)
        }
        .font(.caption)
        .task { await load() }
    }

    private func load() async {
        guard let api = app.api else { return }
        do { briefing = try await api.briefing(); error = nil } catch let e as DellaError {
            app.report(e); error = e.userMessage
        } catch { self.error = "Couldn't load." }
    }

    private func captureClipboard() async {
        guard let api = app.api, let text = ClipboardCapture.text(), !text.isEmpty else { saved = "Clipboard has no text."; return }
        let title = String(text.prefix(200))
        do {
            _ = try await api.createTask(TaskCreateRequest(title: title, detail: text.count > 200 ? text : nil),
                                         idempotencyKey: "mac-clip:\(UUID().uuidString.lowercased())")
            saved = "Captured clipboard as a task."
            await load()
        } catch let e as DellaError { saved = e.userMessage } catch {}
    }

    private func add() async {
        guard let api = app.api else { return }
        let title = newTask.trimmingCharacters(in: .whitespaces)
        guard !title.isEmpty else { return }
        do {
            _ = try await api.createTask(TaskCreateRequest(title: title), idempotencyKey: "mac:\(UUID().uuidString.lowercased())")
            saved = "Saved “\(title)” (no due date). Add details on your iPhone."
            newTask = ""
            await load()
        } catch let e as DellaError { saved = e.userMessage } catch {}
    }
}
