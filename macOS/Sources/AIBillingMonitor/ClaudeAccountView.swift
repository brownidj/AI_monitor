import SwiftUI

let claudeUsageURL = URL(string: "https://claude.ai/settings/usage")!

private struct ClaudeWindowInput: Identifiable {
    var id: String { label }
    var label: String
    var enabled = false
    var used = ""
    var resetsAt: Date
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
    private let plans = ["Not specified", "Pro", "Max 5x", "Max 20x", "Team", "Enterprise"]
    private var valid: Bool {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        return !trimmed.isEmpty && trimmed.count <= 120 && windows.filter(\.enabled).allSatisfy {
            $0.percentage != nil && $0.resetsAt > observedAt
        }
    }

    private func save(clear: Bool = false) {
        saving = true
        failure = nil
        Task {
            defer { saving = false }
            do {
                if clear {
                    _ = try await model.request("/v1/claude/account", method: "DELETE")
                } else {
                    let formatter = ISO8601DateFormatter()
                    let readings: [Record] = windows.filter(\.enabled).map {
                        ["label": $0.label, "used_percent": $0.percentage!,
                         "resets_at": formatter.string(from: $0.resetsAt)]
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
            Text("Claude subscription account").font(.title2.bold())
            Text("Record your subscription and the usage shown in Claude. This account label is saved on this Mac; no password or API key is needed.")
                .foregroundStyle(.secondary)
            Link("Open Claude Settings → Usage…", destination: claudeUsageURL)
            ScrollView {
                Form {
                    TextField("Account name or email", text: $name)
                    Picker("Plan", selection: $plan) {
                        ForEach(plans, id: \.self) { Text($0).tag($0) }
                    }
                    DatePicker("Usage observed at", selection: $observedAt, in: ...Date())
                    ForEach($windows) { $window in
                        SwiftUI.Section {
                            Toggle(window.label, isOn: $window.enabled)
                            if window.enabled {
                                TextField("Used (%)", text: $window.used, prompt: Text("0–100 as shown by Claude"))
                                DatePicker("Resets at", selection: $window.resetsAt)
                            }
                        }
                    }
                }.formStyle(.grouped)
            }
            Text("Enable each window shown for the models you use and enter its percentage and reset time. Leave unreported windows off. Without usage, the card shows Unknown. These are manual readings; Check now does not refresh them. After a recorded reset, confirm usage again.")
                .font(.caption).foregroundStyle(.secondary)
            if let failure { Text(failure).foregroundStyle(.red).textSelection(.enabled) }
            HStack {
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                if !account.isEmpty {
                    Button("Remove from monitor") { save(clear: true) }.disabled(saving)
                }
                Spacer()
                Button(saving ? "Saving…" : "Save") { save() }
                    .buttonStyle(.borderedProminent).disabled(saving || !valid)
            }
        }.padding(26).frame(width: 600, height: 660)
            .onAppear {
                name = account.text("account")
                plan = account.text("plan").isEmpty ? "Not specified" : account.text("plan")
                for index in windows.indices {
                    if let reading = account.records("windows").first(where: { $0.text("label") == windows[index].label }) {
                        windows[index].enabled = true
                        windows[index].used = reading.number("used_percent").map { NSDecimalNumber(decimal: $0).stringValue } ?? ""
                        windows[index].resetsAt = ISO8601DateFormatter().date(from: reading.text("resets_at")) ?? windows[index].resetsAt
                    }
                }
            }
    }
}
