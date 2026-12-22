import DellaCore
import SwiftUI

#if os(iOS)
import UIKit
#endif

@MainActor @Observable
final class NotificationSettingsModel {
    var prefs: NotificationPrefsDTO?
    var policies: [ReminderPolicyDTO] = []
    var error: DellaError?
    var testMessage: String?
    var saving = false

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            async let p = api.notificationSettings()
            async let pol = api.reminderPolicies()
            (prefs, policies) = try await (p, pol)
            error = nil
        } catch let e as DellaError { error = e; app.report(e) } catch { self.error = .decoding }
    }

    func update(_ app: AppModel, _ change: (inout NotificationPrefsPatch) -> Void) async {
        guard let api = app.api, let prefs else { return }
        var patch = NotificationPrefsPatch()
        change(&patch)
        saving = true
        defer { saving = false }
        do {
            self.prefs = try await api.updateNotificationSettings(version: prefs.version, patch)
            error = nil
            await app.reminders.sync(reason: "settings_changed")
        } catch let e as DellaError {
            error = e
            if case .conflict = e { await load(app) }
        } catch { self.error = .decoding }
    }

    var timedPolicies: [ReminderPolicyDTO] { policies.filter { $0.appliesTo == "timed" } }
    var dateOnlyPolicies: [ReminderPolicyDTO] { policies.filter { $0.appliesTo == "date_only" } }
}

/// Settings > Notifications. Every row reflects observed state: iOS permission as read now, the
/// last server-confirmed sync, and channels that genuinely are not configured.
struct NotificationSettingsView: View {
    @Environment(AppModel.self) private var app
    @State private var model = NotificationSettingsModel()

    private var rc: ReminderCenter { app.reminders }

