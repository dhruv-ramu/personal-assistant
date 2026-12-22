import AppKit
import CryptoKit
import DellaCore
import Foundation
import Observation

/// Mac folder companion (spec §10.9). Only folders the owner picks with NSOpenPanel are read
/// (security-scoped bookmarks; never the whole disk, Downloads, cloud drives or browser profiles).
/// Files are hashed and indexed locally; nothing is uploaded until the owner presses
/// "Send to Della", and then only new or changed PDFs/text files under the size cap.
@MainActor @Observable
final class FolderIndex {
    struct Entry: Codable, Identifiable, Equatable {
        var id: String { path }
        let path: String
        var sha256: String
        var size: Int
        var modified: Date
        var uploadedSha: String?
        var available: Bool
    }

    static let allowed: Set<String> = ["pdf", "txt", "md"]
    static let maxBytes = 20_000_000
    static let maxFiles = 500

    private(set) var rootName: String?
    private(set) var entries: [Entry] = []
    private(set) var status: String?
    private(set) var busy = false
    private let defaults = UserDefaults.standard
    private let bookmarkKey = "della.mac.root.bookmark"

    init() {
        load()
        rootName = resolveRoot()?.lastPathComponent
    }

    var pending: [Entry] { entries.filter { $0.available && $0.uploadedSha != $0.sha256 } }

    func chooseFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Index this folder"
        panel.message = "Della will read PDFs and text files in this folder only, and upload nothing until you choose to."
        guard panel.runModal() == .OK, let url = panel.url,
              let data = try? url.bookmarkData(options: .withSecurityScope, includingResourceValuesForKeys: nil, relativeTo: nil) else { return }
        defaults.set(data, forKey: bookmarkKey)
        rootName = url.lastPathComponent
        entries = []
        save()
        scan()
    }

    func forgetFolder() {
        defaults.removeObject(forKey: bookmarkKey)
        rootName = nil
        entries = []
        save()
        status = "Folder removed. Files already sent to Della stay there until deleted in the app."
    }

    private func resolveRoot() -> URL? {
        guard let data = defaults.data(forKey: bookmarkKey) else { return nil }
        var stale = false
        return try? URL(resolvingBookmarkData: data, options: .withSecurityScope, relativeTo: nil, bookmarkDataIsStale: &stale)
    }

    /// Local only: hash eligible files; mark missing ones (e.g. unmounted drive) unavailable.
    func scan() {
        guard let root = resolveRoot() else { status = "No folder chosen."; return }
        guard root.startAccessingSecurityScopedResource() else {
            entries = entries.map { var e = $0; e.available = false; return e }
            status = "Folder unavailable (moved or drive not connected)."
            save(); return
        }
        defer { root.stopAccessingSecurityScopedResource() }
        busy = true
        defer { busy = false }
        var found: [String: Entry] = [:]
        let keys: [URLResourceKey] = [.isRegularFileKey, .fileSizeKey, .contentModificationDateKey]
        let it = FileManager.default.enumerator(at: root, includingPropertiesForKeys: keys,
                                                options: [.skipsHiddenFiles, .skipsPackageDescendants])
        let previous = Dictionary(uniqueKeysWithValues: entries.map { ($0.path, $0) })
        while let url = it?.nextObject() as? URL, found.count < Self.maxFiles {
            guard Self.allowed.contains(url.pathExtension.lowercased()),
                  let v = try? url.resourceValues(forKeys: Set(keys)), v.isRegularFile == true,
                  let size = v.fileSize, size <= Self.maxBytes else { continue }
            let rel = url.path.replacingOccurrences(of: root.path + "/", with: "")
            let mod = v.contentModificationDate ?? .distantPast
            if let p = previous[rel], p.modified == mod, p.size == size {
                found[rel] = Entry(path: rel, sha256: p.sha256, size: size, modified: mod, uploadedSha: p.uploadedSha, available: true)
                continue
            }
            guard let data = try? Data(contentsOf: url) else { continue }
            let sha = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
            found[rel] = Entry(path: rel, sha256: sha, size: size, modified: mod, uploadedSha: previous[rel]?.uploadedSha, available: true)
        }
        // Files that disappeared stay listed as unavailable (never silently "verified").
        for (k, p) in previous where found[k] == nil { var e = p; e.available = false; found[k] = e }
        entries = found.values.sorted { $0.path < $1.path }
        status = "\(entries.filter(\.available).count) files indexed on this Mac · \(pending.count) not yet in Della."
        save()
    }

    /// Owner-approved transfer of new/changed files. Idempotent per content hash.
    func sendPending(api: DellaAPI) async {
        guard let root = resolveRoot(), root.startAccessingSecurityScopedResource() else {
            status = "Folder unavailable."; return
        }
        defer { root.stopAccessingSecurityScopedResource() }
        busy = true
        defer { busy = false }
        var sent = 0
        for e in pending {
            let url = root.appendingPathComponent(e.path)
            guard let data = try? Data(contentsOf: url) else { continue }
            do {
                _ = try await api.uploadArtifact(data: data, filename: url.lastPathComponent, idempotencyKey: "mac:\(e.sha256)")
                if let i = entries.firstIndex(of: e) { entries[i].uploadedSha = e.sha256 }
                sent += 1
            } catch let err as DellaError {
                status = "Stopped: \(err.userMessage)"; save(); return
            } catch { break }
        }
        status = "Sent \(sent) file(s). PDF text becomes searchable in Della's Memory tab."
        save()
    }

    // MARK: persistence (Application Support, sandboxed)

    private var storeURL: URL? {
        try? FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
            .appendingPathComponent("folder-index.json")
    }

    private func load() {
        guard let url = storeURL, let data = try? Data(contentsOf: url),
              let e = try? JSONDecoder().decode([Entry].self, from: data) else { return }
        entries = e
    }

    private func save() {
        guard let url = storeURL, let data = try? JSONEncoder().encode(entries) else { return }
        try? data.write(to: url, options: .atomic)
    }
}

/// Clipboard capture: only on an explicit click, never monitored.
enum ClipboardCapture {
    static func text() -> String? {
        NSPasteboard.general.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
