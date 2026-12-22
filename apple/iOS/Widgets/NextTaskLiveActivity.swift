import ActivityKit
import SwiftUI
import WidgetKit

struct NextTaskLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: NextTaskAttributes.self) { context in
            HStack(spacing: 12) {
                Image(systemName: context.state.overdue ? "exclamationmark.circle.fill" : "checklist")
                    .font(.title2).foregroundStyle(context.state.overdue ? .orange : .teal)
                VStack(alignment: .leading, spacing: 2) {
                    Text(context.state.title).font(.headline).lineLimit(1)
                    HStack(spacing: 4) {
                        Text(context.state.overdue ? "Overdue since" : "Due")
                        Text(context.state.due, style: .time)
                        if context.state.moreToday > 0 { Text("· \(context.state.moreToday) more today") }
                    }
                    .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if !context.state.overdue {
                    Text(timerInterval: Date.now...max(Date.now, context.state.due), countsDown: true)
                        .font(.title3.monospacedDigit()).frame(maxWidth: 90).multilineTextAlignment(.trailing)
                }
            }
            .padding()
            .activityBackgroundTint(Color.black.opacity(0.6))
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Image(systemName: "checklist").foregroundStyle(.teal)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    Text(context.state.due, style: .time).font(.caption)
                }
                DynamicIslandExpandedRegion(.bottom) {
                    Text(context.state.title).font(.headline).lineLimit(2)
                }
            } compactLeading: {
                Image(systemName: context.state.overdue ? "exclamationmark.circle" : "checklist")
                    .foregroundStyle(context.state.overdue ? .orange : .teal)
            } compactTrailing: {
                if context.state.overdue {
                    Text("Late").font(.caption2)
                } else {
                    Text(timerInterval: Date.now...max(Date.now, context.state.due), countsDown: true)
                        .font(.caption2.monospacedDigit()).frame(maxWidth: 44)
                }
            } minimal: {
                Image(systemName: "checklist").foregroundStyle(.teal)
            }
            .widgetURL(URL(string: "della://tasks"))
        }
    }
}
