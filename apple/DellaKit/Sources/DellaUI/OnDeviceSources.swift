import Contacts
import DellaCore
import EventKit
import SwiftUI

// On-device sources (Gate C/D, no server, no keys): Apple Calendar via EventKit and Apple Contacts.
// Data is read on this iPhone only and is never uploaded. Permission is requested only when the
// owner taps Connect; denial and limited access are shown as such.

@MainActor @Observable
final class CalendarSource {
    enum Access: Equatable { case notAsked, granted, denied, writeOnly }
    var access: Access = .notAsked
    var next: [EKEvent] = []
    var loadedAt: Date?
    private let store = EKEventStore()

    func refreshStatus() {
        switch EKEventStore.authorizationStatus(for: .event) {
        case .fullAccess: access = .granted
        case .writeOnly: access = .writeOnly
        case .denied, .restricted: access = .denied
        default: access = .notAsked
        }
        if access == .granted { load() }
    }

    func connect() async {
        let ok = await Self.requestAccess()
        access = ok ? .granted : .denied
        if ok { store.reset(); load() }
    }

    /// Off the main actor with its own store: EKEventStore isn't Sendable, so the main-actor store
    /// is never handed to an async call (Swift 6 strict concurrency, older compilers included).
    nonisolated private static func requestAccess() async -> Bool {
        (try? await EKEventStore().requestFullAccessToEvents()) ?? false
    }

    func load(now: Date = .now) {
        let end = now.addingTimeInterval(36 * 3600)
        let pred = store.predicateForEvents(withStart: now, end: end, calendars: nil)
        next = store.events(matching: pred).filter { !$0.isAllDay }.sorted { $0.startDate < $1.startDate }.prefix(3).map { $0 }
        loadedAt = now
    }
}

/// Today's "Next up": the next events from calendars on this iPhone (iCloud, Google accounts added
/// in iOS Settings, etc.). Says plainly when not connected or nothing is scheduled.
struct NextUpCard: View {
    @State private var cal = CalendarSource()
    @Environment(AppModel.self) private var app

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            SectionHeader(title: "Next up")
            switch cal.access {
            case .notAsked:
                Text("Show your next meetings from the calendars on this iPhone. They stay on the phone.")
                    .foregroundStyle(.secondary)
                Button("Connect iPhone calendar") { Task { await cal.connect() } }
                    .frame(minHeight: Theme.minTapTarget).disabled(app.isDemo)
            case .denied, .writeOnly:
                Text("Calendar access is off for Della. Turn it on in iOS Settings › Della › Calendars.")
                    .font(.footnote).foregroundStyle(Theme.warning)
            case .granted:
                if cal.next.isEmpty {
                    Text("Nothing on your iPhone calendars in the next 36 hours.").foregroundStyle(.secondary)
                }
                ForEach(cal.next, id: \.eventIdentifier) { e in
                    VStack(alignment: .leading) {
                        Text(e.title ?? "Busy").font(.body)
                        Text("\(e.startDate.formatted(date: .abbreviated, time: .shortened)) · \(e.calendar.title)")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    .accessibilityElement(children: .combine)
                }
                Text("From calendars on this iPhone · not sent to Della's server").font(.caption2).foregroundStyle(.secondary)
            }
        }
        .card()
        .onAppear { cal.refreshStatus() }
    }
}

@MainActor @Observable
final class ContactsSource {
    enum Access: Equatable { case notAsked, full, limited, denied }
    struct Birthday: Identifiable, Equatable {
        let id: String
        let name: String
        let next: Date
        let daysAway: Int
    }
    var access: Access = .notAsked
    var birthdays: [Birthday] = []
    /// Likely duplicates among the contacts Della can see (computed on this device only).
    var duplicates: [DuplicateGroup] = []
    private var summaries: [ContactSummary] = []
    private let store = CNContactStore()
    private static let dismissedKey = "della.people.notDuplicates"
    static let scanLimit = 5000

    func refreshStatus() {
        access = Self.map(CNContactStore.authorizationStatus(for: .contacts))
        if access == .full || access == .limited { load() }
    }

    func connect() async {
        await Self.requestAccess()
        refreshStatus()
    }

    nonisolated private static func requestAccess() async {
        _ = try? await CNContactStore().requestAccess(for: .contacts)
    }

    static func map(_ s: CNAuthorizationStatus) -> Access {
        switch s {
        case .authorized: .full
        case .denied, .restricted: .denied
        case .notDetermined: .notAsked
        default: .limited  // iOS 18 limited access: only the contacts the owner chose
        }
    }

