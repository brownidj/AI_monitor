import XCTest
@testable import MonitorSupport

final class CapacityAlertsTests: XCTestCase {
    let now = CapacityBalance.date("2026-11-26T08:00:00Z")!

    func balance(_ id: String = "jetbrains:A", used: Double = 95,
                 status: String = "current", updated: String = "2026-11-26T08:00:00Z",
                 reset: String? = "2026-12-01T00:00:00Z", source: String = "live") -> CapacityBalance {
        CapacityBalance(id: id, title: id, source: source, remaining: "5%", dataStatus: status,
                        usedPercent: used, lastUpdated: updated, resetAt: reset)
    }

    func testThresholdsAndSeparateOptions() {
        for (used, expected) in [(74.9, nil), (75.0, 25), (90.0, 10), (95.0, 5), (100.0, 0)] as [(Double, Int?)] {
            XCTAssertEqual(balance(used: used).warningLevel(now: now), expected)
        }
        let cards = [balance(), balance("codex", used: 93), balance("free_small", used: 99),
                     balance("jetbrains:B", used: 0), balance("api_spending", used: 100)]
        XCTAssertEqual(CapacityAlertReceipts().pending(in: cards, now: now).map(\.id), ["jetbrains:A", "codex", "free_small"])
    }

    func testOnlyReliableUnexpiredBalancesTrigger() {
        for status in ["stale", "unavailable", "not_configured", "reset_due", "future_observation"] {
            XCTAssertNil(balance(status: status).warningLevel(now: now))
        }
        XCTAssertNil(balance(updated: "2026-11-26T07:49:59Z").warningLevel(now: now))
        XCTAssertNil(balance(updated: "2026-11-26T08:06:00Z").warningLevel(now: now))
        XCTAssertNil(balance(reset: "2026-11-26T08:00:00Z").warningLevel(now: now))
        XCTAssertNil(balance(used: .nan).warningLevel(now: now))
        XCTAssertNil(balance(used: 101).warningLevel(now: now))
        XCTAssertEqual(balance(status: "waiting_for_reset").warningLevel(now: now), 5)
        XCTAssertEqual(balance(updated: "2026-11-25T08:00:00Z", source: "manual").warningLevel(now: now), 5)
    }

    func testOKReceiptsSurviveRestartButAllowEscalationAndNewCycles() throws {
        let first = balance(used: 75)
        var receipts = CapacityAlertReceipts()
        XCTAssertEqual(receipts.pending(in: [first], now: now).count, 1)
        // No acknowledgement until OK: polling alone never consumes a warning.
        XCTAssertEqual(receipts.pending(in: [first], now: now).count, 1)
        receipts.acknowledge([first], now: now)
        receipts = try JSONDecoder().decode(CapacityAlertReceipts.self, from: JSONEncoder().encode(receipts))
        XCTAssertTrue(receipts.pending(in: [first], now: now).isEmpty)
        for used in [90.0, 95.0, 100.0] {
            let next = balance(used: used)
            XCTAssertEqual(receipts.pending(in: [next], now: now).count, 1)
            receipts.acknowledge([next], now: now)
            XCTAssertTrue(receipts.pending(in: [next], now: now).isEmpty)
        }
        XCTAssertTrue(receipts.pending(in: [balance(used: 80)], now: now).isEmpty)
        XCTAssertEqual(receipts.pending(in: [balance(reset: "2027-01-01T00:00:00Z")], now: now).count, 1)
        XCTAssertEqual(receipts.pending(in: [balance("jetbrains:B")], now: now).count, 1)
    }

    func testOverviewDecodingAndEveryOptionInDialog() throws {
        let json = """
        {"cards":[{"id":"api_spending","title":"API spending","source":"live","remaining":"USD 42.00",
        "data_status":"current","used_percent":65,"last_updated":"2026-11-26T08:00:00Z","reset_at":null},
        {"id":"codex","title":"Codex","source":"live","remaining":"7%","data_status":"current",
        "used_percent":93,"last_updated":"2026-11-26T08:00:00Z","reset_at":"2026-11-28T00:00:00Z"}]}
        """
        let overview = try CapacityOverview.decode(Data(json.utf8))
        XCTAssertEqual(overview.cards.count, 2)
        XCTAssertTrue(overview.cards[0].balanceDescription.contains("budget remaining, not prepaid credits"))
        XCTAssertTrue(overview.cards[1].balanceDescription.contains("7%"))
        XCTAssertEqual(overview.cards[1].warningLevel(now: now), 10)
    }
}
