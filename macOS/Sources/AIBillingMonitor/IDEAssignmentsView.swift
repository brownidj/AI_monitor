import SwiftUI

struct IDEAssignmentsView: View {
    var licenceID: String
    var assignment: Record
    var usage: Record
    @State private var showAssignments = false
    private var ides: [String] { usage["ides"] as? [String] ?? [] }
    private var detected: [String] { usage["detected_ides"] as? [String] ?? [] }
    private var manual: [String] { usage["manual_ides"] as? [String] ?? [] }
    private var description: String {
        !ides.isEmpty ? ides.joined(separator: " · ") : usage.flag("manual_empty") ? "No IDEs assigned" : "Assignment unknown"
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if !ides.isEmpty {
                Text("Used by IDEs: \(description)")
                .font(.caption).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            }
            if !detected.isEmpty {
                Text("Installed IDEs · Detected from settings · Checked \(dateText(usage.text("checked_at")))")
                    .font(.caption2).foregroundStyle(.secondary)
            }
            if !manual.isEmpty || usage.flag("manual_empty") && detected.isEmpty {
                Text("Manual fallback\(detected.isEmpty ? "" : ": " + manual.joined(separator: " · ")) · Confirmed \(dateText(usage.text("manual_confirmed_at")))")
                    .font(.caption2).foregroundStyle(.secondary)
            }
            Button("Manage IDE assignments…") { showAssignments = true }
                .font(.caption)
        }
        .sheet(isPresented: $showAssignments) {
            IDEAssignmentsForm(licenceID: licenceID, assignment: assignment, usage: usage)
        }
    }
}

struct IDEProfileDetails: View {
    var usage: Record
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if (usage["ides"] as? [String] ?? []).isEmpty {
                Text(usage.flag("manual_empty") ? "Used by IDEs: No IDEs assigned" : "Used by IDEs: Assignment unknown")
                if !usage.text("checked_at").isEmpty {
                    Text("Settings checked \(dateText(usage.text("checked_at"))) · No matching selection detected")
                }
            }
            if !usage.records("old_profiles").isEmpty {
                Text("Old saved IDE profiles").fontWeight(.semibold)
                ForEach(usage.records("old_profiles"), id: \.profileKey) { profile in
                    Text("\(profile.text("display_name")) · No matching installed version")
                    if !profile.text("settings_updated_at").isEmpty {
                        Text("Settings saved: \(dateText(profile.text("settings_updated_at")))")
                    }
                }
            }
            if let names = usage["hidden_manual_ides"] as? [String], !names.isEmpty {
                Text("Manual entries without a verified installed version: \(names.joined(separator: ", "))")
            }
        }.font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
    }
}

