import AppIntents
import DellaCore
import DellaUI
import Foundation

/// One AppModel (and so one SessionManager) per process, shared by the UI and App Intents, so two
/// session managers never rotate the same refresh token concurrently.
@MainActor
enum SharedModel {
    private static var model: AppModel?

    static func get() -> AppModel {
        if let model { return model }
        let m = DellaApp.makeModel()
        model = m
        return m
    }

    static func set(_ m: AppModel) { model = m }

    /// A ready API client, or a typed error telling the owner what to do.
    static func api() async throws -> (DellaAPI, AppModel) {
        let m = get()
        if m.phase == .launching { await m.bootstrap() }
        guard let api = m.api else { throw DellaIntentError.notPaired }
        return (api, m)
    }
}

enum DellaIntentError: Error, CustomLocalizedStringResourceConvertible {
    case notPaired, offline, failed(String)
    var localizedStringResource: LocalizedStringResource {
        switch self {
        case .notPaired: "Open Della and pair this iPhone first."
        case .offline: "Della's server isn't reachable right now. Nothing was saved."
        case .failed(let m): "\(m)"
        }
    }
}

struct AddTaskIntent: AppIntent {
    static let title: LocalizedStringResource = "Add a Della task"
    static let description = IntentDescription("Saves a task in Della, optionally with a deadline.")

    @Parameter(title: "Task") var title: String
    @Parameter(title: "Due") var due: Date?
    @Parameter(title: "Date only (no time)", default: false) var dateOnly: Bool

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let (api, model) = try await SharedModel.api()
        let tz = await MainActor.run { model.homeTimeZone }
        var dueDTO = DueDTO.none
        if let due {
            if dateOnly {
                var cal = Calendar(identifier: .gregorian); cal.timeZone = tz
                let c = cal.dateComponents([.year, .month, .day], from: due)
                dueDTO = DueDTO(kind: .date, on: String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0),
                                timezone: tz.identifier)
            } else {
                dueDTO = DueDTO(kind: .datetime, at: due.formatted(Date.ISO8601FormatStyle(timeZone: tz)), timezone: tz.identifier)
            }
        }
        do {
            let t = try await api.createTask(TaskCreateRequest(title: title, due: dueDTO),
                                             idempotencyKey: "intent:\(UUID().uuidString.lowercased())")
            await model.reminders.sync(reason: "intent_task")
            let when = DellaDates.fullDueLabel(t.due, homeTimeZone: tz).map { ", due \($0)" } ?? ""
            return .result(dialog: "Saved “\(t.title)” in Della\(when).")
        } catch DellaError.offline {
            throw DellaIntentError.offline
        } catch let e as DellaError {
            throw DellaIntentError.failed(e.userMessage)
        }
    }
}

struct DueTodayIntent: AppIntent {
    static let title: LocalizedStringResource = "What's due today in Della"
    static let description = IntentDescription("Reads overdue and due-today tasks saved in Della.")

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let (api, _) = try await SharedModel.api()
        do {
            let b = try await api.briefing()
            let titles = (b.needsAttention.map(\.task) + b.dueToday).map(\.title)
            let unique = titles.reduce(into: [String]()) { if !$0.contains($1) { $0.append($1) } }
            if unique.isEmpty { return .result(dialog: "Nothing is overdue or due today in Della.") }
            let head = unique.prefix(3).joined(separator: "; ")
            let more = unique.count > 3 ? ", and \(unique.count - 3) more" : ""
            return .result(dialog: "\(b.counts.overdue) overdue, \(b.counts.dueToday) due today: \(head)\(more).")
        } catch DellaError.offline {
            throw DellaIntentError.offline
        }
    }
}

// MARK: - More Siri phrases

