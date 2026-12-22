import ActivityKit
import DellaCore
import DellaUI
import Foundation

/// Keeps one "next task" Live Activity on the Lock Screen / Dynamic Island, updated locally
/// from the synced task cache (no push): the soonest timed task due in the next 12 hours, or one
/// that went overdue in the last 6. Ends when there is none, or when the owner turns it off in
/// Settings. Titles are hidden when "Hide details on lock screen" is on.
@MainActor
enum LiveActivityController {
    static let enabledKey = "della.liveActivity"
    static var enabled: Bool { UserDefaults.standard.object(forKey: enabledKey) as? Bool ?? true }

    static func refresh(_ model: AppModel) async {
        guard ActivityAuthorizationInfo().areActivitiesEnabled, model.phase == .paired, !model.isDemo else {
            await endAll(); return
        }
        guard enabled else { await endAll(); return }
        let now = Date()
        let tasks = await model.reminders.cache.tasks().filter { $0.isOpen && $0.due.kind == .datetime }
        let timed: [(TaskDTO, Date)] = tasks.compactMap { t in
            guard let at = t.due.at.flatMap(DellaDates.parseInstant) else { return nil }
            return (t, at)
        }
        let candidates = timed.filter { $0.1 > now.addingTimeInterval(-6 * 3600) && $0.1 < now.addingTimeInterval(12 * 3600) }
            .sorted { $0.1 < $1.1 }
        guard let (next, due) = candidates.first(where: { $0.1 >= now }) ?? candidates.last else {
            await endAll(); return
        }
        let redact = (try? await model.api?.notificationSettings())?.redactOnLockScreen ?? true
        var cal = Calendar.current; cal.timeZone = model.homeTimeZone
        let moreToday = timed.filter { $0.0.id != next.id && cal.isDate($0.1, inSameDayAs: due) && $0.1 >= now }.count
        let state = NextTaskAttributes.ContentState(title: redact ? "Next Della task" : next.title, due: due,
                                                    overdue: due < now, moreToday: moreToday)
        let content = ActivityContent(state: state, staleDate: due.addingTimeInterval(3600))
        if let current = Activity<NextTaskAttributes>.activities.first {
            await current.update(content)
            for extra in Activity<NextTaskAttributes>.activities.dropFirst() { await extra.end(nil, dismissalPolicy: .immediate) }
        } else {
            _ = try? Activity.request(attributes: NextTaskAttributes(startedAt: now), content: content)
        }
    }

    static func endAll() async {
        for a in Activity<NextTaskAttributes>.activities { await a.end(nil, dismissalPolicy: .immediate) }
    }
}
