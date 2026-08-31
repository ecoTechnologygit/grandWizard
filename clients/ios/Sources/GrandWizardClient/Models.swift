import Foundation

public struct UploadSessionRequest: Codable, Equatable, Sendable {
    public var owner_id: String
    public var filename: String
    public var content_type: String
    public var byte_size: Int64
    public var duration_ms: Int
}

public struct UploadInstructions: Codable, Equatable, Sendable {
    public var mode: String?
    public var method: String
    public var url: String
    public var headers: [String: String]
    public var storage_path: String?
}

public struct UploadSessionResponse: Codable, Equatable, Sendable {
    public var upload_session_id: String?
    public var owner_id: String?
    public var filename: String?
    public var content_type: String?
    public var byte_size: Int64?
    public var duration_ms: Int?
    public var source_uri: String
    public var upload: UploadInstructions
}

public struct JobCreateRequest: Codable, Equatable, Sendable {
    public var owner_id: String
    public var source_uri: String
    public var filename: String
    public var duration_ms: Int
    public var content_type: String
    public var platform_ids: [String]
    public var upload_session_id: String?

    public init(owner_id: String, source_uri: String, filename: String, duration_ms: Int, content_type: String, platform_ids: [String] = [], upload_session_id: String? = nil) {
        self.owner_id = owner_id
        self.source_uri = source_uri
        self.filename = filename
        self.duration_ms = duration_ms
        self.content_type = content_type
        self.platform_ids = platform_ids
        self.upload_session_id = upload_session_id
    }
}

public struct AdvanceRequest: Codable, Equatable, Sendable {
    public var platform_ids: [String]
    public var platform_config_selection: String

    public init(platform_ids: [String] = [], platform_config_selection: String = "default") {
        self.platform_ids = platform_ids
        self.platform_config_selection = platform_config_selection
    }
}

public struct JobStateEvent: Codable, Equatable, Sendable {
    public var state: String
    public var step: Int?
}

public struct ClipJob: Codable, Equatable, Sendable {
    public var job_id: String
    public var owner_id: String?
    public var state: String
    public var state_history: [JobStateEvent]?
    public var failure_reason: String?
}

public struct TimestampRange: Codable, Equatable, Sendable {
    public var start_ms: Int?
    public var end_ms: Int?
}

public struct ClipAsset: Codable, Equatable, Sendable {
    public var asset_id: String?
    public var highlight_id: String?
    public var source_range: TimestampRange?
    public var uri: String?
    public var filename: String
    public var content_type: String?
    public var byte_size: Int64?
    public var download_url: String?
}

public struct FullTextOutput: Codable, Equatable, Sendable {
    public var asset_id: String?
    public var uri: String?
    public var transcript_text: String
    public var summary: String
    public var segment_count: Int?
    public var download_url: String?
}

public struct PlatformText: Codable, Equatable, Sendable {
    public var platform_id: String?
    public var headline: String?
    public var caption: String
    public var tags: [String]?
}

public struct HighlightTextOutput: Codable, Equatable, Sendable {
    public var highlight_id: String?
    public var by_platform: [String: PlatformText]
}

public struct DeliveryManifest: Codable, Equatable, Sendable {
    public var clip_assets: [ClipAsset]
    public var full_text_output: FullTextOutput
    public var highlight_text_outputs: [HighlightTextOutput]
}

public struct SourceVideoAccess: Codable, Equatable, Sendable {
    public var filename: String
    public var content_type: String
    public var download_url: String?
    public var unavailable_reason: String?
}

public struct DeliveryResult: Codable, Equatable, Sendable {
    public var job: ClipJob
    public var delivery: DeliveryManifest
    public var source_video: SourceVideoAccess?
}

public struct WorkflowResult: Equatable, Sendable {
    public var uploadSession: UploadSessionResponse
    public var job: ClipJob
    public var deliveryResult: DeliveryResult?
}
