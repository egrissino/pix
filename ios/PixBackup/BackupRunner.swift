import Foundation
import Photos

struct BackupProgress {
    var processedAssets = 0
    var totalAssets = 0
    var currentFile: String?
}

struct BackupSummary {
    var uploaded = 0
    var alreadyOnServer = 0
    var failures: [String] = []
}

final class BackupRunner {
    private enum Outcome {
        case uploaded
        case alreadyOnServer
    }

    private let client: PixClient
    private let ledger: UploadLedger
    private let deviceId: String
    private let scratch: URL

    init(connection: Connection, ledger: UploadLedger) {
        client = PixClient(connection: connection)
        self.ledger = ledger
        deviceId = SettingsStore.deviceId
        scratch = FileManager.default.temporaryDirectory.appendingPathComponent("pix-backup", isDirectory: true)
    }

    func run(onProgress: @escaping (BackupProgress) -> Void) async throws -> BackupSummary {
        try? FileManager.default.removeItem(at: scratch)
        try FileManager.default.createDirectory(at: scratch, withIntermediateDirectories: true)
        defer {
            try? FileManager.default.removeItem(at: scratch)
            ledger.save()
        }

        _ = try await client.currentUser()

        let fetch = PhotoLibrary.allAssets()
        var pending: [PHAsset] = []
        for index in 0..<fetch.count {
            let asset = fetch.object(at: index)
            if !ledger.hasAsset(asset.localIdentifier) {
                pending.append(asset)
            }
        }

        var summary = BackupSummary()
        var progress = BackupProgress(processedAssets: 0, totalAssets: pending.count, currentFile: nil)
        onProgress(progress)

        for asset in pending {
            try Task.checkCancellation()
            let selected = PhotoLibrary.resourcesToUpload(for: asset)
            var resourceKeys: [String] = []
            var assetComplete = true

            for item in selected {
                let key = asset.localIdentifier + "#" + item.kind
                resourceKeys.append(key)
                if ledger.hasResource(key) { continue }
                try Task.checkCancellation()

                progress.currentFile = item.resource.originalFilename
                onProgress(progress)
                do {
                    switch try await backUp(item, of: asset) {
                    case .uploaded: summary.uploaded += 1
                    case .alreadyOnServer: summary.alreadyOnServer += 1
                    }
                    ledger.recordResource(key)
                } catch let error as ExportFailure {
                    summary.failures.append("\(item.resource.originalFilename): \(error.localizedDescription)")
                    assetComplete = false
                } catch let error as PixError where error.isAboutThisFile {
                    summary.failures.append("\(item.resource.originalFilename): \(error.localizedDescription)")
                    assetComplete = false
                }
            }

            if assetComplete {
                ledger.recordAsset(asset.localIdentifier, resourceKeys: resourceKeys)
            }
            progress.processedAssets += 1
            onProgress(progress)
        }

        progress.currentFile = nil
        onProgress(progress)
        return summary
    }

    private func backUp(_ item: SelectedResource, of asset: PHAsset) async throws -> Outcome {
        let fileName = item.resource.originalFilename
        let safeName = fileName.replacingOccurrences(of: "/", with: "_")
        let local = scratch.appendingPathComponent("\(UUID().uuidString)-\(safeName)")
        defer { try? FileManager.default.removeItem(at: local) }

        try await PhotoLibrary.export(item.resource, to: local)
        let checksum = try PhotoLibrary.sha1Base64(of: local)
        let check = try await client.checkDuplicates([(id: "file", checksum: checksum)])
        if let result = check.first, result.action == "reject", result.reason == "duplicate" {
            return .alreadyOnServer
        }

        let deviceAssetId = item.kind == "live" ? asset.localIdentifier + "/live" : asset.localIdentifier
        let createdAt = asset.creationDate ?? Date()
        let result = try await client.upload(
            UploadRequest(
                file: local,
                fileName: fileName,
                createdAt: createdAt,
                modifiedAt: asset.modificationDate ?? createdAt,
                deviceAssetId: deviceAssetId,
                deviceId: deviceId
            ),
            scratchDirectory: scratch
        )
        return result.status == "duplicate" ? .alreadyOnServer : .uploaded
    }
}