/// "Ask Della …": sends the question to the one thread and reads the reply aloud when it's ready
/// (waits up to ~25 s; otherwise says it will be in the app). A real, metered AI call.
struct AskDellaIntent: AppIntent {
    static let title: LocalizedStringResource = "Ask Della"
    static let description = IntentDescription("Sends a message to Della and reads the reply.")
    @Parameter(title: "Message", requestValueDialog: "What do you want to ask Della?") var message: String

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let (api, model) = try await SharedModel.api()
        do {
            let r = try await api.submitTurn(TurnRequest(conversationId: nil, clientEventId: UUID(), text: message))
            for _ in 0..<25 {
                try await Task.sleep(nanoseconds: 1_000_000_000)
                let st = try await api.runStatus(id: r.runId)
                if ["completed", "failed", "interrupted", "cancelled", "budget_rejected"].contains(st.state) {
                    await model.thread.poll(model)
                    let body = st.assistantMessage.body.trimmingCharacters(in: .whitespacesAndNewlines)
                    if st.state == "completed", !body.isEmpty {
                        let extra = st.assistantMessage.proposal != nil ? " Open Della to confirm." : ""
                        return .result(dialog: "\(String(body.prefix(600)))\(extra)")
                    }
                    return .result(dialog: "Della couldn't answer that just now. Your message is saved in the app.")
                }
            }
            return .result(dialog: "Della is still working on it. The reply will be in your conversation.")
        } catch DellaError.offline {
            throw DellaIntentError.offline
        } catch let e as DellaError {
            throw DellaIntentError.failed(e.userMessage)
        }
    }
}

/// The soonest open task (deadline order, then priority).
private func nextOpenTask(_ api: DellaAPI) async throws -> TaskDTO? {
    let open = try await api.tasks(view: "open")  // deadline order from the server
    return open.first { $0.due.kind != .none } ?? open.first
}

struct NextTaskIntent: AppIntent {
    static let title: LocalizedStringResource = "What's next in Della"
    static let description = IntentDescription("Tells you your next task.")

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let (api, model) = try await SharedModel.api()
        do {
            guard let t = try await nextOpenTask(api) else { return .result(dialog: "You have no open tasks in Della.") }
            let tz = await MainActor.run { model.homeTimeZone }
            let when = DellaDates.fullDueLabel(t.due, homeTimeZone: tz).map { ", due \($0)" } ?? ""
            return .result(dialog: "Next up: “\(t.title)”\(when)\(t.isOverdue ? ". It's overdue" : "").")
        } catch DellaError.offline { throw DellaIntentError.offline }
    }
}

struct CompleteNextTaskIntent: AppIntent {
    static let title: LocalizedStringResource = "Mark my next Della task done"
    static let description = IntentDescription("Completes your next task after you confirm which one.")

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let (api, model) = try await SharedModel.api()
        do {
            guard let t = try await nextOpenTask(api) else { return .result(dialog: "You have no open tasks in Della.") }
            try await requestConfirmation(result: .result(dialog: "Mark “\(t.title)” done?"))
            let ok = await model.reminders.complete(t)
            return .result(dialog: ok ? "Done: “\(t.title)”." : "Saved on this iPhone; it will sync when Della's server is reachable.")
        } catch DellaError.offline { throw DellaIntentError.offline }
    }
}

struct BriefIntent: AppIntent {
    static let title: LocalizedStringResource = "Read my Della brief"
    static let description = IntentDescription("Your day in Della: overdue, due today, this week and habits.")

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let (api, _) = try await SharedModel.api()
        do {
            let b = try await api.briefing()
            var parts: [String] = []
            if b.counts.overdue > 0 { parts.append("\(b.counts.overdue) overdue") }
            parts.append(b.counts.dueToday == 0 ? "nothing due today" : "\(b.counts.dueToday) due today")
            if b.counts.next7Days > 0 { parts.append("\(b.counts.next7Days) more this week") }
            var line = parts.joined(separator: ", ").capitalizedFirstLetter + "."
            let today = b.dueToday.prefix(3).map(\.title)
            if !today.isEmpty { line += " Today: " + today.joined(separator: "; ") + "." }
            let habits = (try? await api.habits()) ?? []
            let left = habits.filter { !$0.doneToday }.map(\.task.title)
            if !left.isEmpty { line += " Habits left today: " + left.prefix(3).joined(separator: ", ") + "." }
            return .result(dialog: "\(line)")
        } catch DellaError.offline { throw DellaIntentError.offline }
    }
}

