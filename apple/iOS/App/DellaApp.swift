import DellaCore
import DellaUI
import SwiftUI

@main
struct DellaApp: App {
    @State private var app = DellaApp.makeModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(app)
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active { Task { await app.refreshProfile() } }
                }
        }
    }

    @MainActor static func makeModel() -> AppModel {
        #if DEBUG
        // UI tests start from a clean, unpaired state. Debug builds only.
        if CommandLine.arguments.contains("-uitest-reset") { try? KeychainCredentialStore().clear() }
        #endif
        // Default server comes from the build setting DELLA_DEFAULT_SERVER_URL (Info.plist), never a secret.
        let configured = Bundle.main.object(forInfoDictionaryKey: "DellaDefaultServerURL") as? String
        let server = configured.flatMap(URL.init(string:)) ?? URL(string: "http://localhost:8000")!
        let outbox: MessageOutbox? = (try? FileMessageOutbox.defaultDirectory()).map { FileMessageOutbox(directory: $0) }
        return AppModel(store: KeychainCredentialStore(), defaultServerURL: server, outbox: outbox)
    }
}
