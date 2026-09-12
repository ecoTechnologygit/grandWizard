import Foundation

public struct DeliveryLink: Equatable, Identifiable, Sendable {
    public var id: String { url }
    public var title: String
    public var url: String
}

public struct CaptionPresentation: Equatable, Identifiable, Sendable {
    public var id: String { "\(highlightID)-\(platformID)" }
    public var highlightID: String
    public var platformID: String
    public var headline: String?
    public var caption: String
    public var tags: [String]
    public var publishingPresetName: String?
}

public struct DeliveryPresentation: Equatable, Sendable {
    public var jobID: String
    public var state: String
    public var clipDownloadLinks: [DeliveryLink]
    public var subtitleDownloadLinks: [DeliveryLink]
    public var transcriptText: String
    public var summary: String
    public var fullTextDownloadURL: String?
    public var captions: [CaptionPresentation]
    public var sourceVideoDownloadURL: String?
    public var sourceVideoUnavailableReason: String?

    public init(result: DeliveryResult) {
        self.jobID = result.job.job_id
        self.state = result.job.state
        let presets = result.delivery.publishing_presets ?? result.job.selected_publishing_presets ?? []
        self.clipDownloadLinks = result.delivery.clip_assets.compactMap { asset in
            let url = OwnerConfiguration.sanitize(asset.download_url)
            guard !url.isEmpty else { return nil }
            let preset = presets.first { $0.preset_id == asset.publishing_preset_id }
            return DeliveryLink(title: preset.map { "\($0.display_name) · \(asset.filename)" } ?? asset.filename, url: url)
        }
        self.subtitleDownloadLinks = result.delivery.clip_assets.compactMap { asset in
            let url = OwnerConfiguration.sanitize(asset.subtitle_download_url)
            guard !url.isEmpty else { return nil }
            let preset = presets.first { $0.preset_id == asset.publishing_preset_id }
            return DeliveryLink(title: "\(preset?.display_name ?? asset.filename) · Subtitles (SRT)", url: url)
        }
        self.transcriptText = result.delivery.full_text_output.transcript_text
        self.summary = result.delivery.full_text_output.summary
        self.fullTextDownloadURL = OwnerConfiguration.sanitize(result.delivery.full_text_output.download_url)
        if self.fullTextDownloadURL?.isEmpty == true { self.fullTextDownloadURL = nil }
        self.captions = result.delivery.highlight_text_outputs.flatMap { output in
            let asset = result.delivery.clip_assets.first { $0.highlight_id == output.highlight_id }
            let preset = presets.first { $0.preset_id == asset?.publishing_preset_id }
            return output.by_platform.sorted(by: { $0.key < $1.key }).map { platformID, text in
                CaptionPresentation(
                    highlightID: output.highlight_id ?? "highlight",
                    platformID: platformID,
                    headline: text.headline,
                    caption: text.caption,
                    tags: text.tags ?? [],
                    publishingPresetName: preset?.display_name
                )
            }
        }
        self.sourceVideoDownloadURL = OwnerConfiguration.sanitize(result.source_video?.download_url)
        if self.sourceVideoDownloadURL?.isEmpty == true { self.sourceVideoDownloadURL = nil }
        self.sourceVideoUnavailableReason = OwnerConfiguration.sanitize(result.source_video?.unavailable_reason)
        if self.sourceVideoUnavailableReason?.isEmpty == true { self.sourceVideoUnavailableReason = nil }
    }
}
