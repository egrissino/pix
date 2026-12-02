import Foundation
import UniformTypeIdentifiers

struct PixUser: Decodable {
    let id: String
    let name: String?
    let email: String

    var displayName: String {
        if let name, !name.isEmpty { return name }
        return email
    }
}

struct ChecksumResult: Decodable {
    let id: String
    let action: String
    let reason: String?
    let assetId: String?
}

struct UploadResult: Decodable {
    let id: String
    let status: String
}

struct UploadRequest {
    let file: URL
    let fileName: String
    let createdAt: Date
    let modifiedAt: Date
    let deviceAssetId: String
    let deviceId: String
}

enum PixError: LocalizedError {
    case server(status: Int, message: String)
    case invalidResponse

    var errorDescription: String? {
        switch self {
        case let .server(status, message):
            return message.isEmpty ? "The server answered with status \(status)" : "\(message) (status \(status))"
        case .invalidResponse:
            return "The server's answer could not be read"
        }
    }

    var isAboutThisFile: Bool {
        if case let .server(status, _) = self {
            return status == 400 || status == 413 || status == 415
        }
        return false
    }
}

final class PixClient {
    private let connection: Connection
    private let session: URLSession
    private static let dateFormatter: ISO8601DateFormatter = {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter
    }()

    init(connection: Connection) {
        self.connection = connection
        let configuration = URLSessionConfiguration.default
        configuration.allowsCellularAccess = !connection.wifiOnly
        configuration.allowsExpensiveNetworkAccess = !connection.wifiOnly
        configuration.timeoutIntervalForRequest = 120
        configuration.timeoutIntervalForResource = 6 * 60 * 60
        configuration.waitsForConnectivity = false
        session = URLSession(configuration: configuration)
    }

    deinit {
        session.finishTasksAndInvalidate()
    }

    func currentUser() async throws -> PixUser {
        let request = makeRequest(path: "users/me", method: "GET")
        let (data, response) = try await session.data(for: request)
        try Self.check(response, data: data)
        return try JSONDecoder().decode(PixUser.self, from: data)
    }

    func checkDuplicates(_ checksums: [(id: String, checksum: String)]) async throws -> [ChecksumResult] {
        struct Item: Encodable { let id: String; let checksum: String }
        struct Body: Encodable { let assets: [Item] }
        struct Response: Decodable { let results: [ChecksumResult] }
        var request = makeRequest(path: "assets/bulk-upload-check", method: "POST")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(Body(assets: checksums.map { Item(id: $0.id, checksum: $0.checksum) }))
        let (data, response) = try await session.data(for: request)
        try Self.check(response, data: data)
        return try JSONDecoder().decode(Response.self, from: data).results
    }

    func upload(_ upload: UploadRequest, scratchDirectory: URL) async throws -> UploadResult {
        let boundary = "pix-\(UUID().uuidString)"
        let body = scratchDirectory.appendingPathComponent("\(UUID().uuidString).multipart")
        defer { try? FileManager.default.removeItem(at: body) }
        try Self.writeMultipartBody(for: upload, boundary: boundary, to: body)

        var request = makeRequest(path: "assets", method: "POST")
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        let (data, response) = try await session.upload(for: request, fromFile: body)
        try Self.check(response, data: data)
        return try JSONDecoder().decode(UploadResult.self, from: data)
    }

    private func makeRequest(path: String, method: String) -> URLRequest {
        var request = URLRequest(url: connection.baseURL.appendingPathComponent("api/" + path))
        request.httpMethod = method
        request.setValue(connection.apiKey, forHTTPHeaderField: "x-api-key")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        return request
    }

    private static func check(_ response: URLResponse, data: Data) throws {
        guard let http = response as? HTTPURLResponse else { throw PixError.invalidResponse }
        guard (200..<300).contains(http.statusCode) else {
            struct Detail: Decodable { let detail: String? }
            let message = (try? JSONDecoder().decode(Detail.self, from: data))?.detail ?? ""
            throw PixError.server(status: http.statusCode, message: message)
        }
    }

    private static func writeMultipartBody(for upload: UploadRequest, boundary: String, to destination: URL) throws {
        FileManager.default.createFile(atPath: destination.path, contents: nil)
        let output = try FileHandle(forWritingTo: destination)
        defer { try? output.close() }

        func field(_ name: String, _ value: String) -> Data {
            Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(name)\"\r\n\r\n\(value)\r\n".utf8)
        }

        try output.write(contentsOf: field("deviceAssetId", upload.deviceAssetId))
        try output.write(contentsOf: field("deviceId", upload.deviceId))
        try output.write(contentsOf: field("fileCreatedAt", dateFormatter.string(from: upload.createdAt)))
        try output.write(contentsOf: field("fileModifiedAt", dateFormatter.string(from: upload.modifiedAt)))

        let safeName = upload.fileName.replacingOccurrences(of: "\"", with: "_")
        let mimeType = UTType(filenameExtension: (upload.fileName as NSString).pathExtension)?.preferredMIMEType
            ?? "application/octet-stream"
        try output.write(contentsOf: Data(
            "--\(boundary)\r\nContent-Disposition: form-data; name=\"assetData\"; filename=\"\(safeName)\"\r\nContent-Type: \(mimeType)\r\n\r\n".utf8
        ))

        let input = try FileHandle(forReadingFrom: upload.file)
        defer { try? input.close() }
        while let chunk = try input.read(upToCount: 1 << 20), !chunk.isEmpty {
            try output.write(contentsOf: chunk)
        }
        try output.write(contentsOf: Data("\r\n--\(boundary)--\r\n".utf8))
    }
}
