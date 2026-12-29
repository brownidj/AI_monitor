import SwiftUI

struct CreditWarningView: View {
    var warning: Record
    var urgent: Bool { warning.text("severity") == "urgent" }
    var tint: Color { urgent ? .red : .orange }
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: urgent ? "exclamationmark.octagon.fill" : "exclamationmark.triangle.fill")
                .foregroundStyle(tint)
            VStack(alignment: .leading, spacing: 4) {
                Text(warning.text("title")).font(.headline).foregroundStyle(tint)
                Text(warning.text("message")).font(.callout)
                if !warning.text("reset_at").isEmpty {
                    Text("Recorded reset: \(dateText(warning.text("reset_at")))")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
        .background(tint.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
        .accessibilityElement(children: .combine)
    }
}

struct AllowanceOverview: View {
    @EnvironmentObject var model: AppModel
    @State private var showPools = false
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("Remaining capacity").font(.title2.bold())
                Spacer()
                Button("Configure free API pools…") { showPools = true }
            }
            Text("Live means provider-reported data, refreshed periodically. Estimated and manual balances are labelled separately. Check each card’s update time.")
                .font(.caption).foregroundStyle(.secondary)
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 260), spacing: 16, alignment: .top)], spacing: 16) {
                ForEach(model.overview.records("cards"), id: \.idValue) { card in
                    AllowanceCard(card: card)
                }
            }
            Text("Token, Codex and configured JetBrains checks run every 5 minutes while monitoring is enabled. Provider reporting can lag. API spending uses your configured cost-check interval.")
                .font(.caption).foregroundStyle(.secondary)
        }.sheet(isPresented: $showPools) { FreePoolsForm() }
    }
}

