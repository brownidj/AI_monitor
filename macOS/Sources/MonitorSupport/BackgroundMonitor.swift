import Foundation

public enum BackgroundMonitor {
    public static let label = "au.david.aibillingmonitor.agent"
    public static var service: String { "gui/\(getuid())/\(label)" }
    public static var support: URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/AI Billing Monitor")
    }
    public static var readyFile: URL { support.appendingPathComponent("service-ready.json") }

    @discardableResult private static func launchctl(_ arguments: [String]) throws -> Int32 {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        process.arguments = arguments
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        process.waitUntilExit()
        return process.terminationStatus
    }

    public static func ensureRunning(bundle: Bundle = .main) throws {
        let files = FileManager.default
        let helper = bundle.bundleURL.appendingPathComponent("Contents/Library/LoginItems/AI Billing Monitor Agent.app/Contents/MacOS/MonitorAgent")
        guard files.isExecutableFile(atPath: helper.path) else {
            throw NSError(domain: label, code: 1, userInfo: [NSLocalizedDescriptionKey: "The background monitor is missing. Rebuild the Mac app."])
        }
        try files.createDirectory(at: support, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let folder = files.homeDirectoryForCurrentUser.appendingPathComponent("Library/LaunchAgents")
        try files.createDirectory(at: folder, withIntermediateDirectories: true)
        let destination = folder.appendingPathComponent(label + ".plist")
        let propertyList: [String: Any] = [
            "Label": label, "ProgramArguments": [helper.path],
            "RunAtLoad": true, "KeepAlive": true, "ThrottleInterval": 10,
            "ProcessType": "Interactive", "LimitLoadToSessionType": "Aqua",
            "StandardOutPath": support.appendingPathComponent("agent.log").path,
            "StandardErrorPath": support.appendingPathComponent("agent.log").path
        ]
        let data = try PropertyListSerialization.data(fromPropertyList: propertyList, format: .xml, options: 0)
        let changed = (try? Data(contentsOf: destination)) != data
        if changed {
            try data.write(to: destination, options: .atomic)
            try files.setAttributes([.posixPermissions: 0o600], ofItemAtPath: destination.path)
            _ = try launchctl(["bootout", service])
        }
        if try launchctl(["print", service]) != 0 {
            guard try launchctl(["bootstrap", "gui/\(getuid())", destination.path]) == 0 else {
                throw NSError(domain: label, code: 2, userInfo: [NSLocalizedDescriptionKey: "The background monitor could not start. Check background items in System Settings and the service log."])
            }
        }
    }

    public static func restart() throws {
        try? FileManager.default.removeItem(at: readyFile)
        guard try launchctl(["kickstart", "-k", service]) == 0 else {
            throw NSError(domain: label, code: 3, userInfo: [NSLocalizedDescriptionKey: "The background monitor could not restart."])
        }
    }

    public static func environment(at support: URL) throws -> [String: String] {
        let content = try String(contentsOf: support.appendingPathComponent("config.env"), encoding: .utf8)
        return content.components(separatedBy: .newlines).reduce(into: [:]) { fields, line in
            guard !line.hasPrefix("#") else { return }
            let parts = line.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
            if parts.count == 2 {
                fields[String(parts[0]).trimmingCharacters(in: .whitespaces)] = String(parts[1]).trimmingCharacters(in: .whitespaces).trimmingCharacters(in: CharacterSet(charactersIn: "\"'"))
            }
        }
    }
}
