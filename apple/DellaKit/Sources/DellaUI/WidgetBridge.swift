import DellaCore
import Foundation
#if canImport(WidgetKit)
import WidgetKit
#endif

/// Writes the small snapshot the home-screen widget shows (App Group container). Contains counts
/// and, only when lock-screen details are not hidden, up to three task titles. No tokens.
enum WidgetBridge {
    struct Snapshot: Codable {
        var generatedAt: Date
        var overdue: Int
        var dueToday: Int
        var unacknowledged: Int
        var titles: [String]
        var redacted: Bool
    }

    static var containerURL: URL? {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "DellaAppGroup") as? String, !group.isEmpty else { return nil }
        return FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)
    }

    static func write(briefing b: BriefingDTO, redact: Bool, now: Date = .now) {
        guard let dir = containerURL else { return }
        let titles = redact ? [] : Array((b.needsAttention.map(\.task) + b.dueToday).map(\.title)
            .reduce(into: [String]()) { if !$0.contains($1) { $0.append($1) } }.prefix(3))
        let snap = Snapshot(generatedAt: now, overdue: b.counts.overdue, dueToday: b.counts.dueToday,
                            unacknowledged: b.counts.unacknowledgedReminders, titles: titles, redacted: redact)
        let enc = JSONEncoder(); enc.dateEncodingStrategy = .iso8601
        guard let data = try? enc.encode(snap) else { return }
        #if os(iOS)
        try? data.write(to: dir.appendingPathComponent("widget-snapshot.json"), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        #else
        try? data.write(to: dir.appendingPathComponent("widget-snapshot.json"), options: [.atomic])
        #endif
        #if canImport(WidgetKit)
        WidgetCenter.shared.reloadAllTimelines()
        #endif
    }

    static func clear() {
        guard let dir = containerURL else { return }
        try? FileManager.default.removeItem(at: dir.appendingPathComponent("widget-snapshot.json"))
        #if canImport(WidgetKit)
        WidgetCenter.shared.reloadAllTimelines()
        #endif
    }
}
