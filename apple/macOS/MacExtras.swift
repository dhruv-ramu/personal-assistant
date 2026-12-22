import AppKit
import SwiftUI
import Carbon.HIToolbox
import DellaCore
import DellaUI

// MARK: - Global hotkey

/// ⌃⌥Space from any app opens Quick Capture. Uses Carbon's RegisterEventHotKey, which needs no
/// Accessibility permission and works in the sandbox. Toggle in Settings › Notifications.
@MainActor
final class GlobalHotKey {
    static let shared = GlobalHotKey()
    static let enabledKey = "della.mac.hotkey"
    static var isEnabled: Bool { UserDefaults.standard.object(forKey: enabledKey) as? Bool ?? true }

    private var ref: EventHotKeyRef?
    private var handler: EventHandlerRef?
    var onPress: (() -> Void)?

    func observeSetting() {
        NotificationCenter.default.addObserver(forName: .init("della.hotkeyChanged"), object: nil, queue: .main) { _ in
            Task { @MainActor in GlobalHotKey.shared.apply() }
        }
    }

    func apply() {
        if Self.isEnabled { register() } else { unregister() }
    }

    private func register() {
        guard ref == nil else { return }
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, _ in
            Task { @MainActor in GlobalHotKey.shared.onPress?() }
            return noErr
        }, 1, &spec, nil, &handler)
        let id = EventHotKeyID(signature: OSType(0x444C4C41) /* 'DLLA' */, id: 1)
        RegisterEventHotKey(UInt32(kVK_Space), UInt32(controlKey | optionKey), id, GetApplicationEventTarget(), 0, &ref)
    }

    private func unregister() {
        if let ref { UnregisterEventHotKey(ref) }
        if let handler { RemoveEventHandler(handler) }
        ref = nil; handler = nil
    }
}

// MARK: - Capture panel

/// A floating Spotlight-style panel for the hotkey: appears over the current app even when no
/// Della window is open; Esc or clicking away closes it.
@MainActor
final class CapturePanel: NSObject, NSWindowDelegate {
    static let shared = CapturePanel()
    weak var model: AppModel?
    private var panel: NSPanel?

    func toggle() {
        if let panel, panel.isVisible { panel.orderOut(nil); return }
        guard let model else { return }
        let p = panel ?? makePanel(model)
        panel = p
        p.contentViewController = NSHostingController(
            rootView: MacQuickCaptureView(onDone: { [weak self] in self?.panel?.orderOut(nil) }).environment(model))
        p.center()
        p.setFrameTopLeftPoint(NSPoint(x: p.frame.minX, y: (NSScreen.main?.visibleFrame.maxY ?? 800) - 180))
        NSApp.activate()
        p.makeKeyAndOrderFront(nil)
    }

    private func makePanel(_ model: AppModel) -> NSPanel {
        let p = KeyPanel(contentRect: NSRect(x: 0, y: 0, width: 560, height: 150),
                         styleMask: [.titled, .fullSizeContentView, .nonactivatingPanel],
                         backing: .buffered, defer: false)
        p.titleVisibility = .hidden
        p.titlebarAppearsTransparent = true
        p.isFloatingPanel = true
        p.level = .floating
        p.hidesOnDeactivate = true
        p.isReleasedWhenClosed = false
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        p.delegate = self
        return p
    }

    func windowDidResignKey(_ notification: Notification) { panel?.orderOut(nil) }
}

/// Lets a non-activating panel take keyboard focus and closes on Esc.
final class KeyPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override func cancelOperation(_ sender: Any?) { orderOut(nil) }
}

// MARK: - Services menu

/// "Send to Della" and "Add as Della Task" in every app's Services menu (and right-click menu)
/// for selected text. Both go through the same idempotent paths as typing in Della.
@MainActor
final class DellaServices: NSObject {
    weak var model: AppModel?
    var notify: ((String) -> Void)?

    @objc func sendToDella(_ pboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>) {
        guard let text = Self.text(pboard) else { error.pointee = "No text was selected." as NSString; return }
        Task { @MainActor in
            guard let model else { return }
            await model.sendToThread(text)
            notify?("Sent to Della")
        }
    }

    @objc func addDellaTask(_ pboard: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>) {
        guard let text = Self.text(pboard) else { error.pointee = "No text was selected." as NSString; return }
        Task { @MainActor in
            guard let api = model?.api else { return }
            let title = String(text.split(separator: "\n").first ?? Substring(text)).prefix(200)
            let detail = text.count > title.count ? text : nil
            _ = try? await api.createTask(TaskCreateRequest(title: String(title), detail: detail),
                                         idempotencyKey: "mac-service:\(UUID().uuidString.lowercased())")
            await model?.reminders.sync(reason: "service_task")
            notify?("Added to Della: \(title)")
        }
    }

    private static func text(_ pb: NSPasteboard) -> String? {
        let s = pb.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines)
        return (s?.isEmpty ?? true) ? nil : String(s!.prefix(4000))
    }
}
