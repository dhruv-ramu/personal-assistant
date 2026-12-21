import DellaCore
import PhotosUI
import SwiftUI
import UniformTypeIdentifiers
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

/// A file being attached to the next message. Uploads start immediately; Send waits for all.
struct AttachmentDraft: Identifiable, Equatable {
    enum State: Equatable { case uploading(Double), uploaded, failed(String) }
    let id = UUID()
    var kind: String  // image | pdf | text | audio
    var filename: String
    var data: Data
    var state: State = .uploading(0)
    var artifact: ArtifactDTO?

    static func == (a: AttachmentDraft, b: AttachmentDraft) -> Bool {
        a.id == b.id && a.state == b.state && a.artifact?.id == b.artifact?.id
    }

    var isUploaded: Bool { if case .uploaded = state { true } else { false } }
    var sizeLabel: String { ByteCountFormatter.string(fromByteCount: Int64(data.count), countStyle: .file) }
}

enum MediaPrep {
    /// Converts any image the system can decode (including HEIC) to JPEG for upload.
    static func jpeg(from data: Data, maxSide: CGFloat = 4096) -> Data? {
        #if canImport(UIKit)
        guard let image = UIImage(data: data) else { return nil }
        let scale = min(1, maxSide / max(image.size.width, image.size.height))
        if scale < 1 {
            let size = CGSize(width: image.size.width * scale, height: image.size.height * scale)
            let resized = UIGraphicsImageRenderer(size: size).image { _ in image.draw(in: CGRect(origin: .zero, size: size)) }
            return resized.jpegData(compressionQuality: 0.85)
        }
        return image.jpegData(compressionQuality: 0.85)
        #else
        guard let rep = NSBitmapImageRep(data: data) else { return nil }
        return rep.representation(using: .jpeg, properties: [.compressionFactor: 0.85])
        #endif
    }

    static func image(_ data: Data) -> Image? {
        #if canImport(UIKit)
        UIImage(data: data).map { Image(uiImage: $0) }
        #else
        NSImage(data: data).map { Image(nsImage: $0) }
        #endif
    }

    static func kind(for type: UTType) -> String? {
        if type.conforms(to: .pdf) { return "pdf" }
        if type.conforms(to: .audio) { return "audio" }
        if type.conforms(to: .image) { return "image" }
        if type.conforms(to: .plainText) { return "text" }
        return nil
    }
}

struct AttachmentTray: View {
    let drafts: [AttachmentDraft]
    let onRemove: (AttachmentDraft) -> Void
    let onRetry: (AttachmentDraft) -> Void

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: Theme.Space.s) {
                ForEach(drafts) { d in
                    VStack(alignment: .leading, spacing: Theme.Space.xs) {
                        HStack(spacing: Theme.Space.xs) {
                            if d.kind == "image", let img = MediaPrep.image(d.data) {
                                img.resizable().scaledToFill().frame(width: 36, height: 36).clipShape(RoundedRectangle(cornerRadius: 6))
                            } else {
                                Image(systemName: icon(d.kind)).frame(width: 36, height: 36)
                            }
                            VStack(alignment: .leading) {
                                Text(d.filename).font(.caption).lineLimit(1)
                                status(d).font(.caption2)
                            }
                            Button { onRemove(d) } label: { Image(systemName: "xmark.circle.fill") }
                                .buttonStyle(.plain)
                                .accessibilityLabel("Remove \(d.filename)")
                        }
                    }
                    .padding(Theme.Space.s)
                    .background(Theme.cardBackground, in: RoundedRectangle(cornerRadius: 10))
                    .frame(maxWidth: 220)
                }
            }
            .padding(.horizontal, Theme.Space.s)
        }
    }

    @ViewBuilder private func status(_ d: AttachmentDraft) -> some View {
        switch d.state {
        case .uploading(let p):
            ProgressView(value: p).frame(width: 90).accessibilityLabel("Uploading \(Int(p * 100)) percent")
        case .uploaded:
            Text(d.artifact?.pageCount.map { "\($0) pages · \(d.sizeLabel)" } ?? d.sizeLabel).foregroundStyle(.secondary)
        case .failed(let m):
            Button("Retry") { onRetry(d) }.foregroundStyle(Theme.danger).accessibilityHint(m)
        }
    }

    private func icon(_ kind: String) -> String {
        switch kind {
        case "pdf": "doc.richtext"
        case "audio": "waveform"
        case "text": "doc.plaintext"
        default: "photo"
        }
    }
}

/// Attachment shown inside a sent message. Images and audio are fetched with the bearer token
/// (never a public URL) and kept only in memory.
struct MessageAttachmentView: View {
    @Environment(AppModel.self) private var app
    let artifact: ArtifactDTO
    @State private var data: Data?
    @State private var failed = false
    @State private var player = VoicePlayer()

    var body: some View {
        Group {
            switch artifact.kind {
            case "image":
                if let data, let img = MediaPrep.image(data) {
                    img.resizable().scaledToFit().frame(maxWidth: 220, maxHeight: 220)
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                        .accessibilityLabel("Image \(artifact.filename ?? "")")
                } else {
                    label("photo", artifact.filename ?? "Image", failed ? "Couldn't load" : "Loading…")
                }
            case "audio":
                HStack {
                    Button {
                        Task { await togglePlay() }
                    } label: { Image(systemName: player.isPlaying ? "stop.circle.fill" : "play.circle.fill").font(.title2) }
                        .buttonStyle(.plain)
                        .frame(minWidth: Theme.minTapTarget, minHeight: Theme.minTapTarget)
                        .accessibilityLabel(player.isPlaying ? "Stop voice note" : "Play voice note")
                    VStack(alignment: .leading) {
                        Text("Voice note").font(.caption.bold())
                        Text(duration).font(.caption2).foregroundStyle(.secondary)
                        if let t = artifact.transcription, t.state == "completed", let text = t.text {
                            Text((t.isMock ? "Mock transcript: " : "Transcript: ") + text).font(.caption2).foregroundStyle(.secondary).lineLimit(3)
                        }
                    }
                }
            case "pdf":
                label("doc.richtext", artifact.filename ?? "Document",
                      artifact.processingState == "requires_ocr" ? "Scanned — text not readable"
                      : "\(artifact.pageCount ?? 0) pages · \(ByteCountFormatter.string(fromByteCount: Int64(artifact.sizeBytes), countStyle: .file))")
            default:
                label("doc.plaintext", artifact.filename ?? "File",
                      ByteCountFormatter.string(fromByteCount: Int64(artifact.sizeBytes), countStyle: .file))
            }
        }
        .task(id: artifact.id) { if artifact.kind == "image" { await load() } }
    }

    private var duration: String {
        let s = (artifact.durationMs ?? 0) / 1000
        return String(format: "%d:%02d", s / 60, s % 60)
    }

    private func label(_ icon: String, _ title: String, _ subtitle: String) -> some View {
        HStack {
            Image(systemName: icon).font(.title3)
            VStack(alignment: .leading) {
                Text(title).font(.caption.bold()).lineLimit(1)
                Text(subtitle).font(.caption2).foregroundStyle(.secondary)
            }
        }
        .padding(Theme.Space.s)
        .background(.quaternary, in: RoundedRectangle(cornerRadius: 10))
    }

    private func load() async {
        guard data == nil, let api = app.api else { return }
        do { data = try await api.artifactContent(id: artifact.id) } catch { failed = true }
    }

    private func togglePlay() async {
        if player.isPlaying { player.stop(); return }
        if data == nil, let api = app.api { data = try? await api.artifactContent(id: artifact.id) }
        if let data { player.play(data) }
    }
}
