import DellaCore
import MapKit
import SwiftUI

/// Pick a place for a location reminder with Apple Maps search (no API key, nothing stored
/// except the chosen place). Searching sends the typed text to Apple Maps, like the Maps app.
struct LocationPickerView: View {
    @Environment(\.dismiss) private var dismiss
    let onPick: (LocationReminderDTO) -> Void
    @State private var query = ""
    @State private var results: [MKMapItem] = []
    @State private var searching = false
    @State private var on = "arrive"

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Picker("Remind me when I", selection: $on) {
                        Text("Arrive").tag("arrive"); Text("Leave").tag("leave")
                    }
                    .pickerStyle(.segmented)
                }
                if searching { ProgressView() }
                ForEach(results, id: \.self) { item in
                    Button {
                        let c = Self.coordinate(item)
                        onPick(LocationReminderDTO(label: item.name ?? "Place", latitude: c.latitude,
                                                   longitude: c.longitude, radiusM: 150, on: on))
                    } label: {
                        VStack(alignment: .leading) {
                            Text(item.name ?? "Place").foregroundStyle(.primary)
                            if let a = Self.address(item) { Text(a).font(.caption).foregroundStyle(.secondary) }
                        }
                    }
                }
                if !searching && results.isEmpty && query.count >= 2 {
                    Text("No places found.").foregroundStyle(.secondary)
                }
            }
            .searchable(text: $query, prompt: "Search for a place")
            .navigationTitle("Choose a place")
            .inlineNavigationTitle()
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
            .task(id: query) { await search() }
        }
        #if os(macOS)
        .frame(minWidth: 460, minHeight: 520)
        #endif
    }

    static func coordinate(_ item: MKMapItem) -> CLLocationCoordinate2D {
        if #available(iOS 26, macOS 26, *) { return item.location.coordinate }
        return item.placemark.coordinate
    }

    static func address(_ item: MKMapItem) -> String? {
        if #available(iOS 26, macOS 26, *) { return item.address?.shortAddress }
        return item.placemark.title
    }

    private func search() async {
        let q = query.trimmingCharacters(in: .whitespaces)
        guard q.count >= 2 else { results = []; return }
        try? await Task.sleep(nanoseconds: 300_000_000)
        guard !Task.isCancelled else { return }
        searching = true
        defer { searching = false }
        let req = MKLocalSearch.Request()
        req.naturalLanguageQuery = q
        results = (try? await MKLocalSearch(request: req).start().mapItems.prefix(15).map { $0 }) ?? []
    }
}
