import Foundation

final class UploadLedger {
    private struct Contents: Codable {
        var assets: Set<String> = []
        var resources: Set<String> = []
    }

    private let file: URL
    private let lock = NSLock()
    private var contents: Contents
    private var unsavedChanges = 0

    init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
        file = support.appendingPathComponent("uploaded.json")
        if let data = try? Data(contentsOf: file), let decoded = try? JSONDecoder().decode(Contents.self, from: data) {
            contents = decoded
        } else {
            contents = Contents()
        }
    }

    func hasAsset(_ assetId: String) -> Bool {
        lock.lock(); defer { lock.unlock() }
        return contents.assets.contains(assetId)
    }

    func hasResource(_ key: String) -> Bool {
        lock.lock(); defer { lock.unlock() }
        return contents.resources.contains(key)
    }

    func recordResource(_ key: String) {
        lock.lock()
        contents.resources.insert(key)
        unsavedChanges += 1
        lock.unlock()
    }

    func recordAsset(_ assetId: String, resourceKeys: [String]) {
        lock.lock()
        contents.assets.insert(assetId)
        contents.resources.subtract(resourceKeys)
        unsavedChanges += 1
        let shouldSave = unsavedChanges >= 25
        lock.unlock()
        if shouldSave { save() }
    }

    func countBackedUp(among assetIds: [String]) -> Int {
        lock.lock(); defer { lock.unlock() }
        return assetIds.reduce(0) { $0 + (contents.assets.contains($1) ? 1 : 0) }
    }

    func reset() {
        lock.lock()
        contents = Contents()
        unsavedChanges = 1
        lock.unlock()
        save()
    }

    func save() {
        lock.lock()
        guard unsavedChanges > 0, let data = try? JSONEncoder().encode(contents) else {
            lock.unlock()
            return
        }
        unsavedChanges = 0
        lock.unlock()
        try? data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
}
