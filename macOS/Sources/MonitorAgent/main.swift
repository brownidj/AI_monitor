import AppKit
import Darwin
import MonitorSupport

@MainActor final class AgentDelegate: NSObject, NSApplicationDelegate {
    private var backend: Process?
    private var logHandle: FileHandle?
    private var worker: Task<Void, Never>?
    private var lockFile: Int32 = -1
    private let support = BackgroundMonitor.support
    private var receipts = CapacityAlertReceipts()
    private var accountBrowsers: AccountBrowserHost?
    private var receiptsFile: URL { support.appendingPathComponent("capacity-alert-receipts.json") }
    private var testRequestFile: URL { support.appendingPathComponent("test-capacity-dialog.request") }

    func applicationDidFinishLaunching(_ notification: Notification) {
        do {
            try FileManager.default.createDirectory(at: support, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            lockFile = Darwin.open(support.appendingPathComponent("agent.lock").path, O_CREAT | O_RDWR, 0o600)
            guard lockFile >= 0, flock(lockFile, LOCK_EX | LOCK_NB) == 0 else { exit(0) }
            let owner = (0..<4).reduce(Bundle.main.bundleURL) { url, _ in url.deletingLastPathComponent() }
            accountBrowsers = try AccountBrowserHost(support: support, owner: owner)
            if let data = try? Data(contentsOf: receiptsFile) {
                receipts = try JSONDecoder().decode(CapacityAlertReceipts.self, from: data)
            }
        } catch {
            // Do not repeatedly show old alerts when their acknowledgement file is unreadable.
            NSLog("Background monitor could not read its private state: %@", error.localizedDescription)
            exit(1)
        }
        worker = Task {
            while !Task.isCancelled {
                do {
                    if backend?.isRunning != true { try startBackend() }
                    try await checkBalances()
                } catch {
                    // Failures preserve receipts and never manufacture a zero balance.
                    NSLog("Background check deferred: %@", error.localizedDescription)
                }
                try? await Task.sleep(nanoseconds: 15_000_000_000)
            }
        }
    }

    private func startBackend() throws {
        try? FileManager.default.removeItem(at: BackgroundMonitor.readyFile)
        let ownerURL = (0..<4).reduce(Bundle.main.bundleURL) { url, _ in url.deletingLastPathComponent() }
        guard let owner = Bundle(url: ownerURL) else { throw URLError(.fileDoesNotExist) }
        let executable = owner.bundleURL.appendingPathComponent("Contents/Resources/backend/monitor-backend")
        let child = Process()
        child.executableURL = executable
        child.arguments = ["--support", support.path, "--ready-file", BackgroundMonitor.readyFile.path,
                           "--parent-pid", String(ProcessInfo.processInfo.processIdentifier), "--capacity-dialogs"]
        if let source = owner.object(forInfoDictionaryKey: "MonitorImportDirectory") as? String,
           FileManager.default.fileExists(atPath: source + "/.env") {
            child.arguments! += ["--import-dir", source]
        }
        let log = support.appendingPathComponent("backend.log")
        if !FileManager.default.fileExists(atPath: log.path) {
            FileManager.default.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
        }
        try? logHandle?.close()
        let handle = try FileHandle(forWritingTo: log)
        handle.seekToEndOfFile()
        child.standardOutput = handle
        child.standardError = handle
        try child.run()
        logHandle = handle
        backend = child
    }

    private func request(_ path: String, token: String) async throws -> Data {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:8781" + path)!)
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        request.timeoutInterval = 10
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return data
    }

    private func checkBalances() async throws {
        guard let backend, backend.isRunning,
              let readyData = try? Data(contentsOf: BackgroundMonitor.readyFile),
              let ready = try? JSONSerialization.jsonObject(with: readyData) as? [String: Any],
              ready["pid"] as? Int32 == backend.processIdentifier else { return }
        let token = try BackgroundMonitor.environment(at: support)["MONITOR_API_TOKEN"] ?? ""
        guard !token.isEmpty else { return }
        let settingsData = try await request("/v1/monitor/settings", token: token)
        let settings = try JSONSerialization.jsonObject(with: settingsData) as? [String: Any] ?? [:]
        let testRequest = try? String(contentsOf: testRequestFile, encoding: .utf8)
        guard testRequest != nil || (settings["enabled"] as? Bool == true && settings["desktop_notifications"] as? Bool == true) else { return }
        let overview = try CapacityOverview.decode(await request("/v1/overview", token: token))
        let now = Date()
        let pending = receipts.pending(in: overview.cards, now: now)
        guard testRequest != nil || !pending.isEmpty else { return }
        showAlert(pending: pending, cards: overview.cards, isTest: testRequest != nil)
        if let testRequest {
            if (try? String(contentsOf: testRequestFile, encoding: .utf8)) == testRequest {
                try FileManager.default.removeItem(at: testRequestFile)
            }
            return
        }
        // Persist the displayed levels, even if the dialog was open past their freshness window.
        receipts.acknowledge(pending, now: now)
        try JSONEncoder().encode(receipts).write(to: receiptsFile, options: .atomic)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: receiptsFile.path)
    }

    private func showAlert(pending: [CapacityBalance], cards: [CapacityBalance], isTest: Bool) {
        let alert = NSAlert()
        alert.messageText = isTest ? "Test: AI allowance balances" : "AI credits are running low"
        let reasons = pending.map { card in
            let level = card.warningLevel(now: Date()) ?? 25
            return "\(card.title): \(level == 0 ? "exhausted" : "\(card.remaining) remaining")"
        }.joined(separator: "\n")
        alert.informativeText = (isTest ? "" : reasons + "\n\n") + "Balances for all options are shown below. This alert stays open until you choose OK."
        alert.alertStyle = .warning
        alert.addButton(withTitle: "OK")
        let text = NSTextView(frame: NSRect(x: 0, y: 0, width: 580, height: 420))
        text.isEditable = false
        text.isSelectable = true
        text.drawsBackground = false
        text.font = .systemFont(ofSize: 13)
        text.textColor = .labelColor
        text.textContainerInset = NSSize(width: 8, height: 8)
        text.autoresizingMask = [.width]
        text.isVerticallyResizable = true
        text.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        text.textContainer?.widthTracksTextView = true
        text.textContainer?.containerSize = NSSize(width: 580, height: CGFloat.greatestFiniteMagnitude)
        text.string = cards.map(\.balanceDescription).joined(separator: "\n\n")
        let scroll = NSScrollView(frame: NSRect(x: 0, y: 0, width: 580, height: 420))
        scroll.hasVerticalScroller = true
        scroll.documentView = text
        alert.accessoryView = scroll
        alert.window.title = "AI Billing Monitor — Low credits"
        alert.window.level = .floating
        alert.window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        alert.window.hidesOnDeactivate = false
        alert.window.styleMask.remove([.closable, .miniaturizable])
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
        NSApp.hide(nil)
    }

    func applicationWillTerminate(_ notification: Notification) {
        worker?.cancel()
        backend?.terminate()
    }
}

MainActor.assumeIsolated {
    let application = NSApplication.shared
    let delegate = AgentDelegate()
    application.delegate = delegate
    application.setActivationPolicy(.accessory)
    withExtendedLifetime(delegate) { application.run() }
}
