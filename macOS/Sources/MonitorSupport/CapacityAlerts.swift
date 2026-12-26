import Foundation

public struct CapacityBalance: Decodable {
    public let id: String
    public let title: String
    public let source: String
    public let remaining: String
    public let dataStatus: String
    public let usedPercent: Double?
    public let lastUpdated: String?
    public let resetAt: String?

    public var cycleKey: String { id + "|" + (resetAt ?? "unknown") }

    public func warningLevel(now: Date) -> Int? {
        // API spending is a monitoring budget, not spendable prepaid credit.
        guard id != "api_spending", ["current", "waiting_for_reset"].contains(dataStatus),
              let usedPercent, usedPercent.isFinite, (0...100).contains(usedPercent),
              let observed = lastUpdated.flatMap(Self.date),
              now.timeIntervalSince(observed) >= -300,
              now.timeIntervalSince(observed) <= (source == "manual" ? 172800 : 600)
        else { return nil }
        if let resetAt, let reset = Self.date(resetAt), reset <= now { return nil }
        let remaining = 100 - usedPercent
        return [0, 5, 10, 25].first { remaining <= Double($0) }
    }

    public static func date(_ string: String) -> Date? {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.date(from: string) ?? ISO8601DateFormatter().date(from: string)
    }

    public var balanceDescription: String {
        let status = dataStatus == "current" ? "Up to date" : dataStatus.replacingOccurrences(of: "_", with: " ")
        let label = id == "api_spending" ? title + " (budget remaining, not prepaid credits)" : title
        let reset = resetAt.flatMap(Self.date).map { $0.formatted(date: .abbreviated, time: .shortened) } ?? "Unknown"
        let updated = lastUpdated.flatMap(Self.date).map { $0.formatted(date: .abbreviated, time: .shortened) } ?? "Never"
        return "\(label)\n\(remaining) · \(source.capitalized) · \(status)\nReset: \(reset) · Updated: \(updated)"
    }
}

public struct CapacityOverview: Decodable {
    public let cards: [CapacityBalance]
    public static func decode(_ data: Data) throws -> CapacityOverview {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(Self.self, from: data)
    }
}

public struct CapacityAlertReceipts: Codable {
    public private(set) var levels: [String: Int] = [:]
    public init() {}

    public func pending(in cards: [CapacityBalance], now: Date) -> [CapacityBalance] {
        cards.filter { card in
            guard let level = card.warningLevel(now: now) else { return false }
            return levels[card.cycleKey].map { level < $0 } ?? true
        }
    }

    public mutating func acknowledge(_ cards: [CapacityBalance], now: Date) {
        for card in cards {
            if let level = card.warningLevel(now: now) { levels[card.cycleKey] = level }
        }
    }
}
