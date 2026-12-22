import SwiftUI
import UIKit
import UniformTypeIdentifiers

/// Share Extension: copies what was shared into the App Group inbox and returns immediately.
/// It never holds credentials and never talks to the server; the Della app files the item the
/// next time it runs (idempotent by item id), and says so.
final class ShareViewController: UIViewController {
    override func viewDidLoad() {
        super.viewDidLoad()
        let host = UIHostingController(rootView: ShareCard(
            onSave: { [weak self] note in Task { await self?.save(note: note) } },
            onCancel: { [weak self] in self?.extensionContext?.cancelRequest(withError: CancellationError()) }))
        addChild(host)
        host.view.frame = view.bounds
        host.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        view.addSubview(host.view)
        host.didMove(toParent: self)
    }

    private func save(note: String) async {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "DellaAppGroup") as? String,
              let root = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group) else {
            extensionContext?.cancelRequest(withError: CocoaError(.fileNoSuchFile)); return
        }
        let id = UUID().uuidString.lowercased()
        let dir = root.appendingPathComponent("inbox/\(id)", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        var texts: [String] = note.isEmpty ? [] : [note]
        var files: [String] = []
        let providers = (extensionContext?.inputItems as? [NSExtensionItem] ?? []).flatMap { $0.attachments ?? [] }
        for (i, p) in providers.prefix(5).enumerated() {
            if p.hasItemConformingToTypeIdentifier(UTType.url.identifier),
               let url = try? await p.loadItem(forTypeIdentifier: UTType.url.identifier) as? URL, !url.isFileURL {
                texts.append(url.absoluteString)
            } else if p.hasItemConformingToTypeIdentifier(UTType.plainText.identifier),
                      let s = try? await p.loadItem(forTypeIdentifier: UTType.plainText.identifier) as? String {
                texts.append(String(s.prefix(5000)))
            } else if let type = [UTType.pdf, .jpeg, .png, .heic, .image].first(where: { p.hasItemConformingToTypeIdentifier($0.identifier) }),
                      let data = await loadData(p, type) {
                let ext = type == .pdf ? "pdf" : "jpg"
                let name = "file-\(i + 1).\(ext)"
                try? data.write(to: dir.appendingPathComponent(name), options: .completeFileProtectionUntilFirstUserAuthentication)
                files.append(name)
            }
        }
        let manifest: [String: Any] = ["id": id, "created_at": ISO8601DateFormatter().string(from: .now),
                                       "texts": texts, "files": files]
        if let data = try? JSONSerialization.data(withJSONObject: manifest) {
            try? data.write(to: dir.appendingPathComponent("item.json"), options: .completeFileProtectionUntilFirstUserAuthentication)
        }
        extensionContext?.completeRequest(returningItems: nil)
    }

    private func loadData(_ p: NSItemProvider, _ type: UTType) async -> Data? {
        await withCheckedContinuation { c in
            p.loadDataRepresentation(forTypeIdentifier: type.identifier) { data, _ in
                c.resume(returning: data.flatMap { $0.count <= 20_000_000 ? $0 : nil })
            }
        }
    }
}

struct ShareCard: View {
    let onSave: (String) -> Void
    let onCancel: () -> Void
    @State private var note = ""
    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Add a note (optional)", text: $note, axis: .vertical)
                } footer: {
                    Text("Saved on this iPhone. Della adds it to your tasks as a captured item the next time you open the app.")
                }
            }
            .navigationTitle("Save to Della")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel", action: onCancel) }
                ToolbarItem(placement: .confirmationAction) { Button("Save") { onSave(note) } }
            }
        }
    }
}