    var body: some View {
        Form {
            Section {
                LabeledContent("iPhone alerts", value: rc.permission.label)
                    .accessibilityIdentifier("notif.permission")
                permissionAction
                Button("Send a local test notification") {
                    Task { model.testMessage = await rc.sendTest() }
                }
                .frame(minHeight: Theme.minTapTarget)
                .disabled(app.isDemo)
                .accessibilityIdentifier("notif.test")
                if let m = model.testMessage { Text(m).font(.footnote).foregroundStyle(.secondary) }
            } header: { Text("This iPhone") } footer: {
                Text("Della schedules real notifications on this iPhone, so they can appear when the app is closed. Focus, Do Not Disturb and iOS notification settings always take priority.")
            }

            Section("Local schedule") {
                LabeledContent("Next local alert",
                               value: rc.nextLocalFireAt.map { $0.formatted(date: .abbreviated, time: .shortened) } ?? "None scheduled")
                LabeledContent("Pending local alerts", value: rc.lastReport.map { String($0.pendingCount) } ?? "—")
                LabeledContent("Last verified sync",
                               value: rc.lastSyncAt.map { $0.formatted(.relative(presentation: .named)) } ?? "Never")
                if rc.isStale {
                    Label("Not synced in the last day. Reminders created elsewhere may be missing on this phone.",
                          systemImage: "exclamationmark.triangle").font(.footnote).foregroundStyle(Theme.warning)
                }
                if let f = rc.lastReport?.failedIds, !f.isEmpty {
                    Label("\(f.count) reminder(s) were rejected by iOS.", systemImage: "exclamationmark.triangle")
                        .font(.footnote).foregroundStyle(Theme.warning)
                }
                if rc.hasPendingSync {
                    LabeledContent("Actions waiting to sync", value: String(rc.pendingActions.count))
                }
                Button(rc.syncing ? "Syncing…" : "Sync notifications now") { Task { await rc.sync(reason: "manual") } }
                    .disabled(rc.syncing || app.isDemo)
                    .frame(minHeight: Theme.minTapTarget)
                    .accessibilityIdentifier("notif.sync")
            }

            if let prefs = model.prefs {
                Section {
                    Picker("Default for timed tasks", selection: binding(prefs.defaultTimedPolicy) { p, v in p.defaultTimedPolicy = v }) {
                        ForEach(model.timedPolicies) { Text($0.name).tag($0.slug) }
                    }
                    if let p = model.timedPolicies.first(where: { $0.slug == prefs.defaultTimedPolicy }) {
                        Text(p.summary).font(.caption).foregroundStyle(.secondary)
                    }
                    Picker("Date-only tasks", selection: binding(prefs.dateOnlyPolicy) { p, v in p.dateOnlyPolicy = v }) {
                        ForEach(model.dateOnlyPolicies) { Text($0.name).tag($0.slug) }
                    }
                    Toggle("Follow-up if not acknowledged", isOn: boolBinding(prefs.escalationEnabled) { p, v in p.escalationEnabled = v })
                } header: { Text("Reminder defaults") } footer: {
                    Text("Date-only deadlines stay date-only; a morning alert is only a notification time. Follow-ups happen at most once, only for “High attention”.")
                }
                Section {
                    Toggle("Quiet hours", isOn: boolBinding(prefs.quietHours.enabled) { p, v in p.quietEnabled = v })
                    if prefs.quietHours.enabled {
                        LabeledContent("Window", value: "\(prefs.quietHours.start)–\(prefs.quietHours.end)")
                        LabeledContent("Time zone", value: prefs.quietHours.timezone)
                        Picker("During quiet hours", selection: binding(prefs.quietHours.action) { p, v in p.quietAction = v }) {
                            Text("Move to the end").tag("defer"); Text("Skip").tag("suppress")
                        }
                        Picker("High priority", selection: binding(prefs.quietHours.highPriorityAction) { p, v in p.quietHighPriorityAction = v }) {
                            Text("Also wait").tag("defer"); Text("Allow").tag("allow")
                        }
                    }
                    Toggle("Hide details on lock screen", isOn: boolBinding(prefs.redactOnLockScreen) { p, v in p.redactOnLockScreen = v })
                } header: { Text("Quiet hours and privacy") } footer: {
                    Text("With details hidden, alerts say “Della reminder” until you open the app.")
                }
                Section {
                    Toggle("Morning plan", isOn: boolBinding(prefs.morningCheckin.enabled) { p, v in p.morningCheckinEnabled = v })
                    if prefs.morningCheckin.enabled {
                        DatePicker("Time", selection: timeBinding(prefs.morningCheckin.time) { p, v in p.morningCheckinTime = v },
                                   displayedComponents: .hourAndMinute)
                            .environment(\.timeZone, app.homeTimeZone)
                    }
                    Toggle("Evening review", isOn: boolBinding(prefs.eveningReview.enabled) { p, v in p.eveningReviewEnabled = v })
                    if prefs.eveningReview.enabled {
                        DatePicker("Time", selection: timeBinding(prefs.eveningReview.time) { p, v in p.eveningReviewTime = v },
                                   displayedComponents: .hourAndMinute)
                            .environment(\.timeZone, app.homeTimeZone)
                    }
                } header: { Text("Daily check-ins") } footer: {
                    Text("Off unless you turn them on. A check-in only opens your plan or review; it never changes tasks by itself.")
                }
                if let t = prefs.thread {
                    Section {
                        Toggle("Morning brief", isOn: boolBinding(t.briefEnabled) { p, v in p.threadBriefEnabled = v })
                        if t.briefEnabled {
                            DatePicker("Time", selection: timeBinding(t.briefTime) { p, v in p.threadBriefTime = v },
                                       displayedComponents: .hourAndMinute)
                                .environment(\.timeZone, app.homeTimeZone)
                        }
                        Toggle("Evening wrap-up", isOn: boolBinding(t.wrapEnabled) { p, v in p.threadWrapEnabled = v })
                        if t.wrapEnabled {
                            DatePicker("Time", selection: timeBinding(t.wrapTime) { p, v in p.threadWrapTime = v },
                                       displayedComponents: .hourAndMinute)
                                .environment(\.timeZone, app.homeTimeZone)
                        }
                        Toggle("Overdue nudges", isOn: boolBinding(t.nudgesEnabled) { p, v in p.threadNudgesEnabled = v })
                        Toggle("Weekly review (Sunday evening)", isOn: boolBinding(t.weeklyEnabled ?? true) { p, v in p.threadWeeklyEnabled = v })
                    } header: { Text("Messages from Della") } footer: {
                        Text("Della writes these in your conversation from your tasks. No AI is used and nothing changes until you reply. At most 3 nudges a day; quiet hours are respected.")
                    }
                }
            } else if let e = model.error {
                Section { ErrorBanner(e.userMessage) { Task { await model.load(app) } } }
            } else {
                Section { LoadingSkeleton(rows: 3) }
            }

            Section {
                LabeledContent("Remote push (APNs)", value: remoteLabel)
                LabeledContent("Cloud monitor", value: "Not deployed")
                LabeledContent("Reminder service", value: serviceLabel)
            } header: { Text("Channels") } footer: {
                Text("Without remote push, a reminder created while this phone is offline reaches it only after the next sync. If the Mac running Della sleeps, alerts already on this phone still fire.")
            }
            if let e = model.error, model.prefs != nil { Section { ErrorBanner(e.userMessage) } }
        }
        .navigationTitle("Notifications")
        .inlineNavigationTitle()
        .task {
            await rc.refreshPermission()
            await model.load(app)
        }
        .refreshable { await rc.sync(reason: "pull") ; await model.load(app) }
    }

