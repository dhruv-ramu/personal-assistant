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

struct DellaShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: AddTaskIntent(), phrases: ["Add a task in \(.applicationName)", "Remind me in \(.applicationName)"],
                    shortTitle: "Add task", systemImageName: "plus.circle")
        AppShortcut(intent: DueTodayIntent(), phrases: ["What's due today in \(.applicationName)", "Check \(.applicationName)"],
                    shortTitle: "Due today", systemImageName: "checklist")
    }
}
