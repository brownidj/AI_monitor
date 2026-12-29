import SwiftUI

struct AccountBrowsersView: View {
    @EnvironmentObject private var model: AppModel
    @State private var claudeAccount = ""
    @State private var organization = ""
    private var claude: Record { model.overview.records("cards").first { $0.text("id") == "claude" } ?? [:] }
    private var openai: Record { model.overview.records("cards").first { $0.text("id") == "api_spending" } ?? [:] }

    private func connect(_ provider: String) {
        model.perform {
            if provider == "claude" {
                _ = try await model.request("/v1/claude/sync", method: "PUT", body: [
                    "enabled": true, "account": claudeAccount.trimmingCharacters(in: .whitespacesAndNewlines), "browser": "in_app"
                ])
            } else {
                _ = try await model.request("/v1/openai/credit-sync", method: "PUT", body: [
                    "enabled": true, "organization": organization.trimmingCharacters(in: .whitespacesAndNewlines), "browser": "in_app"
                ])
            }
            _ = try await model.request("/v1/browser/open", method: "POST", body: ["provider": provider])
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                Text("Account browsers").font(.largeTitle.bold())
                Text("Sign in once inside this app for automatic Claude allowance and OpenAI available-credit checks. Close the browser windows when done; checks continue through the background helper without Safari.")
                    .foregroundStyle(.secondary)
                Panel(title: "Claude subscription allowance") {
                    TextField("Account name shown in Claude’s sidebar", text: $claudeAccount)
                    Text("Use the exact display name shown by Claude. It is checked before accepting a reading.")
                        .font(.caption).foregroundStyle(.secondary)
                    Button("Connect Claude in-app browser…") { connect("claude") }
                        .buttonStyle(.borderedProminent)
                        .disabled(model.busy || claudeAccount.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    if !claude.text("error").isEmpty { Text(claude.text("error")).font(.caption).foregroundStyle(.orange) }
                }
                Panel(title: "OpenAI available API credit") {
                    TextField("OpenAI organization name", text: $organization)
                    Text("Use the organization matching this monitor’s OpenAI Admin key, and select it on the billing page after signing in.")
                        .font(.caption).foregroundStyle(.secondary)
                    Button("Connect OpenAI in-app browser…") { connect("openai") }
                        .buttonStyle(.borderedProminent)
                        .disabled(model.busy || organization.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    if !openai.object("credit_sync").text("error").isEmpty {
                        Text(openai.object("credit_sync").text("error")).font(.caption).foregroundStyle(.orange)
                    }
                }
                Text("Safari logins are separate. Complete sign-in and any verification directly on the provider’s page, then press Done and check now. WebKit keeps the browser session locally; the monitor does not copy Safari cookies or extract authentication tokens. Providers may occasionally require you to sign in again.")
                    .font(.callout).foregroundStyle(.secondary)
                Panel(title: "Already independent of Safari") {
                    Text("OpenAI API spending and free-token usage use your configured Admin key. Codex uses its own CLI sign-in. These checks do not need a browser window or Safari tab.")
                }
            }.padding(28)
        }.onAppear {
            claudeAccount = claude.object("sync").text("account")
            organization = openai.object("credit_sync").text("organization")
        }
    }
}
