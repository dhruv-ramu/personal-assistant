import DellaCore
import SwiftUI

@MainActor @Observable
final class ConversationListModel {
    var items: [ConversationDTO] = []
    var state: LoadState<Bool> = .idle
    var nextCursor: String?
    var renaming: ConversationDTO?
    var renameText = ""
    var actionError: DellaError?

    func load(_ app: AppModel) async {
        guard let api = app.api else { return }
        if items.isEmpty { state = .loading }
        do {
            let page = try await api.conversations()
            items = page.items
            nextCursor = page.next
            state = .loaded(true)
            app.markOnline()
        } catch let e as DellaError {
            app.report(e)
            if items.isEmpty { state = .failed(e) }
        } catch { state = .failed(.decoding) }
    }

    func loadMore(_ app: AppModel) async {
        guard let api = app.api, let cursor = nextCursor else { return }
        nextCursor = nil
        if let page = try? await api.conversations(cursor: cursor) {
            items += page.items.filter { n in !items.contains { $0.id == n.id } }
            nextCursor = page.next
        }
    }

    func archive(_ c: ConversationDTO, _ app: AppModel) async {
        guard let api = app.api else { return }
        do {
            _ = try await api.archiveConversation(id: c.id)
            items.removeAll { $0.id == c.id }
        } catch let e as DellaError { actionError = e } catch { actionError = .decoding }
    }

    func rename(_ app: AppModel) async {
        guard let api = app.api, let c = renaming else { return }
        let title = renameText.trimmingCharacters(in: .whitespaces)
        renaming = nil
        guard !title.isEmpty else { return }
        do {
            let updated = try await api.renameConversation(id: c.id, title: title)
            if let i = items.firstIndex(where: { $0.id == c.id }) { items[i] = updated }
        } catch let e as DellaError { actionError = e } catch { actionError = .decoding }
    }
}

enum ChatRoute: Hashable { case new(UUID), existing(String) }

struct ConversationListView: View {
    @Environment(AppModel.self) private var app
    @State private var model = ConversationListModel()
    @State private var path: [ChatRoute] = []
    @State private var archiveCandidate: ConversationDTO?

    var body: some View {
        NavigationStack(path: $path) {
            content
                .navigationTitle("Chats")
                .toolbar {
                    ToolbarItem(placement: .primaryAction) {
                        Button { path.append(.new(UUID())) } label: { Label("New Chat", systemImage: "square.and.pencil") }
                    }
                }
                .navigationDestination(for: ChatRoute.self) { route in
                    switch route {
                    case .new: ConversationView(conversationId: nil)
                    case .existing(let id): ConversationView(conversationId: id)
                    }
                }
                .task { await model.load(app) }
                .refreshable { await model.load(app) }
                .onChange(of: path) { if path.isEmpty { Task { await model.load(app) } } }
                .alert("Rename chat", isPresented: Binding(get: { model.renaming != nil }, set: { if !$0 { model.renaming = nil } })) {
                    TextField("Title", text: $model.renameText)
                    Button("Save") { Task { await model.rename(app) } }
                    Button("Cancel", role: .cancel) { model.renaming = nil }
                }
                .confirmationDialog("Archive this chat?", isPresented: Binding(get: { archiveCandidate != nil }, set: { if !$0 { archiveCandidate = nil } }),
                                    titleVisibility: .visible) {
                    Button("Archive", role: .destructive) {
                        if let c = archiveCandidate { Task { await model.archive(c, app) } }
                        archiveCandidate = nil
                    }
                } message: { Text("Archived chats are kept on the server but hidden from this list.") }
        }
    }

    @ViewBuilder private var content: some View {
        switch model.state {
        case .idle, .loading:
            LoadingSkeleton(rows: 5).padding()
            Spacer()
        case .failed(let e):
            VStack { ErrorBanner(e.userMessage) { Task { await model.load(app) } }.padding(); Spacer() }
        case .loaded:
            if model.items.isEmpty {
                EmptyState("No chats yet", message: "Start a conversation with Della. Your chats are saved on your server.",
                           systemImage: "bubble.left.and.bubble.right", actionTitle: "New Chat") { path.append(.new(UUID())) }
            } else {
                List {
                    if let e = model.actionError { ErrorBanner(e.userMessage).onTapGesture { model.actionError = nil } }
                    ForEach(model.items) { c in
                        NavigationLink(value: ChatRoute.existing(c.id)) { row(c) }
                            .swipeActions {
                                Button("Archive") { archiveCandidate = c }.tint(.orange)
                                Button("Rename") { model.renameText = c.title; model.renaming = c }
                            }
                            .contextMenu {
                                Button("Rename") { model.renameText = c.title; model.renaming = c }
                                Button("Archive", role: .destructive) { archiveCandidate = c }
                            }
                            .onAppear { if c.id == model.items.last?.id { Task { await model.loadMore(app) } } }
                    }
                }
                .listStyle(.plain)
            }
        }
    }

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private func row(_ c: ConversationDTO) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            // Side by side normally; stacked at accessibility text sizes so the title isn't squeezed.
            ViewThatFits(in: .horizontal) {
                HStack {
                    Text(c.title).font(.headline).lineLimit(1).fixedSize()
                    Spacer()
                    Text(DellaDates.relative(c.updatedAt)).font(.caption).foregroundStyle(.secondary)
                }
                VStack(alignment: .leading, spacing: Theme.Space.xs) {
                    Text(c.title).font(.headline).fixedSize(horizontal: false, vertical: true)
                    Text(DellaDates.relative(c.updatedAt)).font(.caption).foregroundStyle(.secondary)
                }
            }
            if let p = c.lastMessagePreview {
                Text(p).font(.subheadline).foregroundStyle(.secondary).lineLimit(dynamicTypeSize.isAccessibilitySize ? 4 : 2)
            }
        }
        .padding(.vertical, Theme.Space.xs)
        .accessibilityElement(children: .combine)
    }
}