struct AllowanceCard: View {
    var card: Record
    @State private var showAPICredit = false
    @State private var showClaude = false
    private var detailLines: [String] { card["details"] as? [String] ?? [] }
    private var isAPISpending: Bool { card.text("id") == "api_spending" }
    var sourceColor: Color {
        switch card.text("source") { case "live": .green; case "manual": .purple; default: .orange }
    }
    var status: String {
        switch card.text("data_status") {
        case "current": "Up to date"
        case "stale": "Stale — check update time"
        case "waiting_for_reset": "Waiting for reset · recorded balance"
        case "reset_due": "Reset due — confirm balance"
        case "not_configured": "Setup needed"
        case "future_observation": "Check observation date"
        default: "Data unavailable"
        }
    }
    private var sourceBadge: some View {
        Text(card.text("usage_source") == "in_app_browser" ? "In-app · automatic" : card.text("usage_source") == "safari_usage" ? "Safari · automatic" : card.flag("manual_fallback") ? "Manual fallback" : card.text("source").capitalized).font(.caption.bold())
            .padding(.horizontal, 8).padding(.vertical, 4)
            .background(sourceColor.opacity(0.12), in: Capsule()).foregroundStyle(sourceColor)
    }
    private var capacityStatus: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let percent = card.number("used_percent") {
                CapacityUsageBar(usedPercent: NSDecimalNumber(decimal: percent).doubleValue)
            }
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(status).fontWeight(.medium)
                    .foregroundStyle(card.text("data_status") == "current" ? Color.secondary : Color.orange)
                Spacer(minLength: 0)
                Text("Reset: \(card.text("reset_at").isEmpty ? "Unknown" : dateText(card.text("reset_at")))")
                    .multilineTextAlignment(.trailing)
            }.font(.caption).foregroundStyle(.secondary)
        }
    }
    private var apiCreditDetails: some View {
        let credit = card.object("available_credit")
        let sync = card.object("credit_sync")
        return VStack(alignment: .leading, spacing: 8) {
            Text("Available API credit").fontWeight(.semibold)
            Text(credit.text("source") == "in_app_browser" ? "In-app · automatic" : credit.text("source") == "safari_billing" ? "Safari · automatic" : "Manual")
                .foregroundStyle(credit.text("source") != "manual" ? .green : .purple)
            if credit.number("balance") != nil {
                Text("Last observed: \(dateText(credit.text("observed_at")))")
                if credit.text("data_status") != "current" {
                    Text(credit.text("data_status") == "future_observation"
                         ? "Check observation date" : "Stale — confirm on OpenAI billing")
                        .foregroundStyle(.orange)
                }
            }
            Text(sync.flag("enabled")
                 ? (sync.text("browser") == "in_app" ? "Checks the in-app billing session every 5 minutes. Its window can stay closed." : "Checks Safari’s signed-in billing page every 5 minutes. Keep that tab open.")
                 : "Automatic checks are off. Connect an account browser to refresh this balance.")
            if !sync.text("error").isEmpty {
                Text(sync.text("error")).foregroundStyle(.orange).textSelection(.enabled)
            }
            Button("Configure API credit…") { showAPICredit = true }
            Link("Open OpenAI billing…", destination: openAIBillingURL)
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top) {
                Text(card.text("title")).font(.headline)
                Spacer(minLength: 4)
                if !isAPISpending { sourceBadge }
            }
            Text(card.text("remaining")).font(.system(size: 25, weight: .semibold, design: .rounded))
                .monospacedDigit().textSelection(.enabled)
            Text(isAPISpending ? "Monthly budget remaining" : "Remaining capacity")
                .font(.caption).foregroundStyle(.secondary)
            if isAPISpending {
                Divider()
                Text("Available API credit").font(.subheadline.bold())
                Text(card.object("available_credit").number("balance").map { money($0, currency: "USD") } ?? "Unknown")
                    .font(.title2.bold()).monospacedDigit().textSelection(.enabled)
            } else {
                capacityStatus
            }
            if card.text("id") == "claude" && card.object("account").isEmpty {
                Button("Add Claude account…") { showClaude = true }
            }
            DisclosureGroup("Details") {
                VStack(alignment: .leading, spacing: 8) {
                    if isAPISpending {
                        sourceBadge
                        capacityStatus
                    }
                    if !card.object("credit_warning").isEmpty {
                        CreditWarningView(warning: card.object("credit_warning"))
                    }
                    if card.text("id").hasPrefix("jetbrains:") {
                        IDEAssignmentsView(licenceID: card.text("licence_id"), assignment: card.object("ide_assignments"), usage: card.object("ide_usage"))
                        IDEProfileDetails(usage: card.object("ide_usage"))
                    }
                    Text("Updated: \(card.text("last_updated").isEmpty ? "Never" : dateText(card.text("last_updated")))")
                        .textSelection(.enabled)
                    ForEach(Array(detailLines.enumerated()), id: \.offset) { _, detail in
                        Text(detail).textSelection(.enabled)
                    }
                    ForEach(Array(card.records("windows").enumerated()), id: \.offset) { _, window in
                        Text(window.flag("not_started") ? "\(window.text("label")) starts with your first message" : "\(window.text("label")) resets \(dateText(window.text("resets_at")))")
                    }
                    if !card.text("error").isEmpty {
                        Text(card.text("error")).foregroundStyle(.orange)
                            .textSelection(.enabled)
                    }
                    if isAPISpending {
                        Divider()
                        apiCreditDetails
                    }
                    if card.text("id") == "claude" {
                        Text(card.object("sync").flag("enabled") ? (card.object("sync").text("browser") == "in_app" ? "Automatic in-app checks · every five minutes" : "Automatic Safari checks · every five minutes") : "Automatic checks are off · manual entry available")
                        Button("Configure Claude account…") { showClaude = true }
                        Link("Open Claude usage…", destination: claudeUsageURL)
                    }
                }.font(.caption).foregroundStyle(.secondary).padding(.top, 6)
            }.font(.caption)
        }.padding(18).frame(maxWidth: .infinity, alignment: .topLeading)
            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 16))
            .overlay(RoundedRectangle(cornerRadius: 16).stroke(.quaternary))
            .sheet(isPresented: $showAPICredit) {
                APICreditForm(credit: card.object("available_credit"), sync: card.object("credit_sync"))
            }
            .sheet(isPresented: $showClaude) {
                ClaudeAccountForm(account: card.object("account"), sync: card.object("sync"), manualAccount: card.object("manual_account"))
            }
    }
}

