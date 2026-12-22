import LocalAuthentication
import SwiftUI

/// Optional Face ID / passcode lock (device-local setting). When on, Della covers its UI after it
/// has been in the background for `graceSeconds` and asks iOS to authenticate. Notifications and
/// their actions keep working while locked; content stays hidden until unlock.
@MainActor @Observable
public final class AppLock {
    public static let graceSeconds: TimeInterval = 60
    private let key = "della.applock.enabled"
    public var enabled: Bool { didSet { UserDefaults.standard.set(enabled, forKey: key) } }
    public private(set) var locked = false
    public private(set) var lastError: String?
    private var backgroundedAt: Date?

    public init() {
        enabled = UserDefaults.standard.bool(forKey: key)
        locked = enabled
    }

    public var biometryName: String {
        let ctx = LAContext()
        _ = ctx.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil)
        switch ctx.biometryType {
        case .faceID: return "Face ID"
        case .touchID: return "Touch ID"
        case .opticID: return "Optic ID"
        default: return "Passcode"
        }
    }

    public var available: Bool { LAContext().canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) }

    public func didEnterBackground(now: Date = .now) { backgroundedAt = now }

    public func willBecomeActive(now: Date = .now) {
        guard enabled, let t = backgroundedAt else { return }
        if now.timeIntervalSince(t) >= Self.graceSeconds { locked = true }
        backgroundedAt = nil
    }

    /// Turning the lock on requires a successful authentication first.
    public func setEnabled(_ on: Bool) async {
        if on {
            if await authenticate(reason: "Turn on the lock for Della") { enabled = true }
        } else {
            enabled = false
            locked = false
        }
    }

    @discardableResult
    public func unlock() async -> Bool {
        let ok = await authenticate(reason: "Unlock Della")
        if ok { locked = false }
        return ok
    }

    private func authenticate(reason: String) async -> Bool {
        let ctx = LAContext()
        do {
            let ok = try await ctx.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason)
            lastError = nil
            return ok
        } catch {
            lastError = (error as? LAError)?.code == .userCancel ? nil : "Couldn't verify it's you."
            return false
        }
    }
}

struct LockScreen: View {
    let lock: AppLock
    var body: some View {
        VStack(spacing: Theme.Space.l) {
            Image(systemName: "lock.fill").font(.largeTitle).foregroundStyle(Theme.accent).accessibilityHidden(true)
            Text("Della is locked").font(.title2.bold())
            Button("Unlock with \(lock.biometryName)") { Task { await lock.unlock() } }
                .buttonStyle(.borderedProminent).tint(Theme.accent)
                .frame(minHeight: Theme.minTapTarget)
            if let e = lock.lastError { Text(e).font(.footnote).foregroundStyle(Theme.warning) }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Theme.screenBackground)
        .task { await lock.unlock() }
    }
}
