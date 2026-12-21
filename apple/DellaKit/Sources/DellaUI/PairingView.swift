import DellaCore
import SwiftUI

public struct PairingView: View {
    @Environment(AppModel.self) private var app
    @State private var code = ""
    @State private var server = ""
    @State private var isPairing = false
    @State private var error: DellaError?
    @FocusState private var codeFocused: Bool

    public init() {}

    public var body: some View {
        NavigationStack {
            Form {
                Section {
                    VStack(spacing: Theme.Space.s) {
                        Text("Della").font(.largeTitle.bold())
                        Text("Private personal intelligence").foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, Theme.Space.l)
                    .accessibilityElement(children: .combine)
                }
                if app.phase == .revoked {
                    Section { ErrorBanner(DellaError.deviceRevoked.userMessage) }
                }
                Section {
                    TextField("8-character code", text: $code)
                        .font(.title2.monospaced())
                        .focused($codeFocused)
                        .autocorrectionDisabled()
                        .codeFieldStyle()
                        .accessibilityLabel("Pairing code")
                        .accessibilityIdentifier("pairing-code")
                        .onSubmit { Task { await pair() } }
                } header: {
                    Text("Pair this device")
                } footer: {
                    Text("Generate a code on your server with `della admin pairing-code`. Codes expire after 10 minutes and work once.")
                }
                Section {
                    TextField("Server URL", text: $server)
                        .autocorrectionDisabled()
                        .urlFieldStyle()
                } header: {
                    Text("Server")
                } footer: {
                    Text("HTTPS is required, except for a development server on this Mac (http://localhost).")
                }
                if let error {
                    Section { ErrorBanner(error.userMessage) }
                }
                Section {
                    Button {
                        Task { await pair() }
                    } label: {
                        HStack {
                            Spacer()
                            if isPairing { ProgressView() } else { Text("Pair securely").bold() }
                            Spacer()
                        }
                        .frame(minHeight: Theme.minTapTarget)
                    }
                    .disabled(isPairing || !PairingCode.isWellFormed(code))
                }
                Section("What will this device access?") {
                    Label("Chats, tasks and synced memory", systemImage: "lock.shield")
                    Label("Refresh credential stored in this device's Keychain only", systemImage: "key")
                }
            }
            .navigationTitle("Welcome")
            .inlineNavigationTitle()
            .onAppear { server = app.serverURL.absoluteString; codeFocused = true }
        }
    }

    private func pair() async {
        guard !isPairing else { return }
        error = nil
        guard let url = URL(string: server.trimmingCharacters(in: .whitespaces)) else {
            error = .validation("Enter a valid server URL."); return
        }
        app.serverURL = url
        isPairing = true
        defer { isPairing = false }
        do {
            try await app.pair(code: code, deviceName: DeviceInfo.name, platform: DeviceInfo.platform)
            code = ""
        } catch let e as DellaError {
            error = e
        } catch {
            self.error = .server(code: "unexpected", traceId: nil)
        }
    }
}

enum DeviceInfo {
    static var platform: String {
        #if os(iOS)
        "ios"
        #else
        "macos"
        #endif
    }
    static var name: String {
        #if os(iOS)
        "iPhone"
        #else
        Host.current().localizedName ?? "Mac"
        #endif
    }
}

extension View {
    @ViewBuilder func codeFieldStyle() -> some View {
        #if os(iOS)
        textInputAutocapitalization(.characters).keyboardType(.asciiCapable).textContentType(.oneTimeCode)
        #else
        self
        #endif
    }

    @ViewBuilder func urlFieldStyle() -> some View {
        #if os(iOS)
        textInputAutocapitalization(.never).keyboardType(.URL).textContentType(.URL)
        #else
        self
        #endif
    }
}

struct Pairing_Previews: PreviewProvider {
    static var previews: some View {
        let app = AppModel(store: InMemoryCredentialStore(), transport: FixtureTransport(),
        defaultServerURL: URL(string: "http://localhost:8000")!, outbox: nil)
        return PairingView().environment(app)
    }
}
