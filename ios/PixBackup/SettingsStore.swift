import Foundation

struct Connection: Equatable {
    let baseURL: URL
    let apiKey: String
    let wifiOnly: Bool
}

@MainActor
final class SettingsStore: ObservableObject {
    private enum Key {
        static let serverURL = "serverURL"
        static let wifiOnly = "wifiOnly"
        static let deviceId = "deviceId"
        static let apiKey = "apiKey"
    }

    @Published private(set) var serverURL: String
    @Published private(set) var apiKey: String
    @Published private(set) var wifiOnly: Bool

    nonisolated static var deviceId: String {
        if let existing = UserDefaults.standard.string(forKey: Key.deviceId) {
            return existing
        }
        let created = UUID().uuidString
        UserDefaults.standard.set(created, forKey: Key.deviceId)
        return created
    }

    init() {
        let defaults = UserDefaults.standard
        serverURL = defaults.string(forKey: Key.serverURL) ?? ""
        apiKey = Keychain.read(Key.apiKey) ?? ""
        wifiOnly = defaults.object(forKey: Key.wifiOnly) as? Bool ?? true
    }

    var connection: Connection? {
        guard let url = Self.normalizedURL(serverURL), !apiKey.isEmpty else { return nil }
        return Connection(baseURL: url, apiKey: apiKey, wifiOnly: wifiOnly)
    }

    func save(serverURL newURL: String, apiKey newKey: String, wifiOnly newWifiOnly: Bool) -> Bool {
        let trimmedURL = newURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedKey = newKey.trimmingCharacters(in: .whitespacesAndNewlines)
        let serverChanged = Self.normalizedURL(trimmedURL) != Self.normalizedURL(serverURL) || trimmedKey != apiKey
        serverURL = trimmedURL
        apiKey = trimmedKey
        wifiOnly = newWifiOnly
        UserDefaults.standard.set(trimmedURL, forKey: Key.serverURL)
        UserDefaults.standard.set(newWifiOnly, forKey: Key.wifiOnly)
        Keychain.write(trimmedKey, for: Key.apiKey)
        return serverChanged
    }

    nonisolated static func normalizedURL(_ text: String) -> URL? {
        var candidate = text.trimmingCharacters(in: .whitespacesAndNewlines)
        while candidate.hasSuffix("/") {
            candidate.removeLast()
        }
        guard !candidate.isEmpty else { return nil }
        if !candidate.contains("://") {
            candidate = "https://" + candidate
        }
        guard let url = URL(string: candidate), let scheme = url.scheme?.lowercased(),
              scheme == "https" || scheme == "http", url.host != nil else {
            return nil
        }
        return url
    }
}
