import AVFoundation
import Foundation
import UniformTypeIdentifiers

public struct LocalVideo: Equatable, Sendable {
    public var fileURL: URL
    public var filename: String
    public var contentType: String
    public var byteSize: Int64
    public var durationMilliseconds: Int

    public init(fileURL: URL, filename: String, contentType: String, byteSize: Int64, durationMilliseconds: Int) {
        self.fileURL = fileURL
        self.filename = filename
        self.contentType = contentType
        self.byteSize = byteSize
        self.durationMilliseconds = durationMilliseconds
    }
}

public protocol VideoDurationLoading: Sendable {
    func durationMilliseconds(for fileURL: URL) async throws -> Int
}

public struct AVAssetDurationLoader: VideoDurationLoading {
    public init() {}

    public func durationMilliseconds(for fileURL: URL) async throws -> Int {
        let asset = AVURLAsset(url: fileURL)
        let duration = try await asset.load(.duration)
        let seconds = CMTimeGetSeconds(duration)
        guard seconds.isFinite, seconds > 0 else {
            throw ClientError(stage: .metadata, message: "Selected video must have a positive duration.")
        }
        return max(1, Int((seconds * 1000).rounded()))
    }
}

public struct LocalVideoMetadataLoader: @unchecked Sendable {
    private let durationLoader: any VideoDurationLoading
    private let fileManager: FileManager

    public init(durationLoader: any VideoDurationLoading = AVAssetDurationLoader(), fileManager: FileManager = .default) {
        self.durationLoader = durationLoader
        self.fileManager = fileManager
    }

    public func load(url: URL?) async throws -> LocalVideo {
        guard let url else {
            throw ClientError(stage: .metadata, message: "Select a local video before submitting.")
        }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }

        guard url.isFileURL else {
            throw ClientError(stage: .metadata, message: "Selected item must be a local video file.")
        }
        guard fileManager.isReadableFile(atPath: url.path) else {
            throw ClientError(stage: .metadata, message: "Selected video is not readable.")
        }
        let attributes = try fileManager.attributesOfItem(atPath: url.path)
        guard let byteSize = attributes[.size] as? NSNumber, byteSize.int64Value > 0 else {
            throw ClientError(stage: .metadata, message: "Selected video file is empty.")
        }
        let contentType = try Self.contentType(for: url)
        let duration = try await durationLoader.durationMilliseconds(for: url)
        guard duration > 0 else {
            throw ClientError(stage: .metadata, message: "Selected video must have a positive duration.")
        }
        return LocalVideo(
            fileURL: url,
            filename: url.lastPathComponent.isEmpty ? "video.mp4" : url.lastPathComponent,
            contentType: contentType,
            byteSize: byteSize.int64Value,
            durationMilliseconds: duration
        )
    }

    public static func contentType(for url: URL) throws -> String {
        let type = UTType(filenameExtension: url.pathExtension)
        guard let type, type.conforms(to: .movie) || type.conforms(to: .video) || type.conforms(to: .audiovisualContent) else {
            throw ClientError(stage: .metadata, message: "Selected file must be a video media type.")
        }
        guard let mime = type.preferredMIMEType, mime.lowercased().hasPrefix("video/") else {
            throw ClientError(stage: .metadata, message: "Selected file must provide a video content type.")
        }
        return mime
    }
}
