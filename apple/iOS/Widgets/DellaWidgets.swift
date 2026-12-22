import SwiftUI
import WidgetKit

/// Home/Lock Screen widget: counts and (unless details are hidden) the next few tasks, read from a
/// snapshot the app writes to the shared App Group container after each sync. The widget never
/// talks to the server and holds no credentials.
struct DellaSnapshot: Codable {
    var generatedAt: Date
    var overdue: Int
    var dueToday: Int
    var unacknowledged: Int
    var titles: [String]   // empty when the owner hides details on the lock screen
    var redacted: Bool

    static let empty = DellaSnapshot(generatedAt: .distantPast, overdue: 0, dueToday: 0, unacknowledged: 0, titles: [], redacted: true)

    static func load() -> DellaSnapshot? {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "DellaAppGroup") as? String,
              let dir = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group),
              let data = try? Data(contentsOf: dir.appendingPathComponent("widget-snapshot.json")) else { return nil }
        let d = JSONDecoder(); d.dateDecodingStrategy = .iso8601
        return try? d.decode(DellaSnapshot.self, from: data)
    }
}

struct Entry: TimelineEntry {
    let date: Date
    let snapshot: DellaSnapshot?
}

struct Provider: TimelineProvider {
    func placeholder(in context: Context) -> Entry { Entry(date: .now, snapshot: .empty) }
    func getSnapshot(in context: Context, completion: @escaping (Entry) -> Void) {
        completion(Entry(date: .now, snapshot: DellaSnapshot.load()))
    }
    func getTimeline(in context: Context, completion: @escaping (Timeline<Entry>) -> Void) {
        // The app reloads timelines after each sync; this is only a fallback refresh.
        completion(Timeline(entries: [Entry(date: .now, snapshot: DellaSnapshot.load())],
                            policy: .after(.now.addingTimeInterval(30 * 60))))
    }
}

struct DellaWidgetView: View {
    let entry: Entry
    @Environment(\.widgetFamily) private var family

    var body: some View {
        if let s = entry.snapshot {
            VStack(alignment: .leading, spacing: 4) {
                Text("Della").font(.caption.bold()).foregroundStyle(.teal)
                Text(s.overdue > 0 ? "\(s.overdue) overdue · \(s.dueToday) today" : "\(s.dueToday) due today")
                    .font(.headline)
                if s.unacknowledged > 0 { Text("\(s.unacknowledged) not acknowledged").font(.caption) }
                if family != .systemSmall || s.titles.count <= 1 {
                    ForEach(s.titles.prefix(family == .systemSmall ? 1 : 3), id: \.self) { Text("• \($0)").font(.caption).lineLimit(1) }
                }
                Spacer(minLength: 0)
                Text("Updated \(s.generatedAt, style: .relative) ago").font(.caption2).foregroundStyle(.secondary)
            }
            .containerBackground(.fill.tertiary, for: .widget)
        } else {
            Text("Open Della to set up the widget.").font(.caption)
                .containerBackground(.fill.tertiary, for: .widget)
        }
    }
}

@main
struct DellaWidgetBundle: WidgetBundle {
    var body: some Widget {
        DellaWidgets()
        NextTaskLiveActivity()
    }
}

struct DellaWidgets: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "DellaToday", provider: Provider()) { DellaWidgetView(entry: $0) }
            .configurationDisplayName("Della Today")
            .description("Overdue and due-today counts from Della. Titles hide when you hide details on the lock screen.")
            .supportedFamilies([.systemSmall, .systemMedium, .accessoryRectangular])
    }
}
