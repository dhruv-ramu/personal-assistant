import AVFoundation
import DellaCore
import SwiftUI

/// Plays audio from memory. Shared by voice notes in messages and the recorder review step.
@MainActor @Observable
final class VoicePlayer: NSObject, AVAudioPlayerDelegate {
    private(set) var isPlaying = false
    private var player: AVAudioPlayer?

    func play(_ data: Data) {
        stop()
        #if os(iOS)
        try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .default)
        try? AVAudioSession.sharedInstance().setActive(true)
        #endif
        guard let p = try? AVAudioPlayer(data: data) else { return }
        p.delegate = self
        player = p
        isPlaying = p.play()
    }

    func stop() {
        player?.stop()
        player = nil
        isPlaying = false
    }

    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor in self.isPlaying = false }
    }
}

#if os(iOS)
/// Records an AAC (.m4a) voice note. Handles permission, interruptions and the duration limit.
@MainActor @Observable
final class VoiceRecorderModel: NSObject, AVAudioRecorderDelegate {
    enum Phase: Equatable { case idle, needsPermission, denied, recording, recorded, failed(String) }

    var phase: Phase = .idle
    var elapsed: TimeInterval = 0
    var level: Float = 0
    var levels: [Float] = []
    let maxSeconds: TimeInterval
    private var recorder: AVAudioRecorder?
    private var meterTask: Task<Void, Never>?
    private var interruptionObserver: NSObjectProtocol?
    private(set) var fileURL: URL?

    init(maxSeconds: TimeInterval = 15 * 60) {
        self.maxSeconds = maxSeconds
        super.init()
    }

    var recordedData: Data? { fileURL.flatMap { try? Data(contentsOf: $0) } }

    func start() async {
        switch AVAudioApplication.shared.recordPermission {
        case .denied:
            phase = .denied
            return
        case .undetermined:
            let granted = await AVAudioApplication.requestRecordPermission()
            if !granted { phase = .denied; return }
        default:
            break
        }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.playAndRecord, mode: .spokenAudio, options: [.defaultToSpeaker, .allowBluetoothHFP])
            try session.setActive(true)
            let url = FileManager.default.temporaryDirectory.appendingPathComponent("voice-\(UUID().uuidString).m4a")
            let settings: [String: Any] = [AVFormatIDKey: Int(kAudioFormatMPEG4AAC), AVSampleRateKey: 44_100,
                                           AVNumberOfChannelsKey: 1, AVEncoderAudioQualityKey: AVAudioQuality.medium.rawValue]
            let r = try AVAudioRecorder(url: url, settings: settings)
            r.delegate = self
            r.isMeteringEnabled = true
            guard r.record(forDuration: maxSeconds) else { throw DellaError.validation("Recording could not start.") }
            recorder = r
            fileURL = url
            elapsed = 0
            levels = []
            phase = .recording
            observeInterruptions()
            meterTask = Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(for: .milliseconds(100))
                    guard let self, let r = self.recorder, r.isRecording else { continue }
                    r.updateMeters()
                    let db = r.averagePower(forChannel: 0)
                    self.level = max(0, min(1, (db + 50) / 50))
                    self.levels = Array((self.levels + [self.level]).suffix(40))
                    self.elapsed = r.currentTime
                }
            }
        } catch {
            phase = .failed("The microphone couldn't be started.")
        }
    }

    func stop() {
        recorder?.stop()
        finish()
    }

    func cancel() {
        recorder?.stop()
        recorder?.deleteRecording()
        fileURL = nil
        finish()
        phase = .idle
    }

    func discard() {
        if let fileURL { try? FileManager.default.removeItem(at: fileURL) }
        fileURL = nil
        phase = .idle
    }

    private func finish() {
        meterTask?.cancel()
        meterTask = nil
        recorder = nil
        if let o = interruptionObserver { NotificationCenter.default.removeObserver(o) }
        interruptionObserver = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        if fileURL != nil, phase == .recording { phase = .recorded }
    }

    private func observeInterruptions() {
        interruptionObserver = NotificationCenter.default.addObserver(
            forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] _ in
                // A call or Siri took the microphone: keep what was recorded so far.
                Task { @MainActor in self?.stop() }
            }
    }

    nonisolated func audioRecorderDidFinishRecording(_ recorder: AVAudioRecorder, successfully flag: Bool) {
        Task { @MainActor in
            if self.phase == .recording { self.stop() }
            if !flag { self.phase = .failed("The recording didn't finish correctly.") }
        }
    }

    nonisolated func audioRecorderEncodeErrorDidOccur(_ recorder: AVAudioRecorder, error: Error?) {
        Task { @MainActor in self.phase = .failed("The recording failed.") }
    }
}

