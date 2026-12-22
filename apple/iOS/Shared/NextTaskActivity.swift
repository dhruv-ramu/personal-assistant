#if canImport(ActivityKit) && os(iOS)
import ActivityKit
import Foundation

/// Lock Screen / Dynamic Island "next task" Live Activity. Shared by the app (which starts and
/// updates it locally from synced tasks — no push) and the widget extension (which draws it).
/// Carries only what is shown: a title and a time. Hidden details honour lock-screen redaction.
struct NextTaskAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        var title: String
        var due: Date
        var overdue: Bool
        var moreToday: Int
    }
    var startedAt: Date
}
#endif
