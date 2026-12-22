import DellaCore
import Foundation
#if os(iOS)
import CoreLocation
import UserNotifications

/// Location reminders fire on the iPhone only, as `UNLocationNotificationTrigger`s that iOS
/// evaluates on-device (Della never reads or uploads the owner's location). Reconciled from the
/// synced task cache: open tasks with a place get one request each (`della.loc.<task id>`),
/// everything else with that prefix is removed. iOS monitors at most 20 regions per app.
@MainActor
enum LocationReminders {
    static let prefix = "della.loc."
    static let maxRegions = 20

    static func reconcile(cache: SyncStore) async {
        let status = CLLocationManager().authorizationStatus
        let center = UNUserNotificationCenter.current()
        let existing = await center.pendingNotificationRequests().map(\.identifier).filter { $0.hasPrefix(prefix) }
        guard status == .authorizedWhenInUse || status == .authorizedAlways else {
            center.removePendingNotificationRequests(withIdentifiers: existing)
            return
        }
        let tasks = await cache.tasks()
            .filter { $0.isOpen && $0.locationReminder != nil }
            .sorted { $0.updatedAt > $1.updatedAt }
            .prefix(maxRegions)
        let wanted = Set(tasks.map { prefix + $0.id })
        center.removePendingNotificationRequests(withIdentifiers: existing.filter { !wanted.contains($0) })
        for t in tasks {
            guard let loc = t.locationReminder else { continue }
            let region = CLCircularRegion(center: CLLocationCoordinate2D(latitude: loc.latitude, longitude: loc.longitude),
                                          radius: CLLocationDistance(loc.radiusM), identifier: prefix + t.id)
            region.notifyOnEntry = loc.on == "arrive"
            region.notifyOnExit = loc.on == "leave"
            let content = UNMutableNotificationContent()
            content.title = t.title
            content.body = loc.on == "arrive" ? "You're at \(loc.label)." : "You're leaving \(loc.label)."
            content.sound = .default
            content.threadIdentifier = "della.location"
            content.userInfo = [NotificationIDs.Key.taskId: t.id]  // ids only
            let req = UNNotificationRequest(identifier: prefix + t.id, content: content,
                                            trigger: UNLocationNotificationTrigger(region: region, repeats: true))
            try? await center.add(req)  // re-adding the same id replaces it (place or wording changed)
        }
    }
}

/// Asks for "While Using" location access the first time the owner adds a place.
@MainActor
final class LocationAccess: NSObject, CLLocationManagerDelegate {
    static let shared = LocationAccess()
    private let manager = CLLocationManager()
    private var waiter: CheckedContinuation<Void, Never>?

    func requestIfNeeded() async {
        guard manager.authorizationStatus == .notDetermined else { return }
        manager.delegate = self
        await withCheckedContinuation { c in
            waiter = c
            manager.requestWhenInUseAuthorization()
        }
    }

    nonisolated func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        let status = manager.authorizationStatus  // read here; never send the manager across actors
        Task { @MainActor in
            guard status != .notDetermined else { return }
            self.waiter?.resume(); self.waiter = nil
        }
    }
}
#endif
