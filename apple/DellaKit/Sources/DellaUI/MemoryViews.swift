import DellaCore
import SwiftUI

@MainActor @Observable
final class MemoryModel {
    var items: LoadState<[MemoryDTO]> = .idle
    var query = ""
    var results: MemorySearchDTO?
    var searching = false
    var offline = false
    var error: DellaError?

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        if items.value == nil { items = .loading }
        do { items = .loaded(try await api.memories()); offline = false; app.markOnline() } catch let e as DellaError {
            app.report(e)
            if e == .offline {
                let cached = await app.reminders.cache.memories().filter(\.isCurrent)
                if !cached.isEmpty { items = .loaded(cached); offline = true; return }
            }
            if items.value == nil || e != .offline { items = .failed(e) }
        } catch { items = .failed(.decoding) }
    }

    func search(_ app: AppModel) async {
        let q = query.trimmingCharacters(in: .whitespaces)
        guard let api = app.api, !q.isEmpty else { results = nil; return }
        searching = true
        defer { searching = false }
        do { results = try await api.searchMemories(q) } catch let e as DellaError { error = e } catch {}
    }
}

/// Memory: owner-confirmed notes with provenance, plus search across notes and documents.
struct MemoryView: View {
    @Environment(AppModel.self) private var app
    @State private var model = MemoryModel()
    @State private var adding = false

    var body: some View {
        NavigationStack {
            Group {
                if !model.query.trimmingCharacters(in: .whitespaces).isEmpty { searchResults } else { list }
            }
            .navigationTitle("Memory")
            .searchable(text: $model.query, prompt: "Search notes and documents")
            .task(id: model.query) {
                try? await Task.sleep(for: .milliseconds(300))
                await model.search(app)
            }
            .navigationDestination(for: MemoryDTO.self) { MemoryDetailView(memoryId: $0.id) }
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button { adding = true } label: { Image(systemName: "plus") }.accessibilityLabel("Add a memory")
                }
            }
            .sheet(isPresented: $adding, onDismiss: { Task { await model.load(app) } }) { MemoryEditor() }
            .task { await model.load(app) }
            .refreshable { await model.load(app) }
        }
    }

    @ViewBuilder private var list: some View {
        switch model.items {
        case .idle, .loading: LoadingSkeleton(rows: 4).padding(); Spacer()
        case .failed(let e): ErrorBanner(e.userMessage) { Task { await model.load(app) } }.padding(); Spacer()
        case .loaded(let ms) where ms.isEmpty:
            EmptyState("No memories saved yet",
                       message: "Tell Della in Chat (\"Remember the spare key is under the blue pot\") and confirm, or add one here.",
                       systemImage: "brain", actionTitle: "Add a memory") { adding = true }
        case .loaded(let ms):
            List {
                if model.offline {
                    Label("Offline · showing memories synced \(app.reminders.cacheSyncedLabel). Search needs a connection.",
                          systemImage: "wifi.slash").font(.footnote).foregroundStyle(Theme.warning)
                }
                ForEach(groups(ms), id: \.0) { g in
                    Section(g.0) { ForEach(g.1) { m in NavigationLink(value: m) { MemoryRow(memory: m) } } }
                }
            }
        }
    }

    @ViewBuilder private var searchResults: some View {
        List {
            if let r = model.results {
                if r.results.isEmpty { Text("No matches.").foregroundStyle(.secondary) }
                ForEach(r.results) { hit in
                    if let m = hit.memory {
                        NavigationLink(value: m) { MemoryRow(memory: m) }
                    } else if let d = hit.document {
                        VStack(alignment: .leading, spacing: Theme.Space.xs) {
                            Label("\(d.filename ?? "Document")\(d.page.map { " · p. \($0)" } ?? "")", systemImage: "doc.text")
                                .font(.subheadline.bold())
                            Text(highlighted(d.snippet)).font(.callout)
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
                Section { Text(r.note).font(.footnote).foregroundStyle(.secondary) }
            } else if model.searching {
                ProgressView()
            }
        }
    }

    private func groups(_ ms: [MemoryDTO]) -> [(String, [MemoryDTO])] {
        let names = ["spatial": "Where things are", "semantic": "Facts", "decision": "Decisions",
                     "procedural": "How-tos", "episodic": "Events", "prospective": "For later"]
        let g = Dictionary(grouping: ms, by: \.kind)
        return names.keys.sorted().compactMap { k in g[k].map { (names[k] ?? k, $0) } }
    }

    /// Server marks matches with «…»; render them bold.
    private func highlighted(_ s: String) -> AttributedString {
        var out = AttributedString()
        var bold = false
        var cur = ""
        func flush() { var a = AttributedString(cur); if bold { a.font = .callout.bold() }; out += a; cur = "" }
        for ch in s {
            if ch == "«" { flush(); bold = true } else if ch == "»" { flush(); bold = false } else { cur.append(ch) }
        }
        flush()
        return out
    }
}

struct MemoryRow: View {
    let memory: MemoryDTO
    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Text(memory.subject).font(.body.bold())
            Text(memory.object)
            Text("\(memory.confidenceLabel)\(memory.lastConfirmedAt.map { " · confirmed \(DellaDates.relative($0))" } ?? "")")
                .font(.caption).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
    }
}

struct MemoryDetailView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    let memoryId: String
    @State private var state: LoadState<MemoryDTO> = .idle
    @State private var correcting = false
    @State private var newValue = ""
    @State private var error: DellaError?
    @State private var confirmDelete = false

    var body: some View {
        Group {
            switch state {
            case .idle, .loading: LoadingSkeleton(rows: 4).padding()
            case .failed(.notFound): EmptyState("Memory no longer available", message: "It may have been deleted.", systemImage: "brain")
            case .failed(let e): ErrorBanner(e.userMessage) { Task { await load() } }.padding()
            case .loaded(let m): detail(m)
            }
        }
        .navigationTitle("Memory")
        .inlineNavigationTitle()
        .task { await load() }
    }

    private func detail(_ m: MemoryDTO) -> some View {
        Form {
            Section {
                Text(m.subject).font(.title3.bold())
                Text(m.object)
                if let n = m.note { Text(n).foregroundStyle(.secondary) }
            }
            Section("Provenance") {
                LabeledContent("Status", value: m.isCurrent ? m.confidenceLabel : "Replaced by a newer memory")
                if let r = m.recordedAt { LabeledContent("Recorded", value: DellaDates.relative(r)) }
                if let c = m.lastConfirmedAt { LabeledContent("Last confirmed", value: DellaDates.relative(c)) }
                LabeledContent("Source", value: m.source.messageId != nil ? "Confirmed from chat" : "Added by you")
                if let d = m.domain { LabeledContent("Domain", value: d.capitalized) }
            }
            if m.isCurrent {
                Section {
                    if correcting {
                        TextField("Correct value", text: $newValue, axis: .vertical)
                        Button("Save correction") { Task { await correct(m) } }
                            .disabled(newValue.trimmingCharacters(in: .whitespaces).isEmpty)
                    } else {
                        Button("Correct this") { newValue = m.object; correcting = true }
                        Button("Still true — confirm") { Task { await confirm(m) } }
                    }
                } footer: { Text("A correction keeps the old version in history instead of overwriting it.") }
                Section {
                    Button("Delete memory", role: .destructive) { confirmDelete = true }
                }
            }
            if let error { Section { ErrorBanner(error.userMessage) } }
        }
        .disabled(app.isDemo)
        .confirmationDialog("Delete this memory? Its text is erased; the record that it existed stays in history.",
                            isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("Delete", role: .destructive) { Task { await delete(m) } }
        }
    }

    private func load() async {
        guard let api = app.api else { return }
        do { state = .loaded(try await api.memory(id: memoryId)) } catch let e as DellaError { state = .failed(e) } catch { state = .failed(.decoding) }
    }

    private func correct(_ m: MemoryDTO) async {
        guard let api = app.api else { return }
        do { state = .loaded(try await api.correctMemory(id: m.id, MemoryCorrectRequest(object: newValue))); correcting = false; error = nil }
        catch let e as DellaError { error = e } catch {}
    }

    private func confirm(_ m: MemoryDTO) async {
        guard let api = app.api else { return }
        do { state = .loaded(try await api.confirmMemory(id: m.id)) } catch let e as DellaError { error = e } catch {}
    }

    private func delete(_ m: MemoryDTO) async {
        guard let api = app.api else { return }
        do { try await api.deleteMemory(id: m.id); dismiss() } catch let e as DellaError { error = e } catch {}
    }
}

