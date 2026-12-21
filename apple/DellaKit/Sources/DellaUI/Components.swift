import DellaCore
import SwiftUI

public struct PriorityLabel: View {
    let priority: Int
    public init(priority: Int) { self.priority = priority }
    static func name(_ p: Int) -> String {
        switch p { case 4: "Critical"; case 3: "High"; case 2: "Normal"; case 1: "Low"; default: "Someday" }
    }
    public var body: some View {
        Text("Priority: \(Self.name(priority))")
            .foregroundStyle(priority >= 3 ? Theme.warning : .secondary)
    }
}

/// A task row/card. The checkbox is a real button with its own label; no dead controls.
public struct PriorityTaskCard: View {
    let task: TaskDTO
    var homeTimeZone: TimeZone = .current
    var onToggle: (() -> Void)?

    public init(task: TaskDTO, homeTimeZone: TimeZone = .current, onToggle: (() -> Void)? = nil) {
        self.task = task; self.homeTimeZone = homeTimeZone; self.onToggle = onToggle
    }

    public var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: Theme.Space.m) {
            if let onToggle {
                Button(action: onToggle) {
                    Image(systemName: task.isOpen ? "circle" : "checkmark.circle.fill")
                        .font(.title3)
                        .foregroundStyle(task.isOpen ? Color.secondary : Theme.accent)
                        .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(task.isOpen ? "Mark \(task.title) complete" : "Reopen \(task.title)")
            }
            VStack(alignment: .leading, spacing: Theme.Space.xs) {
                HStack(alignment: .firstTextBaseline) {
                    Text(task.title)
                        .font(.body)
                        .strikethrough(!task.isOpen)
                        .foregroundStyle(task.isOpen ? .primary : .secondary)
                    Spacer(minLength: Theme.Space.s)
                    if let label = DellaDates.dueLabel(task.due, homeTimeZone: homeTimeZone) {
                        Text(label)
                            .font(.subheadline.monospacedDigit())
                            .foregroundStyle(task.isOverdue ? Theme.danger : .secondary)
                    }
                }
                HStack(spacing: Theme.Space.xs) {
                    PriorityLabel(priority: task.priority)
                    if let d = task.domain { Text("· \(d.capitalized)") }
                    if task.isOverdue { Text("· Overdue").foregroundStyle(Theme.danger) }
                }
                .font(.caption)
                .foregroundStyle(.secondary)
            }
        }
        .accessibilityElement(children: .contain)
    }
}

public struct NextEventCard: View {
    let onConnect: () -> Void
    public init(onConnect: @escaping () -> Void) { self.onConnect = onConnect }
    public var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            SectionHeader(title: "Next up")
            Text("No connected calendar yet")
                .foregroundStyle(.secondary)
            Button("Connect calendar", action: onConnect)
                .frame(minHeight: Theme.minTapTarget)
        }
        .card()
    }
}

/// Data-freshness indicator. Never implies coverage that doesn't exist.
public struct SourceStatus: View {
    public enum Freshness: Equatable { case demo, notLinked, offline, fresh(String) }
    let freshness: Freshness
    public init(_ freshness: Freshness) { self.freshness = freshness }
    public var body: some View {
        Label(text, systemImage: icon)
            .font(.caption)
            .padding(.horizontal, Theme.Space.s)
            .padding(.vertical, Theme.Space.xs)
            .background(.quaternary, in: Capsule())
            .accessibilityLabel("Data freshness: \(text)")
    }
    private var text: String {
        switch freshness {
        case .demo: "Data freshness · demo data"
        case .notLinked: "Data freshness · no sources linked"
        case .offline: "Offline · showing last loaded data"
        case .fresh(let s): "Updated \(s)"
        }
    }
    private var icon: String {
        switch freshness {
        case .offline: "wifi.slash"
        case .fresh: "checkmark.circle"
        default: "info.circle"
        }
    }
}

