import BackgroundTasks
import DellaCore
import DellaUI
import SwiftUI
import UIKit
import UserNotifications

/// Installs the notification delegate at launch (before any view exists), so taps and action
/// buttons are handled even when the app was not running. Responses are forwarded to
/// NotificationInbox, which buffers them until the app model is ready and drops duplicates.
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    /// Notification arrives while Della is open: show the banner and update in-app state.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification)
        async -> UNNotificationPresentationOptions {
        let title = notification.request.content.title
        // Della's messages are only posted when the thread isn't on screen.
        if !NotificationInbox.isMessage(requestId: notification.request.identifier) {
            await MainActor.run { NotificationInbox.shared.presented(title: title) }
        }
        return [.banner, .list, .sound]
    }

    /// Tap, "Acknowledge", "Snooze 15m" or "Open Task" — in any app state, including locked.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        let action = response.actionIdentifier
        let requestId = response.notification.request.identifier
        if NotificationInbox.isMessage(requestId: requestId) {
            // Inline Reply sends from the banner, like Messages; a tap opens the thread.
            let text = (response as? UNTextInputNotificationResponse)?.userText
            await NotificationInbox.shared.receiveMessage(actionId: action, requestId: requestId, text: text)
            return
        }
        var info: [String: String] = [:]
        for (k, v) in response.notification.request.content.userInfo {
            if let k = k as? String, let v = v as? String { info[k] = v }
        }
        let frozen = info
        await NotificationInbox.shared.receive(actionId: action, requestId: requestId, userInfo: frozen)
    }
}

@main
struct DellaApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var app = SharedModel.get()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(app)
                .task(id: app.reminders.changeToken) { await LiveActivityController.refresh(app) }
                .onReceive(NotificationCenter.default.publisher(for: .init("della.liveActivityChanged"))) { _ in
                    Task { await LiveActivityController.refresh(app) }
                }
                .onChange(of: scenePhase) { _, phase in
                    // Foreground return: re-check permission and reconcile the local schedule.
                    if phase == .active { app.lock.willBecomeActive(); Task { await app.becameActive() } }
                    if phase == .background { app.lock.didEnterBackground(); DellaApp.scheduleRefresh() }
                }
        }
        // Opportunistic only: iOS decides if and when this runs. Never used for alert timing;
        // alerts come from notifications already registered on the phone.
        .backgroundTask(.appRefresh(DellaApp.refreshID)) {
            await DellaApp.scheduleRefreshAsync()
            await app.backgroundRefresh()
        }
    }

    static let refreshID = "della.refresh"

    static func scheduleRefresh() {
        let req = BGAppRefreshTaskRequest(identifier: refreshID)
        req.earliestBeginDate = Date(timeIntervalSinceNow: 60 * 60)
        try? BGTaskScheduler.shared.submit(req)
    }

    static func scheduleRefreshAsync() async { scheduleRefresh() }

    @MainActor static func makeModel() -> AppModel {
        #if DEBUG
        // UI tests start from a clean, unpaired state. Debug builds only.
        if CommandLine.arguments.contains("-uitest-reset") {
            try? KeychainCredentialStore().clear()
            UserDefaults.standard.removeObject(forKey: "della.notif.rev")
            UserDefaults.standard.removeObject(forKey: "della.notif.lastSync")
            UserDefaults.standard.removeObject(forKey: "della.thread.tracking")
            UNUserNotificationCenter.current().removeAllPendingNotificationRequests()
            if let dir = try? FileMessageOutbox.defaultDirectory() {
                try? FileManager.default.removeItem(at: dir.appendingPathComponent("sync-cache.json"))
            }
        }
        #endif
        // Default server comes from the build setting DELLA_DEFAULT_SERVER_URL (Info.plist), never a secret.
        let configured = Bundle.main.object(forInfoDictionaryKey: "DellaDefaultServerURL") as? String
        let server = configured.flatMap(URL.init(string:)) ?? URL(string: "http://localhost:8000")!
        let dir = try? FileMessageOutbox.defaultDirectory()
        let outbox: MessageOutbox? = dir.map { FileMessageOutbox(directory: $0) }
        let model = AppModel(store: KeychainCredentialStore(), defaultServerURL: server, outbox: outbox,
                        actionQueue: ReminderActionQueue(directory: dir), cache: SyncStore(directory: dir))
        #if DEBUG
        model.forceUnpairedLaunch = CommandLine.arguments.contains("-uitest-reset")
        #endif
        return model
    }
}
