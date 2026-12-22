import DellaCore
import Foundation

/// Files items left by the Share Extension in the App Group inbox: text/links become a captured
/// task; photos/PDFs are uploaded and referenced from that task. Each item's id is the
/// idempotency key, so a crash halfway through never creates duplicates. Processed items are
/// deleted; items that fail stay for the next attempt.
enum ShareInbox {
    struct Manifest: Decodable {
        let id: String
        let texts: [String]
        let files: [String]
    }

    static var inboxURL: URL? { WidgetBridge.containerURL?.appendingPathComponent("inbox", isDirectory: true) }

    static func pendingCount() -> Int {
        guard let dir = inboxURL else { return 0 }
        return ((try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []).count
    }

    /// Returns how many items were filed.
    static func process(api: DellaAPI) async -> Int {
        guard let dir = inboxURL,
              let entries = try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil) else { return 0 }
        var done = 0
        for folder in entries.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) {
            guard let data = try? Data(contentsOf: folder.appendingPathComponent("item.json")),
                  let m = try? JSONDecoder().decode(Manifest.self, from: data) else { continue }
            do {
                var lines: [String] = []
                for (i, name) in m.files.enumerated() {
                    let bytes = try Data(contentsOf: folder.appendingPathComponent(name))
                    let art = try await api.uploadArtifact(data: bytes, filename: name, idempotencyKey: "share:\(m.id):\(i)")
                    lines.append("Attachment: \(art.filename ?? name) (in Della's files)")
                }
                let firstText = m.texts.first?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                let title = firstText.isEmpty ? (m.files.isEmpty ? "Shared item" : "Review shared file") : String(firstText.prefix(200))
                let detail = (Array(m.texts.dropFirst()) + lines).joined(separator: "\n")
                _ = try await api.createTask(
                    TaskCreateRequest(title: title, detail: detail.isEmpty ? nil : detail, priority: 2),
                    idempotencyKey: "share:\(m.id)")
                try? FileManager.default.removeItem(at: folder)
                done += 1
            } catch {
                continue  // offline or rejected: keep it for the next run
            }
        }
        return done
    }
}
