import Foundation
import Photos
import UIKit

enum BackupTrigger {
    case manual
    case appOpened
    case background
}

@MainActor
final class BackupEngine: ObservableObject {
    enum Phase: Equatable {
        case idle
        case running
        case finished
        case cancelled
        case failed(String)
    }

    @Published private(set) var phase: Phase = .idle
    @Published private(set) var isRunning = false
    @Published private(set) var progress: BackupProgress?
    @Published private(set) var lastSummary: BackupSummary?
    @Published private(set) var lastRunAt: Date?
    @Published private(set) var libraryCount = 0
    @Published private(set) var backedUpCount = 0
    @Published private(set) var accessStatus: PHAuthorizationStatus = PhotoLibrary.status

    private static let lastRunKey = "lastRunAt"
    private let settings: SettingsStore
    private let ledger = UploadLedger()
    private var current: Task<Bool, Never>?
    private var backgroundTime: UIBackgroundTaskIdentifier = .invalid

    init(settings: SettingsStore) {
        self.settings = settings
        lastRunAt = UserDefaults.standard.object(forKey: Self.lastRunKey) as? Date
    }

    @discardableResult
    func start(_ trigger: BackupTrigger) -> Task<Bool, Never> {
        if let current {
            return current
        }
        isRunning = true
        let task = Task { [weak self] () -> Bool in
            guard let self else { return false }
            return await self.perform(trigger)
        }
        current = task
        return task
    }

    func cancel() {
        current?.cancel()
    }

    func serverChanged() {
        cancel()
        ledger.reset()
        lastSummary = nil
        phase = .idle
        refreshCounts()
    }

    func refreshCounts() {
        accessStatus = PhotoLibrary.status
        guard PhotoLibrary.hasAccess(accessStatus) else {
            libraryCount = 0
            backedUpCount = 0
            return
        }
        let ledger = self.ledger
        Task.detached(priority: .utility) {
            let fetch = PhotoLibrary.allAssets()
            var identifiers: [String] = []
            identifiers.reserveCapacity(fetch.count)
            for index in 0..<fetch.count {
                identifiers.append(fetch.object(at: index).localIdentifier)
            }
            let total = identifiers.count
            let backedUp = ledger.countBackedUp(among: identifiers)
            await MainActor.run { [weak self] in
                self?.libraryCount = total
                self?.backedUpCount = backedUp
            }
        }
    }

    private func perform(_ trigger: BackupTrigger) async -> Bool {
        defer {
            current = nil
            isRunning = false
            endBackgroundTime()
            refreshCounts()
        }

        guard let connection = settings.connection else {
            phase = .failed("Set the server address and API key in Settings.")
            return false
        }

        if trigger == .background {
            accessStatus = PhotoLibrary.status
        } else {
            accessStatus = await PhotoLibrary.requestAccess()
        }
        guard PhotoLibrary.hasAccess(accessStatus) else {
            phase = .failed("Pix Backup needs access to your photos. Allow it in the iPhone's Settings app under Privacy & Security › Photos.")
            return false
        }

        if trigger != .background {
            backgroundTime = UIApplication.shared.beginBackgroundTask(withName: "pix-backup") { [weak self] in
                Task { @MainActor in
                    self?.cancel()
                    self?.endBackgroundTime()
                }
            }
        }

        phase = .running
        progress = nil
        let runner = BackupRunner(connection: connection, ledger: ledger)
        do {
            let summary = try await runner.run { [weak self] update in
                Task { @MainActor in
                    self?.progress = update
                }
            }
            lastSummary = summary
            let finishedAt = Date()
            lastRunAt = finishedAt
            UserDefaults.standard.set(finishedAt, forKey: Self.lastRunKey)
            phase = .finished
            return true
        } catch is CancellationError {
            phase = .cancelled
            return false
        } catch let error as URLError where error.code == .cancelled {
            phase = .cancelled
            return false
        } catch {
            phase = .failed(error.localizedDescription)
            return false
        }
    }

    private func endBackgroundTime() {
        guard backgroundTime != .invalid else { return }
        UIApplication.shared.endBackgroundTask(backgroundTime)
        backgroundTime = .invalid
    }
}