private struct IDEAssignmentsForm: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss
    var licenceID: String
    var assignment: Record
    var usage: Record
    @State private var selected = Set<String>()
    @State private var otherIDEs = ""
    @State private var confirmedAt = Date()
    @State private var saving = false
    @State private var failure: String?
    private let knownIDEs = [
        "PyCharm", "IntelliJ IDEA", "WebStorm", "CLion", "GoLand", "PhpStorm",
        "Rider", "RubyMine", "RustRover", "DataGrip", "Android Studio"
    ]
    private var names: [String] {
        knownIDEs.filter { selected.contains($0) } + otherIDEs.components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
    }
    private var valid: Bool { names.count <= 20 && names.allSatisfy { $0.count <= 120 } }

    private var detectedSettings: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Installed IDEs detected from settings").font(.headline)
            Text("Last checked: \(dateText(usage.text("checked_at")))")
            if usage.records("detected_profiles").isEmpty {
                Text("No installed IDE has a verified selection matching this licence.")
            }
            ForEach(usage.records("detected_profiles"), id: \.profileKey) { profile in
                Text("\(profile.text("display_name")) · Settings saved \(dateText(profile.text("settings_updated_at")))")
            }
            if !usage.text("message").isEmpty { Text(usage.text("message")) }
            if !usage.records("unresolved_profiles").isEmpty {
                DisclosureGroup("Profiles without a matched licence") {
                    VStack(alignment: .leading, spacing: 6) {
                        ForEach(usage.records("unresolved_profiles"), id: \.profileKey) { profile in
                            Text("\(profile.text("display_name")): \(profile.text("reason"))")
                        }
                    }.padding(.top, 4)
                }
            }
            Text("Only versions verified as installed appear in Used by IDEs. Old saved profiles are in the card’s Details. A saved selection does not establish active credit use.")
        }.font(.caption).foregroundStyle(.secondary)
    }

    private func save(unknown: Bool = false) {
        saving = true
        failure = nil
        Task {
            defer { saving = false }
            do {
                if unknown {
                    var components = URLComponents()
                    components.queryItems = [URLQueryItem(name: "licence_id", value: licenceID)]
                    _ = try await model.request("/v1/jetbrains/ide-assignments?" + (components.percentEncodedQuery ?? ""), method: "DELETE")
                } else {
                    _ = try await model.request("/v1/jetbrains/ide-assignments", method: "PUT", body: [
                        "licence_id": licenceID, "ides": names,
                        "confirmed_at": ISO8601DateFormatter().string(from: confirmedAt)
                    ])
                }
                try await model.reload()
                dismiss()
            } catch { failure = error.localizedDescription }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text("Manage IDE assignments").font(.title2.bold())
            Text("JetBrains licence · \(licenceID)").font(.headline).textSelection(.enabled)
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    detectedSettings
                    Divider()
                    Text("Manual fallback").font(.headline)
                    Text("Select IDEs whose licence cannot be detected, or enter specific versions under Other IDEs. Saved settings take priority for matching IDEs; manual entries are retained.")
                        .foregroundStyle(.secondary)
                    LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], alignment: .leading, spacing: 10) {
                        ForEach(knownIDEs, id: \.self) { name in
                            Toggle(name, isOn: Binding(
                                get: { selected.contains(name) },
                                set: { enabled in
                                    if enabled { selected.insert(name) } else { selected.remove(name) }
                                }
                            )).toggleStyle(.checkbox)
                        }
                    }
                    TextField("Other IDEs or versions, one per line", text: $otherIDEs, axis: .vertical)
                        .lineLimit(3...5)
                    DatePicker("Last confirmed", selection: $confirmedAt, in: ...Date())
                    Text("Manual fallback entries do not change any IDE’s licence selection. Save with no IDEs selected to record No IDEs assigned when there are no detections.")
                        .font(.caption).foregroundStyle(.secondary)
                    if !(usage["hidden_manual_ides"] as? [String] ?? []).isEmpty {
                        Text("Manual entries without a verified installed version stay saved and appear only in Details.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    if !(usage["overridden_manual_ides"] as? [String] ?? []).isEmpty {
                        Text("Saved manual entries superseded by detected settings: \((usage["overridden_manual_ides"] as? [String] ?? []).joined(separator: ", ")).")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            if let failure { Text(failure).foregroundStyle(.red).textSelection(.enabled) }
            HStack {
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                if !assignment.isEmpty {
                    Button("Clear manual fallback") { save(unknown: true) }.disabled(saving)
                }
                Spacer()
                Button(saving ? "Saving…" : "Save fallback") { save() }
                    .buttonStyle(.borderedProminent).disabled(saving || !valid)
            }
        }.padding(26).frame(width: 620, height: 720)
            .onAppear {
                let assigned = assignment["ides"] as? [String] ?? []
                selected = Set(assigned.filter { knownIDEs.contains($0) })
                otherIDEs = assigned.filter { !knownIDEs.contains($0) }.joined(separator: "\n")
            }
    }
}

private extension Dictionary where Key == String, Value == Any {
    var profileKey: String { text("profile") }
}
