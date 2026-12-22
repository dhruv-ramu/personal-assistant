import DellaCore
import SwiftUI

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
    var ai: AIStatusDTO?
    var usage: AIUsageDTO?
    var error: DellaError?

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        integrations = .loading
        do {
            async let i = api.integrations()
            async let d = api.devices()
            let (ints, devs) = try await (i, d)
            integrations = .loaded(ints)
            devices = devs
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
    @AppStorage("della.liveActivity") private var liveActivity = true

    var body: some View {
        NavigationStack {
            Form {
                Section("Device") {
                    LabeledContent(DeviceInfo.name, value: app.phase == .paired ? "Paired" : "Unpaired")
                    LabeledContent("Server", value: app.isDemo ? "Demo (none)" : app.serverURL.host() ?? "")
                }
                #if os(iOS)
                if !app.isDemo {
                    Section {
                        Toggle("Next task on Lock Screen", isOn: $liveActivity)
                            .onChange(of: liveActivity) {
                                NotificationCenter.default.post(name: .init("della.liveActivityChanged"), object: nil)
                            }
                    } footer: {
                        Text("Shows your next timed task (due within 12 hours) as a Live Activity on the Lock Screen and in the Dynamic Island. Titles are hidden if you hide details on the lock screen.")
                    }
                }
                #endif
                if let me = app.me, !app.isDemo {
                    Section {
                        LabeledContent("Home time zone", value: me.homeTimezone.replacingOccurrences(of: "_", with: " "))
                        Toggle("Follow my location", isOn: Binding(
                            get: { me.timezoneFollowsDevice ?? true },
                            set: { v in Task { await app.setFollowsDevice(v) } }))
                            .accessibilityIdentifier("settings.tzFollow")
                    } header: { Text("Time zone") } footer: {
                        Text((me.timezoneFollowsDevice ?? true)
                             ? "Della uses the time zone your iPhone or Mac is in, so date-only deadlines, quiet hours and your morning brief stay local when you travel. Timed deadlines keep their own zones."
                             : "Della keeps \(me.homeTimezone.replacingOccurrences(of: "_", with: " ")) as home even when you travel.")
                    }
                }
                Section {
                    NavigationLink {
                        NotificationSettingsView()
                    } label: {
                        LabeledContent("Notifications", value: app.reminders.permission.label)
                    }
                    .accessibilityIdentifier("settings.notifications")
                } header: { Text("Reminders") } footer: {
                    Text(app.reminders.statusLine)
                }
                Section {
                    switch model.integrations {
                    case .idle, .loading: LoadingSkeleton(rows: 3)
                    case .failed(let e): ErrorBanner(e.userMessage) { Task { await model.load(app) } }
                    case .loaded(let list):
                        ForEach(list) { i in
                            if i.provider == "google_calendar" {
                                GoogleCalendarRow(integration: i) { await model.load(app) }
                            } else {
                                LabeledContent(i.label, value: i.connected ? "Connected" : "Not connected")
                                    .accessibilityHint("Available in \(i.availableIn)")
                            }
                        }
                    }
                } header: { Text("Integrations") } footer: {
                    Text("Della shows when each source last synced and never treats stale data as current.")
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
                    Toggle("Require \(app.lock.biometryName)", isOn: Binding(
                        get: { app.lock.enabled }, set: { v in Task { await app.lock.setEnabled(v) } }))
                        .disabled(!app.lock.available || app.isDemo)
                } header: { Text("App lock") } footer: {
                    Text("Locks Della after a minute in the background. Reminder notifications still arrive; open Della to see details.")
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
