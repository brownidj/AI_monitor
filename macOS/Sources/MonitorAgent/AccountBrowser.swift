import AppKit
import MonitorSupport
import WebKit

private struct BrowserReadError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

@MainActor final class AccountBrowserHost {
    private let directory: URL
    private let scripts: [String: String]
    private var sessions: [AccountBrowserProvider: AccountBrowserSession] = [:]
    private var pending = Set<String>()
    private var reading = Set<AccountBrowserProvider>()
    private var timer: Timer?

    init(support: URL, owner: URL) throws {
        directory = support.appendingPathComponent("browser")
        scripts = try JSONDecoder().decode([String: String].self, from: Data(contentsOf: owner.appendingPathComponent("Contents/Resources/browser-scripts.json")))
        for folder in [directory, directory.appendingPathComponent("requests"), directory.appendingPathComponent("responses")] {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: folder.path)
        }
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.processRequests() }
        }
    }

    private func session(_ provider: AccountBrowserProvider) -> AccountBrowserSession {
        if let existing = sessions[provider] { return existing }
        let value = AccountBrowserSession(provider: provider)
        value.onDone = { [weak self] in self?.checkNow() }
        sessions[provider] = value
        return value
    }

    private func processRequests() {
        let requests = directory.appendingPathComponent("requests")
        guard let files = try? FileManager.default.contentsOfDirectory(at: requests, includingPropertiesForKeys: [.fileSizeKey]) else { return }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        for file in files where file.pathExtension == "json" {
            let filename = file.lastPathComponent
            guard !pending.contains(filename) else { continue }
            guard let size = try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize, size < 4096,
                  let data = try? Data(contentsOf: file),
                  let job = try? decoder.decode(AccountBrowserJob.self, from: data),
                  job.isValid(filename: filename, now: Date()) else {
                try? FileManager.default.removeItem(at: file)
                continue
            }
            pending.insert(filename)
            Task {
                defer { pending.remove(filename) }
                let reply: AccountBrowserReply
                do {
                    if job.action == .open {
                        session(job.provider).show()
                        reply = AccountBrowserReply(id: job.id, provider: job.provider)
                    } else {
                        guard !reading.contains(job.provider) else {
                            throw BrowserReadError(message: "An account browser check is already running. Try again shortly.")
                        }
                        reading.insert(job.provider)
                        defer { reading.remove(job.provider) }
                        let payload = try await read(job.provider)
                        reply = AccountBrowserReply(id: job.id, provider: job.provider, payload: payload)
                    }
                } catch {
                    let message = (error as? BrowserReadError)?.message ?? "The in-app browser could not read this account. Open Account browsers to sign in, then try Check now."
                    reply = AccountBrowserReply(id: job.id, provider: job.provider, error: message)
                }
                // A cancelled or timed-out backend request must not leave a late response behind.
                if FileManager.default.fileExists(atPath: file.path) { write(reply) }
                try? FileManager.default.removeItem(at: file)
            }
        }
        // Remove abandoned responses without retaining account observations in IPC files.
        let responses = directory.appendingPathComponent("responses")
        for file in (try? FileManager.default.contentsOfDirectory(at: responses, includingPropertiesForKeys: [.contentModificationDateKey])) ?? [] {
            if let date = try? file.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate,
               Date().timeIntervalSince(date) > 300 { try? FileManager.default.removeItem(at: file) }
        }
    }

    private func write(_ reply: AccountBrowserReply) {
        guard let data = try? JSONEncoder().encode(reply) else { return }
        let response = directory.appendingPathComponent("responses/\(reply.id).json")
        let temporary = directory.appendingPathComponent("responses/.\(reply.id).tmp")
        FileManager.default.createFile(atPath: temporary.path, contents: data, attributes: [.posixPermissions: 0o600])
        do { try FileManager.default.moveItem(at: temporary, to: response) }
        catch { try? FileManager.default.removeItem(at: temporary) }
    }

    private func read(_ provider: AccountBrowserProvider) async throws -> String {
        let value = session(provider)
        guard !value.isVisible else {
            throw BrowserReadError(message: "Finish signing in in the \(provider.title) account browser, then press Done and check now. Background checks leave an open browser window alone.")
        }
        guard let script = scripts[provider.rawValue] else {
            throw BrowserReadError(message: "The account browser reader is missing. Rebuild the app.")
        }
        value.loadReadingPage()
        let start = Date()
        while Date().timeIntervalSince(start) < 35 {
            try await Task.sleep(nanoseconds: 500_000_000)
            guard !value.isVisible else {
                throw BrowserReadError(message: "Close the account browser after signing in, then try Check now.")
            }
            if value.failed { break }
            if value.finished && provider.isReadingPage(value.webView.url) {
                if let result = try? await value.webView.evaluateJavaScript(script) as? String,
                   !result.isEmpty, result.utf8.count <= 1_048_576 { return result }
            } else if value.finished && Date().timeIntervalSince(start) > 8 {
                break
            }
        }
        throw BrowserReadError(message: "Sign in to \(provider.title) under Account browsers, open its Usage or billing page, then press Done and check now. The provider may require verification or its page layout may have changed.")
    }

    private func checkNow() {
        Task {
            guard let token = try? BackgroundMonitor.environment(at: BackgroundMonitor.support)["MONITOR_API_TOKEN"] else { return }
            var request = URLRequest(url: URL(string: "http://127.0.0.1:8781/v1/overview/refresh")!)
            request.httpMethod = "POST"
            request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
            request.timeoutInterval = 150
            for _ in 0..<24 {
                guard let (data, _) = try? await URLSession.shared.data(for: request) else { return }
                let result = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
                if result?["status"] as? String != "skipped" { return }
                try? await Task.sleep(nanoseconds: 5_000_000_000)
            }
        }
    }
}