struct SnoozeLatestIntent: AppIntent {
    static let title: LocalizedStringResource = "Snooze my Della reminder"
    static let description = IntentDescription("Snoozes the most recent reminder you haven't acknowledged by 15 minutes.")

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let (api, model) = try await SharedModel.api()
        do {
            let b = try await api.briefing()
            guard let a = b.needsAttention.last(where: { $0.reminder != nil }), let r = a.reminder else {
                return .result(dialog: "There's no recent Della reminder to snooze.")
            }
            await model.reminders.snooze(reminderId: r.id, taskId: a.task.id, taskVersion: a.task.version, minutes: 15)
            return .result(dialog: "Snoozed “\(a.task.title)” for 15 minutes.")
        } catch DellaError.offline { throw DellaIntentError.offline }
    }
}

struct HabitsIntent: AppIntent {
    static let title: LocalizedStringResource = "Check my Della habits"
    static let description = IntentDescription("Reads your habit streaks and what's left today.")

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let (api, _) = try await SharedModel.api()
        do {
            let habits = try await api.habits()
            if habits.isEmpty { return .result(dialog: "You don't have any habits in Della yet.") }
            let lines = habits.prefix(4).map { h in
                "\(h.task.title): \(h.streak)-day streak\(h.doneToday ? ", done today" : "")"
            }
            return .result(dialog: "\(lines.joined(separator: ". ")).")
        } catch DellaError.offline { throw DellaIntentError.offline }
    }
}

struct OpenDellaChatIntent: AppIntent {
    static let title: LocalizedStringResource = "Message Della"
    static let description = IntentDescription("Opens your conversation with Della.")
    static let openAppWhenRun = true

    @MainActor
    func perform() async throws -> some IntentResult {
        SharedModel.get().thread.requestOpen()
        return .result()
    }
}

private extension String {
    var capitalizedFirstLetter: String { prefix(1).uppercased() + dropFirst() }
}

struct DellaShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: AddTaskIntent(), phrases: ["Add a task in \(.applicationName)", "Remind me in \(.applicationName)"],
                    shortTitle: "Add task", systemImageName: "plus.circle")
        AppShortcut(intent: DueTodayIntent(), phrases: ["What's due today in \(.applicationName)", "Check \(.applicationName)"],
                    shortTitle: "Due today", systemImageName: "checklist")
        AppShortcut(intent: AskDellaIntent(), phrases: ["Ask \(.applicationName)", "Ask \(.applicationName) a question",
                                                         "Tell \(.applicationName) something"],
                    shortTitle: "Ask Della", systemImageName: "message")
        AppShortcut(intent: NextTaskIntent(), phrases: ["What's next in \(.applicationName)", "What's my next \(.applicationName) task"],
                    shortTitle: "Next task", systemImageName: "arrow.right.circle")
        AppShortcut(intent: CompleteNextTaskIntent(), phrases: ["Mark my next \(.applicationName) task done",
                                                                 "Complete my next task in \(.applicationName)"],
                    shortTitle: "Complete next", systemImageName: "checkmark.circle")
        AppShortcut(intent: BriefIntent(), phrases: ["Read my \(.applicationName) brief", "Brief me with \(.applicationName)",
                                                      "How's my day in \(.applicationName)"],
                    shortTitle: "Brief", systemImageName: "sun.max")
        AppShortcut(intent: SnoozeLatestIntent(), phrases: ["Snooze my \(.applicationName) reminder", "Snooze \(.applicationName)"],
                    shortTitle: "Snooze", systemImageName: "zzz")
        AppShortcut(intent: HabitsIntent(), phrases: ["Check my \(.applicationName) habits", "How are my streaks in \(.applicationName)"],
                    shortTitle: "Habits", systemImageName: "flame")
        AppShortcut(intent: OpenDellaChatIntent(), phrases: ["Message \(.applicationName)", "Open my \(.applicationName) chat"],
                    shortTitle: "Message Della", systemImageName: "bubble.left")
    }
}
