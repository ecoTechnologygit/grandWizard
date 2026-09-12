import Foundation

public struct UploadSessionRequest: Codable, Equatable, Sendable {
    public var owner_id: String
    public var filename: String
    public var content_type: String
    public var byte_size: Int64
    public var duration_ms: Int
    public var account_id: String = "default"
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
    public var publishing_preset_ids: [String]
    public var upload_session_id: String?
    public var account_id: String

    public init(owner_id: String, source_uri: String, filename: String, duration_ms: Int, content_type: String, publishing_preset_ids: [String] = ["instagram-clean-insight", "tiktok-fast-insight"], upload_session_id: String? = nil, account_id: String = "default") {
        self.owner_id = owner_id
        self.source_uri = source_uri
        self.filename = filename
        self.duration_ms = duration_ms
        self.content_type = content_type
        self.publishing_preset_ids = publishing_preset_ids
        self.upload_session_id = upload_session_id
        self.account_id = account_id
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
    public var selected_publishing_presets: [PublishingPreset]?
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
    public var publishing_preset_id: String?
    public var edit_ranges: [TimestampRange]?
    public var subtitle_uri: String?
    public var subtitle_download_url: String?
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
    public var publishing_presets: [PublishingPreset]?
}

public struct PublishingPreset: Codable, Equatable, Sendable, Identifiable {
    public var id: String { preset_id }
    public var preset_id: String
    public var display_name: String
    public var platform_id: String
    public var video_style: VideoStyle
    public var subtitle_style: String
    public var caption_style_prompt: String
    public var max_caption_chars: Int
    public var caption_template_id: String?
    public var is_builtin: Bool
}

public struct VideoStyle: Codable, Equatable, Sendable, Identifiable {
    public var id: String { style_id }
    public var style_id: String
    public var display_name: String
    public var description: String
    public var min_duration_ms: Int
    public var max_duration_ms: Int
    public var layout: String
    public var pacing: String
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