struct APICreditForm: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) var dismiss
    var credit: Record
    var sync: Record
    @State private var automatic = true
    @State private var browser = "in_app"
    @State private var organization = ""
    @State private var balance = ""
    @State private var observedAt = Date()
    @State private var saving = false
    @State private var failure: String?
    private var amount: Decimal? {
        let value = balance.trimmingCharacters(in: .whitespacesAndNewlines)
        guard value.range(of: #"^-?\d{1,12}(\.\d{1,8})?$"#, options: .regularExpression) != nil else { return nil }
        return Decimal(string: value, locale: Locale(identifier: "en_US_POSIX"))
    }
    private func save(clear: Bool = false) {
        saving = true
        failure = nil
        Task {
            defer { saving = false }
            do {
                if clear {
                    _ = try await model.request("/v1/openai/credit-balance", method: "DELETE")
                } else if automatic {
                    _ = try await model.request("/v1/openai/credit-sync", method: "PUT", body: [
                        "enabled": true, "organization": organization.trimmingCharacters(in: .whitespacesAndNewlines), "browser": browser
                    ])
                    _ = try await model.request("/v1/overview/refresh", method: "POST")
                } else if let amount {
                    let value: Record = ["balance": NSDecimalNumber(decimal: amount).stringValue,
                                         "currency": "USD",
                                         "observed_at": ISO8601DateFormatter().string(from: observedAt)]
                    _ = try await model.request("/v1/openai/credit-balance", method: "PUT", body: value)
                }
                try await model.reload()
                dismiss()
            } catch { failure = error.localizedDescription }
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Available OpenAI API credit").font(.title2.bold())
            Text("Sign in to billing and select the organization matching this monitor’s OpenAI key. Automatic checks read only the labelled API credit balance and organization; no purchases are made.")
            Link("Review OpenAI billing…", destination: openAIBillingURL)
            Form {
                Toggle("Update automatically", isOn: $automatic)
                if automatic {
                    Picker("Browser", selection: $browser) {
                        Text("In-app browser").tag("in_app")
                        Text("Safari").tag("safari")
                    }
                    TextField("OpenAI organization name", text: $organization)
                    if browser == "in_app" {
                        Button("Open in-app billing browser…") {
                            Task { do { _ = try await model.request("/v1/browser/open", method: "POST", body: ["provider": "openai"]) } catch { failure = error.localizedDescription } }
                        }
                    }
                } else {
                    TextField("Available credit (US$)", text: $balance)
                    DatePicker("Observed at", selection: $observedAt, in: ...Date())
                }
            }
            Text(automatic
                 ? (browser == "in_app" ? "Sign in once in the in-app browser, then close its window. Background checks continue without Safari. Safari sessions are not copied; select the correct organization after signing in." : "Safari must allow JavaScript from Apple Events and macOS Automation access. Keep one signed-in billing overview tab open. The previous balance stays visible if a check fails.")
                 : "Saving a manual balance turns automatic checks off. Manual observations become stale after 48 hours; automatic readings after 10 minutes or a failed check.")
                .font(.caption).foregroundStyle(.secondary)
            if let failure { Text(failure).foregroundStyle(.red) }
            HStack {
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                if credit.number("balance") != nil {
                    Button("Clear recorded balance") { save(clear: true) }.disabled(saving)
                }
                Spacer()
                Button(saving ? "Saving…" : "Save") { save() }
                    .buttonStyle(.borderedProminent)
                    .disabled(saving || (automatic ? organization.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty : amount == nil))
            }
        }.padding(26).frame(width: 560)
            .onAppear {
                automatic = sync.flag("enabled") || credit.number("balance") == nil
                browser = sync.text("organization").isEmpty ? "in_app" : (sync.text("browser").isEmpty ? "safari" : sync.text("browser"))
                organization = sync.text("organization")
                balance = credit.number("balance").map { NSDecimalNumber(decimal: $0).stringValue } ?? ""
                let formatter = ISO8601DateFormatter()
                formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
                observedAt = formatter.date(from: credit.text("observed_at"))
                    ?? ISO8601DateFormatter().date(from: credit.text("observed_at")) ?? Date()
            }
    }
}