public struct EmptyState: View {
    let title: String
    let message: String
    let systemImage: String
    var actionTitle: String?
    var action: (() -> Void)?
    public init(_ title: String, message: String, systemImage: String, actionTitle: String? = nil, action: (() -> Void)? = nil) {
        self.title = title; self.message = message; self.systemImage = systemImage; self.actionTitle = actionTitle; self.action = action
    }
    public var body: some View {
        ContentUnavailableView {
            Label(title, systemImage: systemImage)
        } description: {
            Text(message)
        } actions: {
            if let actionTitle, let action {
                Button(actionTitle, action: action).buttonStyle(.borderedProminent).tint(Theme.accent)
            }
        }
    }
}

public struct ErrorBanner: View {
    let message: String
    var retry: (() -> Void)?
    public init(_ message: String, retry: (() -> Void)? = nil) { self.message = message; self.retry = retry }
    public var body: some View {
        HStack(alignment: .top, spacing: Theme.Space.s) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.warning).accessibilityHidden(true)
            Text(message).font(.subheadline).frame(maxWidth: .infinity, alignment: .leading)
            if let retry { Button("Retry", action: retry).frame(minHeight: Theme.minTapTarget) }
        }
        .card()
        .accessibilityElement(children: .combine)
    }
}

public struct OfflineBanner: View {
    public init() {}
    public var body: some View {
        Label("Offline. Messages you send will wait on this device.", systemImage: "wifi.slash")
            .font(.footnote)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(Theme.Space.m)
            .background(Theme.warning.opacity(0.15))
    }
}

public struct LoadingSkeleton: View {
    var rows: Int = 3
    public init(rows: Int = 3) { self.rows = rows }
    public var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.m) {
            ForEach(0..<rows, id: \.self) { _ in
                RoundedRectangle(cornerRadius: 6).fill(.quaternary).frame(height: 16)
                RoundedRectangle(cornerRadius: 6).fill(.quaternary).frame(width: 140, height: 10)
            }
        }
        .redacted(reason: .placeholder)
        .accessibilityLabel("Loading")
    }
}

/// Shown for capabilities that arrive in later gates instead of pretending they work.
public struct FeatureLaterSheet: View {
    let feature: String
    let gate: String
    let detail: String
    @Environment(\.dismiss) private var dismiss
    public init(feature: String, gate: String, detail: String) { self.feature = feature; self.gate = gate; self.detail = detail }
    public var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: Theme.Space.l) {
                Text(feature).font(.title2.bold())
                Text("Available in \(gate).").font(.headline).foregroundStyle(Theme.accent)
                Text(detail).foregroundStyle(.secondary)
                Spacer()
            }
            .padding(Theme.Space.xl)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .presentationDetents([.medium])
    }
}

public struct LaterFeature: Identifiable, Equatable, Sendable {
    public let id: String
    public let gate: String
    public let detail: String
    public static let voice = LaterFeature(id: "Voice notes", gate: "Gate B", detail: "Tap-to-record voice notes with an editable transcript. Nothing is recorded yet.")
    public static let photo = LaterFeature(id: "Photos and files", gate: "Gate B", detail: "Attach photos, screenshots and PDFs. Della will keep the original and show what it extracted.")
    public static let calendar = LaterFeature(id: "Calendar", gate: "Gate D", detail: "Read-only Google Calendar first. Della will show how fresh calendar data is and never assume it is complete.")
    public static let memorySearch = LaterFeature(id: "Memory search", gate: "Gate C", detail: "Search notes, items and documents with the source and last-confirmed time for every result.")
    public static let contacts = LaterFeature(id: "Contacts", gate: "Gate C", detail: "Della asks for Contacts access only when you turn this on, and supports limited access.")
    public static let planToday = LaterFeature(id: "Daily check-in", gate: "a later update", detail: "A morning plan and evening review built from your saved tasks, confirmed by you. Nothing is planned or marked done automatically.")
    public static let recurrence = LaterFeature(id: "Repeating tasks", gate: "a later update", detail: "Daily, weekly and monthly repeats. Until then, create each occurrence as its own task.")
}
