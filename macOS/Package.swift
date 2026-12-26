// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "AIBillingMonitor",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "AIBillingMonitor", targets: ["AIBillingMonitor"]),
        .executable(name: "MonitorAgent", targets: ["MonitorAgent"])
    ],
    targets: [
        .target(name: "MonitorSupport"),
        .executableTarget(name: "AIBillingMonitor", dependencies: ["MonitorSupport"]),
        .executableTarget(name: "MonitorAgent", dependencies: ["MonitorSupport"]),
        .testTarget(name: "MonitorSupportTests", dependencies: ["MonitorSupport"])
    ]
)
