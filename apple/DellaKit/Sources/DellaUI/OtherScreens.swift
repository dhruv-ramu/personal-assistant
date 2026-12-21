import DellaCore
import SwiftUI

struct MemoryView: View {
    @State private var query = ""
    @State private var category = "All"
    @State private var later: LaterFeature?

    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: Theme.Space.l) {
                Picker("Category", selection: $category) {
                    ForEach(["All", "Ideas", "Objects", "Notes"], id: \.self) { Text($0) }
                }
                .pickerStyle(.segmented)
                .disabled(true)
                EmptyState("No memories saved yet",
                           message: "Confirmed memories from Chat are stored with their source. Search arrives in Gate C and will show title · source · last confirmed.",
                           systemImage: "brain",
                           actionTitle: "About memory search") { later = .memorySearch }
            }
            .padding()
            .navigationTitle("Memory")
            .searchable(text: $query, prompt: "Search (available in Gate C)")
            .searchDisabled()
            .sheet(item: $later) { f in FeatureLaterSheet(feature: f.id, gate: f.gate, detail: f.detail) }
        }
    }
}

struct PeopleView: View {
    @State private var later: LaterFeature?
    var body: some View {
        NavigationStack {
            EmptyState("Contacts not yet connected",
                       message: "Birthdays and follow-ups appear once you choose to connect Contacts. Della won't ask for permission until then.",
                       systemImage: "person.2",
                       actionTitle: "Learn about permissions") { later = .contacts }
                .navigationTitle("People")
                .sheet(item: $later) { f in FeatureLaterSheet(feature: f.id, gate: f.gate, detail: f.detail) }
        }
    }
}

extension View {
    @ViewBuilder func searchDisabled() -> some View {
        #if os(iOS)
        self.disabled(false)
        #else
        self
        #endif
    }
}

@MainActor @Observable
final class SettingsViewModel {
    var integrations: LoadState<[IntegrationDTO]> = .idle
    var devices: [DeviceDTO] = []
    var readiness: NotificationReadiness = .notConfigured
    var ai: AIStatusDTO?
    var usage: AIUsageDTO?
    var error: DellaError?

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        integrations = .loading
        do {
            async let i = api.integrations()
            async let d = api.devices()
            async let n = api.notificationStatus()
            let (ints, devs, notif) = try await (i, d, n)
            integrations = .loaded(ints)
            devices = devs
            readiness = await app.notifications.readiness(serverPushConfigured: notif.serverPush == "configured")
            ai = try? await api.aiStatus()
            usage = try? await api.aiUsage()
        } catch let e as DellaError { app.report(e); integrations = .failed(e) } catch { integrations = .failed(.decoding) }
    }

    func revoke(_ d: DeviceDTO, _ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            try await api.revokeDevice(id: d.id)
            if d.isCurrent { await app.signOut() } else { await load(app) }
        } catch let e as DellaError { self.error = e } catch { self.error = .decoding }
    }
}

struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var model = SettingsViewModel()
    @State private var later: LaterFeature?

    var body: some View {
        NavigationStack {
            Form {
                Section("Device") {
                    LabeledContent(DeviceInfo.name, value: app.phase == .paired ? "Paired" : "Unpaired")
                    LabeledContent("Server", value: app.isDemo ? "Demo (none)" : app.serverURL.host() ?? "")
                }
                Section {
                    switch model.integrations {
                    case .idle, .loading: LoadingSkeleton(rows: 3)
                    case .failed(let e): ErrorBanner(e.userMessage) { Task { await model.load(app) } }
                    case .loaded(let list):
                        ForEach(list) { i in
                            LabeledContent(i.label, value: i.connected ? "Connected" : "Not connected")
                                .accessibilityHint("Available in \(i.availableIn)")
                        }
                    }
                } header: { Text("Integrations") } footer: {
                    Text("Nothing is connected in this version. Della will show when each source last synced.")
                }
                Section {
                    if let ai = model.ai {
                        let lane = ai.lanes["balanced"]
                        LabeledContent("Chat model", value: lane?.ready == true
                                       ? (lane?.isMock == true ? "Development mock" : (lane?.model ?? "Configured"))
                                       : "Not configured")
                        if let lane, !lane.ready, let m = lane.message { Text(m).font(.caption).foregroundStyle(.secondary) }
                        LabeledContent("Images", value: lane?.vision == true && lane?.isMock != true ? "Supported" : (lane?.isMock == true ? "Mock (not analyzed)" : "Not available"))
                        LabeledContent("PDF text", value: "On server · no OCR")
                        LabeledContent("Voice transcription", value: ai.features.transcription.ready
                                       ? (ai.features.transcription.isMock == true ? "Mock" : "Configured") : "Not configured")
                        LabeledContent("Budget left this month", value: "$" + ai.budget.remainingMonthUsd)
                    } else {
                        LoadingSkeleton(rows: 2)
                    }
                } header: { Text("AI status") } footer: {
                    Text(model.usage?.note ?? "AI keys live only on your server; this app never sees them.")
                }
                Section {
                    LabeledContent("Device permission", value: model.readiness.label)
                    Button("Test local notification") { later = .notifications }
                } header: { Text("Notifications") } footer: {
                    Text("Reminders are recorded on the server; no notification reaches this phone until Gate B.")
                }
                Section("Privacy") {
                    NavigationLink("Device sessions") { sessions }
                    Button("Sign out", role: .destructive) { Task { await app.signOut(); dismiss() } }
                        .disabled(app.isDemo)
                }
                if let e = model.error { Section { ErrorBanner(e.userMessage) } }
            }
            .navigationTitle("Settings")
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
            .task { await model.load(app) }
            .sheet(item: $later) { f in FeatureLaterSheet(feature: f.id, gate: f.gate, detail: f.detail) }
        }
    }

    private var sessions: some View {
        List(model.devices) { d in
            VStack(alignment: .leading, spacing: Theme.Space.xs) {
                HStack {
                    Text(d.name).font(.headline)
                    if d.isCurrent { Text("This device").font(.caption).foregroundStyle(Theme.accent) }
                }
                Text(d.revokedAt == nil ? "Last seen \(d.lastSeenAt.map(DellaDates.relative) ?? "never")" : "Revoked")
                    .font(.caption).foregroundStyle(.secondary)
            }
            .swipeActions {
                if d.revokedAt == nil, !app.isDemo {
                    Button("Revoke", role: .destructive) { Task { await model.revoke(d, app) } }
                }
            }
        }
        .navigationTitle("Device sessions")
    }
}

struct Memory_Previews: PreviewProvider {
    static var previews: some View {
        MemoryView()
    }
}
struct People_Previews: PreviewProvider {
    static var previews: some View {
        PeopleView()
    }
}
struct Settings_Previews: PreviewProvider {
    static var previews: some View {
        SettingsView().environment(AppModel.demo())
    }
}
