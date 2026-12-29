import Foundation
import XCTest
@testable import MonitorSupport

final class AccountBrowserTests: XCTestCase {
    func testReadingPagesAreStrictlyProviderScoped() {
        XCTAssertTrue(AccountBrowserProvider.claude.isReadingPage(URL(string: "https://claude.ai/new#settings/usage")))
        XCTAssertTrue(AccountBrowserProvider.claude.isReadingPage(URL(string: "https://claude.ai/settings/usage")))
        XCTAssertFalse(AccountBrowserProvider.claude.isReadingPage(URL(string: "https://claude.ai/new#settings/billing")))
        XCTAssertFalse(AccountBrowserProvider.claude.isReadingPage(URL(string: "https://example.com/new#settings/usage")))
        XCTAssertFalse(AccountBrowserProvider.claude.isReadingPage(URL(string: "http://claude.ai/settings/usage")))
        XCTAssertFalse(AccountBrowserProvider.claude.isReadingPage(URL(string: "https://someone@claude.ai/settings/usage")))
        XCTAssertTrue(AccountBrowserProvider.openai.isReadingPage(AccountBrowserProvider.openai.url))
        XCTAssertFalse(AccountBrowserProvider.openai.isReadingPage(URL(string: "https://platform.openai.com/settings/organization/billing/history")))
    }

    func testBrowserJobsRejectUnknownActionsStaleRequestsAndMismatchedFilenames() throws {
        let id = String(repeating: "a", count: 32)
        let now = Date()
        let formatter = ISO8601DateFormatter()
        let raw: [String: String] = ["id": id, "provider": "claude", "action": "read", "created_at": formatter.string(from: now)]
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let job = try decoder.decode(AccountBrowserJob.self, from: JSONSerialization.data(withJSONObject: raw))
        XCTAssertTrue(job.isValid(filename: id + ".json", now: now))
        XCTAssertFalse(job.isValid(filename: "other.json", now: now))
        XCTAssertFalse(job.isValid(filename: id + ".json", now: now.addingTimeInterval(120)))
        var invalid = raw
        invalid["action"] = "execute-arbitrary-script"
        XCTAssertThrowsError(try decoder.decode(AccountBrowserJob.self, from: JSONSerialization.data(withJSONObject: invalid)))
    }
}