    @ViewBuilder private var permissionAction: some View {
        switch rc.permission {
        case .notDetermined, .unknown:
            Button("Allow iPhone alerts") { Task { await rc.requestPermission() } }
                .frame(minHeight: Theme.minTapTarget)
                .accessibilityIdentifier("notif.allow")
        case .denied:
            VStack(alignment: .leading, spacing: Theme.Space.xs) {
                Text("Alerts are off for Della. Tasks still work, but nothing can alert you.")
                    .font(.footnote).foregroundStyle(Theme.warning)
                #if os(iOS)
                Button("Open iOS Settings") {
                    if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                }
                .frame(minHeight: Theme.minTapTarget)
                #endif
            }
        default:
            EmptyView()
        }
    }

    private var remoteLabel: String {
        switch rc.status?.remotePush?.status {
        case "enabled_but_not_implemented": "Enabled but not implemented"
        default: "Not configured"
        }
    }

    private var serviceLabel: String {
        switch rc.status?.reminderService?.status {
        case "ready": "Running"
        case "degraded": "Degraded"
        case "unhealthy": "Not running"
        default: "Unknown"
        }
    }

    private func binding(_ value: String, _ set: @escaping (inout NotificationPrefsPatch, String) -> Void) -> Binding<String> {
        Binding(get: { value }, set: { v in Task { await model.update(app) { set(&$0, v) } } })
    }

    /// "HH:mm" in the owner's home zone <-> a Date for the time picker.
    private func timeBinding(_ value: String, _ set: @escaping (inout NotificationPrefsPatch, String) -> Void) -> Binding<Date> {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = app.homeTimeZone
        let parts = value.split(separator: ":").compactMap { Int($0) }
        let date = cal.date(bySettingHour: parts.first ?? 8, minute: parts.last ?? 0, second: 0, of: .now) ?? .now
        return Binding(get: { date }, set: { d in
            let c = cal.dateComponents([.hour, .minute], from: d)
            let s = String(format: "%02d:%02d", c.hour ?? 0, c.minute ?? 0)
            Task { await model.update(app) { set(&$0, s) } }
        })
    }

    private func boolBinding(_ value: Bool, _ set: @escaping (inout NotificationPrefsPatch, Bool) -> Void) -> Binding<Bool> {
        Binding(get: { value }, set: { v in Task { await model.update(app) { set(&$0, v) } } })
    }
}