struct VoiceRecorderSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var model = VoiceRecorderModel()
    @State private var player = VoicePlayer()
    @State private var transcript: String = ""
    @State private var transcribing = false
    @State private var transcriptNote: String?
    @State private var artifact: ArtifactDTO?
    @State private var error: String?
    let onSend: (Data, ArtifactDTO?) -> Void
    let onUseText: (String) -> Void

    var body: some View {
        NavigationStack {
            VStack(spacing: Theme.Space.l) {
                switch model.phase {
                case .idle, .needsPermission:
                    Text("Tap to record a voice note (up to \(Int(model.maxSeconds / 60)) minutes).")
                        .foregroundStyle(.secondary).multilineTextAlignment(.center)
                    Button { Task { await model.start() } } label: {
                        Image(systemName: "mic.circle.fill").font(.system(size: 72)).foregroundStyle(Theme.danger)
                    }
                    .accessibilityLabel("Start recording")
                case .denied:
                    EmptyState("Microphone access is off", message: "Allow microphone access for Della in Settings to record voice notes. You can still type.",
                               systemImage: "mic.slash")
                case .recording:
                    Label("REC \(format(model.elapsed))", systemImage: "record.circle").foregroundStyle(Theme.danger).font(.headline.monospacedDigit())
                    LevelMeter(levels: model.levels)
                    HStack(spacing: Theme.Space.xl) {
                        Button("Cancel", role: .cancel) { model.cancel() }
                        Button { model.stop() } label: { Label("Stop", systemImage: "stop.fill") }.buttonStyle(.borderedProminent).tint(Theme.danger)
                    }
                case .recorded:
                    reviewControls
                case .failed(let m):
                    ErrorBanner(m) { model.discard() }
                }
                if let error { ErrorBanner(error) }
                Spacer()
            }
            .padding(Theme.Space.xl)
            .navigationTitle("Voice note")
            .inlineNavigationTitle()
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { player.stop(); model.cancel(); dismiss() } } }
            .interactiveDismissDisabled(model.phase == .recording)
        }
    }

    @ViewBuilder private var reviewControls: some View {
        Text("Recorded \(format(model.elapsed))").font(.headline.monospacedDigit())
        HStack(spacing: Theme.Space.l) {
            Button { if player.isPlaying { player.stop() } else if let d = model.recordedData { player.play(d) } } label: {
                Label(player.isPlaying ? "Stop" : "Play", systemImage: player.isPlaying ? "stop.fill" : "play.fill")
            }
            Button(role: .destructive) { player.stop(); model.discard(); transcript = ""; artifact = nil } label: { Label("Delete", systemImage: "trash") }
            Button { Task { await transcribe() } } label: { Label("Transcribe", systemImage: "text.bubble") }.disabled(transcribing)
        }
        .buttonStyle(.bordered)
        if transcribing { ProgressView("Transcribing…") }
        if let transcriptNote { Text(transcriptNote).font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center) }
        if !transcript.isEmpty {
            VStack(alignment: .leading) {
                Text("Transcript (edit before using)").font(.caption.bold())
                TextField("Transcript", text: $transcript, axis: .vertical).lineLimit(3...8).textFieldStyle(.roundedBorder)
                Button("Use as message text") { onUseText(transcript); player.stop(); dismiss() }
            }
        }
        Button {
            if let d = model.recordedData { onSend(d, artifact) }
            player.stop()
            dismiss()
        } label: { Label("Attach voice note", systemImage: "paperclip") }
            .buttonStyle(.borderedProminent).tint(Theme.accent)
    }

    private func transcribe() async {
        guard let api = app.api, let data = model.recordedData else { return }
        transcribing = true
        defer { transcribing = false }
        error = nil
        do {
            let art: ArtifactDTO
            if let existing = artifact {
                art = existing
            } else {
                art = try await api.uploadArtifact(data: data, filename: "voice-note.m4a",
                                                   idempotencyKey: "voice:\(Hashing.sha256Hex(data))")
            }
            artifact = art
            var job = try await api.requestTranscription(artifactId: art.id)
            for _ in 0..<60 where job.state == "queued" || job.state == "processing" {
                try await Task.sleep(for: .seconds(1))
                job = try await api.transcription(id: job.id)
            }
            if job.state == "completed", let text = job.text {
                transcript = text
                transcriptNote = job.isMock ? "Mock transcript — no speech recognition ran." : "Automatic transcript. Check it before sending."
            } else {
                transcriptNote = job.error?.message ?? "Transcription didn't finish. Your recording is kept."
            }
        } catch let e as DellaError {
            transcriptNote = e.userMessage
        } catch {
            transcriptNote = "Transcription failed. Your recording is kept."
        }
    }

    private func format(_ t: TimeInterval) -> String { String(format: "%d:%02d", Int(t) / 60, Int(t) % 60) }
}

struct LevelMeter: View {
    let levels: [Float]
    var body: some View {
        HStack(alignment: .center, spacing: 3) {
            ForEach(Array(levels.enumerated()), id: \.offset) { _, l in
                Capsule().fill(Theme.danger.opacity(0.8)).frame(width: 4, height: max(4, CGFloat(l) * 48))
            }
        }
        .frame(height: 52)
        .accessibilityHidden(true)
    }
}
#endif