struct CapacityUsageBar: View {
    var usedPercent: Double
    private var used: Double { min(100, max(0, usedPercent)) }
    var body: some View {
        VStack(spacing: 5) {
            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    Rectangle().fill(Color.green)
                    Rectangle().fill(Color.red)
                        .frame(width: geometry.size.width * used / 100)
                }.clipShape(Capsule())
            }.frame(height: 6)
            HStack {
                Text("Used \(used, specifier: "%.0f")%").foregroundStyle(.red)
                Spacer()
                Text("Remaining \(100 - used, specifier: "%.0f")%").foregroundStyle(.green)
            }.font(.caption2).monospacedDigit()
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Capacity")
        .accessibilityValue("\(used, specifier: "%.0f") percent used, \(100 - used, specifier: "%.0f") percent remaining")
    }
}

struct FreePoolsForm: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) var dismiss
    @State private var enrollment = "unconfirmed"
    @State private var allProjects = false
    @State private var projects = ""
    @State private var largeLimit = "1000000"
    @State private var smallLimit = "10000000"
    @State private var largeModels = ""
    @State private var smallModels = ""
    @State private var failure: String?
    @State private var saving = false
    func names(_ value: String) -> [String] {
        value.split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
    }
    var valid: Bool {
        (Int(largeLimit) ?? 0) > 0 && (Int(smallLimit) ?? 0) > 0 && !names(largeModels).isEmpty && !names(smallModels).isEmpty && (enrollment != "enrolled" || allProjects || !names(projects).isEmpty)
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Daily free API pools").font(.title2.bold())
            Text("Record the offer and sharing scope shown in your OpenAI account. These settings only configure this monitor; they do not enable data sharing or change billing.").foregroundStyle(.secondary)
            Form {
                Picker("Enrollment", selection: $enrollment) {
                    Text("Not confirmed").tag("unconfirmed")
                    Text("I confirmed enrollment").tag("enrolled")
                    Text("Not enrolled").tag("disabled")
                }
                Toggle("Sharing is enabled for all API projects", isOn: $allProjects)
                if !allProjects { TextField("Shared project IDs, comma-separated", text: $projects) }
                TextField("Larger-model daily token allowance", text: $largeLimit)
                TextField("Eligible larger models, comma-separated", text: $largeModels, axis: .vertical).lineLimit(2...4)
            }
            Link("Review OpenAI data sharing settings…", destination: URL(string: "https://platform.openai.com/settings/organization/data-controls/sharing")!)
            Text("Sharing can allow inputs and outputs to be used for model improvement. Only include projects you have chosen to share. Estimates can lag and are not a guaranteed free balance. Reset is midnight UTC; tools may still incur charges.")
                .font(.caption).foregroundStyle(.secondary)
            if let failure { Text(failure).foregroundStyle(.red) }
            HStack {
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Spacer()
                Button(saving ? "Saving…" : "Save") {
                    saving = true
                    Task {
                        defer { saving = false }
                        do {
                            let value: Record = ["enrollment": enrollment, "all_projects": allProjects, "project_ids": names(projects), "large_limit": Int(largeLimit)!, "small_limit": Int(smallLimit)!, "large_models": names(largeModels), "small_models": names(smallModels)]
                            _ = try await model.request("/v1/overview/free-pools", method: "PUT", body: value)
                            try await model.reload()
                            dismiss()
                        } catch { failure = error.localizedDescription }
                    }
                }.buttonStyle(.borderedProminent).disabled(!valid || saving)
            }
        }.padding(26).frame(width: 650)
            .onAppear {
                let value = model.freePoolSettings
                enrollment = value.text("enrollment"); allProjects = value.flag("all_projects")
                projects = (value["project_ids"] as? [String] ?? []).joined(separator: ", ")
                largeLimit = value.number("large_limit").map { NSDecimalNumber(decimal: $0).stringValue } ?? largeLimit
                smallLimit = value.number("small_limit").map { NSDecimalNumber(decimal: $0).stringValue } ?? smallLimit
                largeModels = (value["large_models"] as? [String] ?? []).joined(separator: ", ")
                smallModels = (value["small_models"] as? [String] ?? []).joined(separator: ", ")
            }
    }
}