@MainActor private final class AccountBrowserSession: NSObject, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate {
    let provider: AccountBrowserProvider
    let webView: WKWebView
    private let window: NSWindow
    private let address = NSTextField(labelWithString: "")
    private var popups: [NSWindow] = []
    var finished = false
    var failed = false
    var onDone: (() -> Void)?
    var isVisible: Bool { window.isVisible || popups.contains(where: \.isVisible) }

    init(provider: AccountBrowserProvider) {
        self.provider = provider
        let configuration = WKWebViewConfiguration()
        // WebKit owns persistent sessions; no Safari cookies or tokens are copied or exported.
        configuration.websiteDataStore = .default()
        webView = WKWebView(frame: .zero, configuration: configuration)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1060, height: 800), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        super.init()
        window.title = "AI Billing Monitor · \(provider.title) account browser"
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 720, height: 600)
        window.delegate = self
        window.center()
        webView.navigationDelegate = self
        webView.uiDelegate = self
        let note = NSTextField(wrappingLabelWithString: "Sign in to \(provider.title) here once. Sessions stay in this app. Close this window when done; background checks continue without Safari.")
        note.font = .systemFont(ofSize: 12)
        address.font = .monospacedSystemFont(ofSize: 11, weight: .regular)
        address.textColor = .secondaryLabelColor
        address.stringValue = "https://" + (provider.url.host ?? "")
        let page = NSButton(title: "Open \(provider == .claude ? "Usage" : "billing") page", target: self, action: #selector(openPage))
        let done = NSButton(title: "Done and check now", target: self, action: #selector(done))
        let actions = NSStackView(views: [page, done])
        actions.orientation = .horizontal
        actions.spacing = 12
        let header = NSStackView(views: [note, address, actions])
        header.orientation = .vertical
        header.alignment = .leading
        header.spacing = 7
        header.edgeInsets = NSEdgeInsets(top: 12, left: 16, bottom: 12, right: 16)
        let content = NSView()
        window.contentView = content
        for view in [header, webView] { view.translatesAutoresizingMaskIntoConstraints = false; content.addSubview(view) }
        NSLayoutConstraint.activate([
            note.widthAnchor.constraint(lessThanOrEqualTo: header.widthAnchor, constant: -32),
            header.topAnchor.constraint(equalTo: content.topAnchor), header.leadingAnchor.constraint(equalTo: content.leadingAnchor), header.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            webView.topAnchor.constraint(equalTo: header.bottomAnchor), webView.leadingAnchor.constraint(equalTo: content.leadingAnchor), webView.trailingAnchor.constraint(equalTo: content.trailingAnchor), webView.bottomAnchor.constraint(equalTo: content.bottomAnchor)
        ])
    }

    func show() {
        if webView.url == nil { loadReadingPage() }
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
    }
    func loadReadingPage() {
        failed = false; finished = false
        webView.load(URLRequest(url: provider.url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30))
    }
    @objc private func openPage() { loadReadingPage() }
    @objc private func done() {
        window.orderOut(nil); onDone?()
        NSRunningApplication.runningApplications(withBundleIdentifier: "au.david.aibillingmonitor").first?.activate(options: [])
    }
    func windowShouldClose(_ sender: NSWindow) -> Bool { sender.orderOut(nil); if sender === window { onDone?() }; return false }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard webView === self.webView else {
            popups.first(where: { $0.contentView === webView })?.title = "AI Billing Monitor · Sign-in: https://" + (webView.url?.host ?? "")
            return
        }
        finished = true
        address.stringValue = "https://" + (webView.url?.host ?? "")
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { if webView === self.webView { failed = true } }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { if webView === self.webView { failed = true } }
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        // Sign-in redirects stay in WebKit. Never bypass TLS or open executable/file URLs.
        decisionHandler(navigationAction.request.url?.scheme == "https" || navigationAction.request.url?.absoluteString == "about:blank" ? .allow : .cancel)
    }
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard window.isVisible else { return nil }
        let child = WKWebView(frame: .zero, configuration: configuration)
        child.navigationDelegate = self; child.uiDelegate = self
        let popup = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 850, height: 750), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        popup.title = "AI Billing Monitor · \(provider.title) sign-in"
        popup.contentView = child; popup.delegate = self; popup.isReleasedWhenClosed = false
        popups.append(popup); popup.center(); popup.makeKeyAndOrderFront(nil)
        return child
    }
    func webViewDidClose(_ webView: WKWebView) { popups.first(where: { $0.contentView === webView })?.orderOut(nil) }
}
