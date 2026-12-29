import Foundation

public enum AccountBrowserProvider: String, Codable, CaseIterable {
    case claude, openai
    public var title: String { self == .claude ? "Claude" : "OpenAI billing" }
    public var url: URL {
        URL(string: self == .claude ? "https://claude.ai/settings/usage" : "https://platform.openai.com/settings/organization/billing/overview")!
    }
    public func isReadingPage(_ url: URL?) -> Bool {
        guard let url, url.scheme == "https", url.user == nil, url.password == nil,
              url.port == nil || url.port == 443 else { return false }
        if self == .claude {
            return url.host == "claude.ai" && (url.path.trimmingCharacters(in: CharacterSet(charactersIn: "/")) == "settings/usage" || url.fragment == "settings/usage")
        }
        return url.host == "platform.openai.com" && url.path.trimmingCharacters(in: CharacterSet(charactersIn: "/")) == "settings/organization/billing/overview"
    }
}

public struct AccountBrowserJob: Decodable {
    public enum Action: String, Decodable { case read, open }
    public let id: String
    public let provider: AccountBrowserProvider
    public let action: Action
    public let createdAt: String
    public func isValid(filename: String, now: Date) -> Bool {
        guard id.count == 32, id.allSatisfy({ "0123456789abcdef".contains($0) }),
              filename == id + ".json", let created = CapacityBalance.date(createdAt) else { return false }
        return (-5...90).contains(now.timeIntervalSince(created))
    }
}

public struct AccountBrowserReply: Encodable {
    public let id: String
    public let provider: AccountBrowserProvider
    public let payload: String?
    public let error: String?
    public init(id: String, provider: AccountBrowserProvider, payload: String? = nil, error: String? = nil) {
        self.id = id; self.provider = provider; self.payload = payload; self.error = error
    }
}
