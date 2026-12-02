import CryptoKit
import Foundation
import Photos

struct SelectedResource {
    let resource: PHAssetResource
    let kind: String
}

struct ExportFailure: LocalizedError {
    let underlying: Error

    var errorDescription: String? {
        "Could not read it from the photo library: \(underlying.localizedDescription)"
    }
}

enum PhotoLibrary {
    static var status: PHAuthorizationStatus {
        PHPhotoLibrary.authorizationStatus(for: .readWrite)
    }

    static func requestAccess() async -> PHAuthorizationStatus {
        await PHPhotoLibrary.requestAuthorization(for: .readWrite)
    }

    static func hasAccess(_ status: PHAuthorizationStatus) -> Bool {
        status == .authorized || status == .limited
    }

    static func allAssets() -> PHFetchResult<PHAsset> {
        let options = PHFetchOptions()
        options.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: false)]
        options.predicate = NSPredicate(
            format: "mediaType == %d || mediaType == %d",
            PHAssetMediaType.image.rawValue,
            PHAssetMediaType.video.rawValue
        )
        options.includeAssetSourceTypes = [.typeUserLibrary, .typeiTunesSynced]
        return PHAsset.fetchAssets(with: options)
    }

    static func resourcesToUpload(for asset: PHAsset) -> [SelectedResource] {
        let resources = PHAssetResource.assetResources(for: asset)
        func first(_ types: [PHAssetResourceType]) -> PHAssetResource? {
            for type in types {
                if let match = resources.first(where: { $0.type == type }) {
                    return match
                }
            }
            return nil
        }

        var selected: [SelectedResource] = []
        switch asset.mediaType {
        case .image:
            if let photo = first([.photo, .fullSizePhoto]) {
                selected.append(SelectedResource(resource: photo, kind: "photo"))
            }
            if let motion = first([.pairedVideo, .fullSizePairedVideo]) {
                selected.append(SelectedResource(resource: motion, kind: "live"))
            }
        case .video:
            if let video = first([.video, .fullSizeVideo]) {
                selected.append(SelectedResource(resource: video, kind: "video"))
            }
        default:
            break
        }
        return selected
    }

    static func export(_ resource: PHAssetResource, to destination: URL) async throws {
        let options = PHAssetResourceRequestOptions()
        options.isNetworkAccessAllowed = true
        do {
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
                PHAssetResourceManager.default().writeData(for: resource, toFile: destination, options: options) { error in
                    if let error {
                        continuation.resume(throwing: error)
                    } else {
                        continuation.resume()
                    }
                }
            }
        } catch {
            throw ExportFailure(underlying: error)
        }
    }

    static func sha1Base64(of file: URL) throws -> String {
        let input = try FileHandle(forReadingFrom: file)
        defer { try? input.close() }
        var hasher = Insecure.SHA1()
        while let chunk = try input.read(upToCount: 1 << 20), !chunk.isEmpty {
            hasher.update(data: chunk)
        }
        return Data(hasher.finalize()).base64EncodedString()
    }
}
