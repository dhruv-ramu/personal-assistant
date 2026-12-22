import AuthenticationServices
import DellaCore
import SwiftUI

/// Google sign-in through ASWebAuthenticationSession (the system browser sheet; never an embedded
/// web view). The server holds the OAuth client and tokens; the app only opens the URL and waits for
/// the della:// return.
@MainActor
final class WebAuth: NSObject, ASWebAuthenticationPresentationContextProviding {
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor { ASPresentationAnchor() }

    func run(_ url: URL, scheme: String) async -> URL? {
        await withCheckedContinuation { c in
            let s = ASWebAuthenticationSession(url: url, callbackURLScheme: scheme) { result, _ in c.resume(returning: result) }
            s.presentationContextProvider = self
            s.prefersEphemeralWebBrowserSession = false
            if !s.start() { c.resume(returning: nil) }
        }
    }
}

struct GoogleCalendarRow: View {
    @Environment(AppModel.self) private var app
    let integration: IntegrationDTO
    let reload: () async -> Void
    @State private var message: String?
    @State private var busy = false
    private let auth = WebAuth()

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            LabeledContent(integration.label, value: label)
            if let last = integration.lastSuccessfulSyncAt {
                Text("Last synced \(DellaDates.relative(last))").font(.caption).foregroundStyle(.secondary)
            }
            HStack {
                switch integration.status {
                case "not_configured":
                    Text("Needs a Google OAuth client on your server (see docs/google_calendar_setup.md).")
                        .font(.caption).foregroundStyle(.secondary)
                case "connected", "degraded":
                    Button("Sync now") { Task { try? await app.api?.syncGoogleCalendar(); message = "Sync queued." } }
                    Button("Disconnect", role: .destructive) { Task { await disconnect() } }
                default:
                    Button(integration.status == "auth_required" ? "Reconnect" : "Connect (read-only)") { Task { await connect() } }
                        .disabled(busy || app.isDemo)
                }
            }
            .buttonStyle(.bordered).font(.caption)
            if let message { Text(message).font(.caption).foregroundStyle(.secondary) }
        }
    }

    private var label: String {
        switch integration.status {
        case "connected": "Connected"
        case "degraded": "Connected · sync delayed"
        case "auth_required": "Reconnect needed"
        case "not_configured": "Not set up on server"
        default: "Not connected"
        }
    }

    private func connect() async {
        guard let api = app.api else { return }
        busy = true
        defer { busy = false }
        do {
            let a = try await api.googleCalendarAuthorizeURL()
            guard let url = URL(string: a.url), let scheme = URL(string: a.returnUrl)?.scheme,
                  let back = await auth.run(url, scheme: scheme) else { message = "Cancelled."; return }
            let result = URLComponents(url: back, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "result" }?.value
            message = result == "connected" ? "Connected. Your first sync runs in the background." : "Google didn't finish connecting (\(result ?? "unknown"))."
            await reload()
        } catch let e as DellaError { message = e.userMessage } catch {}
    }

    private func disconnect() async {
        try? await app.api?.disconnectGoogleCalendar()
        message = "Disconnected. Synced events were deleted from Della."
        await reload()
    }
}