    func load(now: Date = .now) {
        let keys = [CNContactGivenNameKey, CNContactFamilyNameKey, CNContactBirthdayKey,
                    CNContactPhoneNumbersKey, CNContactEmailAddressesKey] as [CNKeyDescriptor]
        var out: [Birthday] = []
        var people: [ContactSummary] = []
        let cal = Calendar.current
        let req = CNContactFetchRequest(keysToFetch: keys)
        try? store.enumerateContacts(with: req) { c, stop in
            let name = "\(c.givenName) \(c.familyName)".trimmingCharacters(in: .whitespaces)
            people.append(ContactSummary(id: c.identifier, name: name.isEmpty ? "Unnamed contact" : name,
                                         phones: c.phoneNumbers.map { $0.value.stringValue },
                                         emails: c.emailAddresses.map { $0.value as String }))
            if people.count >= Self.scanLimit { stop.pointee = true }  // bounded scan
            guard let b = c.birthday, let m = b.month, let d = b.day else { return }
            out.append(contentsOf: Self.nextBirthday(id: c.identifier, name: name,
                                                     month: m, day: d, now: now, calendar: cal).map { [$0] } ?? [])
        }
        birthdays = out.filter { $0.daysAway <= 30 }.sorted { $0.next < $1.next }
        summaries = people
        recomputeDuplicates()
    }

    /// "Not duplicates": remembered on this device so the group stays hidden.
    func dismiss(_ g: DuplicateGroup) {
        var set = Set(UserDefaults.standard.stringArray(forKey: Self.dismissedKey) ?? [])
        set.insert(g.id)
        UserDefaults.standard.set(Array(set), forKey: Self.dismissedKey)
        recomputeDuplicates()
    }

    private func recomputeDuplicates() {
        let dismissed = Set(UserDefaults.standard.stringArray(forKey: Self.dismissedKey) ?? [])
        duplicates = ContactDuplicates.groups(summaries, dismissed: dismissed)
    }

    static func nextBirthday(id: String, name: String, month: Int, day: Int, now: Date, calendar: Calendar) -> Birthday? {
        Birthdays.next(month: month, day: day, now: now, calendar: calendar).map {
            Birthday(id: id, name: name.isEmpty ? "Unnamed contact" : name, next: $0.date, daysAway: $0.daysAway)
        }
    }
}

struct PeopleView: View {
    @State private var contacts = ContactsSource()
    /// Merging changes the owner's real Contacts, so Della points to the Contacts app instead.
    #if os(iOS)
    static let mergeHint = "Found on this iPhone only. To merge, open the Contacts app: iOS shows “Duplicates Found” under your card. Della never changes your contacts."
    #else
    static let mergeHint = "Found on this Mac only. To merge, open Contacts and choose Card › Look for Duplicates. Della never changes your contacts."
    #endif
    @Environment(AppModel.self) private var app

    var body: some View {
        NavigationStack {
            Group {
                switch contacts.access {
                case .notAsked:
                    EmptyState("Contacts not connected",
                               message: "Della can show upcoming birthdays from your iPhone contacts. They're read on this phone only and never uploaded. iOS lets you share only some contacts.",
                               systemImage: "person.2", actionTitle: "Connect Contacts") { Task { await contacts.connect() } }
                case .denied:
                    EmptyState("Contacts access is off",
                               message: "Turn it on in iOS Settings › Della › Contacts if you want birthdays here.",
                               systemImage: "person.crop.circle.badge.xmark")
                case .full, .limited:
                    List {
                        if contacts.access == .limited {
                            Text("Limited access: only the contacts you chose are visible to Della.")
                                .font(.footnote).foregroundStyle(.secondary)
                        }
                        Section("Birthdays in the next 30 days") {
                            if contacts.birthdays.isEmpty { Text("None.").foregroundStyle(.secondary) }
                            ForEach(contacts.birthdays) { b in
                                LabeledContent(b.name, value: b.daysAway == 0 ? "Today" : b.daysAway == 1 ? "Tomorrow"
                                               : b.next.formatted(.dateTime.month(.abbreviated).day()))
                            }
                        }
                        if !contacts.duplicates.isEmpty {
                            Section {
                                ForEach(contacts.duplicates) { g in
                                    VStack(alignment: .leading, spacing: 4) {
                                        ForEach(g.contacts) { c in
                                            Text(c.name).font(.body)
                                        }
                                        Text(g.reasons.joined(separator: " · ").capitalizedFirst)
                                            .font(.caption).foregroundStyle(.secondary)
                                        Button("Not duplicates") { contacts.dismiss(g) }
                                            .font(.caption).buttonStyle(.borderless)
                                            .frame(minHeight: Theme.minTapTarget)
                                    }
                                    .accessibilityElement(children: .combine)
                                }
                            } header: { Text("Possible duplicates (\(contacts.duplicates.count))") } footer: {
                                Text(Self.mergeHint)
                            }
                        }
                        Section { Text("From contacts on this device · not sent to Della's server").font(.caption).foregroundStyle(.secondary) }
                    }
                }
            }
            .navigationTitle("People")
            .onAppear { contacts.refreshStatus() }
        }
    }
}