struct MemoryEditor: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var kind = "spatial"
    @State private var subject = ""
    @State private var value = ""
    @State private var note = ""
    @State private var domain = "personal"
    @State private var error: DellaError?
    @State private var key = "ios:mem:\(UUID().uuidString.lowercased())"

    var body: some View {
        NavigationStack {
            Form {
                Picker("Type", selection: $kind) {
                    Text("Where something is").tag("spatial"); Text("Fact").tag("semantic")
                    Text("Decision").tag("decision"); Text("How-to").tag("procedural")
                }
                TextField(kind == "spatial" ? "What (e.g. spare key)" : "About", text: $subject)
                TextField(kind == "spatial" ? "Where (e.g. under the blue pot)" : "Detail", text: $value, axis: .vertical)
                TextField("Note (optional)", text: $note, axis: .vertical)
                Picker("Domain", selection: $domain) {
                    ForEach(app.me?.domains ?? [MeDTO.Domain(slug: "personal", label: "Personal")], id: \.slug) { Text($0.label).tag($0.slug) }
                }
                if let error { Section { ErrorBanner(error.userMessage) } }
            }
            .macGroupedForm()
            .navigationTitle("New memory")
            .inlineNavigationTitle()
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { Task { await save() } }
                        .disabled(subject.trimmingCharacters(in: .whitespaces).isEmpty || value.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
    }

    private func save() async {
        guard let api = app.api else { return }
        let predicate = kind == "spatial" ? "last_reported_location" : "note"
        do {
            _ = try await api.createMemory(MemoryCreateRequest(kind: kind, subject: subject, predicate: predicate, object: value,
                                                              note: note.isEmpty ? nil : note, securityDomain: domain),
                                           idempotencyKey: key)
            dismiss()
        } catch let e as DellaError { error = e } catch {}
    }
}
