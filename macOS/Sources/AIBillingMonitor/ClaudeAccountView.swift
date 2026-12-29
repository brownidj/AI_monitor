import SwiftUI

let claudeUsageURL = URL(string: "https://claude.ai/settings/usage")!

private struct ClaudeWindowInput: Identifiable {
    var id: String { label }
    var label: String
    var enabled = false
    var used = ""
    var resetsAt: Date
    var notStarted = false
    var percentage: Double? {
        guard let value = Double(used.trimmingCharacters(in: .whitespacesAndNewlines)),
              value.isFinite, (0...100).contains(value) else { return nil }
        return value
    }
}

struct ClaudeAccountForm: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    var account: Record
    var sync: Record
    var manualAccount: Record
    @State private var automatic = true
    @State private var browser = "in_app"
    @State private var name = ""
    @State private var plan = "Not specified"
    @State private var observedAt = Date()
    @State private var windows = [
        ClaudeWindowInput(label: "Current session", resetsAt: Date().addingTimeInterval(5 * 3600)),
        ClaudeWindowInput(label: "Weekly · all models", resetsAt: Date().addingTimeInterval(7 * 86400)),
        ClaudeWindowInput(label: "Weekly · Sonnet", resetsAt: Date().addingTimeInterval(7 * 86400))
    ]
    @State private var saving = false
    @State private var failure: String?
    private let plans = ["Not specified", "Pro", "Max", "Max 5x", "Max 20x", "Team", "Enterprise"]
    private var valid: Bool {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        return !trimmed.isEmpty && trimmed.count <= 120 && (automatic || windows.filter(\.enabled).allSatisfy {
            $0.notStarted || ($0.percentage != nil && $0.resetsAt > observedAt)
        })
    }

    private func save(clear: Bool = false) {
        saving = true
        failure = nil
        Task {
            defer { saving = false }
            do {
                if clear {
                    _ = try await model.request("/v1/claude/account", method: "DELETE")
                } else if automatic {
                    _ = try await model.request("/v1/claude/sync", method: "PUT", body: [
                        "enabled": true, "account": name.trimmingCharacters(in: .whitespacesAndNewlines), "browser": browser
                    ])
                    _ = try await model.request("/v1/overview/refresh", method: "POST")
                } else {
                    let formatter = ISO8601DateFormatter()
                    let readings: [Record] = windows.filter(\.enabled).map {
                        var value: Record = ["label": $0.label,
                                             "used_percent": $0.notStarted ? 0 : $0.percentage!,
                                             "not_started": $0.notStarted]
                        if !$0.notStarted { value["resets_at"] = formatter.string(from: $0.resetsAt) }
                        return value
                    }
                    _ = try await model.request("/v1/claude/account", method: "PUT", body: [
                        "account": name.trimmingCharacters(in: .whitespacesAndNewlines),
                        "plan": plan, "observed_at": formatter.string(from: observedAt),
                        "windows": readings
                    ])
                }
                try await model.reload()
                dismiss()
            } catch { failure = error.localizedDescription }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Claude subscription monitoring").font(.title2.bold())
            Text("Connect a signed-in Usage page in the in-app browser or Safari, or record usage manually. In-app browser sessions stay in WebKit; authentication tokens are not extracted.")
                .foregroundStyle(.secondary)
            Link("Open Claude Settings → Usage…", destination: claudeUsageURL)
            ScrollView {
                Form {
                    Toggle("Update automatically", isOn: $automatic)
                    if automatic {
                        Picker("Browser", selection: $browser) {
                            Text("In-app browser").tag("in_app")
                            Text("Safari").tag("safari")
                        }
                        if browser == "in_app" {
                            Button("Open in-app Claude browser…") {
                                Task { do { _ = try await model.request("/v1/browser/open", method: "POST", body: ["provider": "claude"]) } catch { failure = error.localizedDescription } }
                            }
                        }
                    }
                    TextField(automatic ? "Account name shown in Claude’s sidebar" : "Account name or email", text: $name)
                    if !automatic {
                    Picker("Plan", selection: $plan) {
                        ForEach(plans, id: \.self) { Text($0).tag($0) }
                    }
                    DatePicker("Usage observed at", selection: $observedAt, in: ...Date())
                    ForEach($windows) { $window in
                        SwiftUI.Section {
                            Toggle(window.label, isOn: $window.enabled)
                            if window.enabled {
                                if window.label == "Current session" {
                                    Toggle("Session has not started yet", isOn: $window.notStarted)
                                }
                                if !window.notStarted {
                                TextField("Used (%)", text: $window.used, prompt: Text("0–100 as shown by Claude"))
                                DatePicker("Resets at", selection: $window.resetsAt)
                                }
                            }
                        }
                    }
                    }
                }.formStyle(.grouped)
            }
            Text(automatic
                 ? (browser == "in_app" ? "Sign in once in the in-app browser, then press Done and check now. Its window can stay closed during background checks; Safari is not needed. The account name must match." : "Keep exactly one signed-in Claude Usage tab open in Safari. Checks run every five minutes and with Check now. The sidebar account name must match.")
                 : "Enter every relevant window shown in Claude. Saving manual usage turns automatic checks off. Re-enabling them preserves this reading as fallback. After a recorded reset, confirm usage again.")
                .font(.caption).foregroundStyle(.secondary)
            if automatic && browser == "safari" {
                Text("Safari needs Develop → Allow JavaScript from Apple Events, and macOS Privacy & Security → Automation must allow this monitor to control Safari.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if automatic && !sync.text("error").isEmpty {
                Text(sync.text("error")).font(.caption).foregroundStyle(.orange)
            }
            if let failure { Text(failure).foregroundStyle(.red).textSelection(.enabled) }
            HStack {
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                if !account.isEmpty || sync.flag("enabled") {
                    Button("Remove from monitor") { save(clear: true) }.disabled(saving)
                }
                Spacer()
                Button(saving ? "Saving…" : "Save") { save() }
                    .buttonStyle(.borderedProminent).disabled(saving || !valid)
            }
        }.padding(26).frame(width: 600, height: 660)
            .onAppear {
                automatic = sync.flag("enabled") || (account.isEmpty && manualAccount.isEmpty)
                browser = sync.text("account").isEmpty ? "in_app" : (sync.text("browser").isEmpty ? "safari" : sync.text("browser"))
                let saved = manualAccount.isEmpty ? account : manualAccount
                name = automatic && !sync.text("account").isEmpty ? sync.text("account") : saved.text("account")
                plan = saved.text("plan").isEmpty ? "Not specified" : saved.text("plan")
                for index in windows.indices {
                    if let reading = saved.records("windows").first(where: { $0.text("label") == windows[index].label }) {
                        windows[index].enabled = true
                        windows[index].used = reading.number("used_percent").map { NSDecimalNumber(decimal: $0).stringValue } ?? ""
                        windows[index].resetsAt = ISO8601DateFormatter().date(from: reading.text("resets_at")) ?? windows[index].resetsAt
                        windows[index].notStarted = reading.flag("not_started")
                    }
                }
            }
    }
}
