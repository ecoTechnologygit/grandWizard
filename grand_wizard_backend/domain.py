from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Mapping


class ClipJobState(str, Enum):
    CREATED = "created"
    VIDEO_INGESTED = "video_ingested"
    AUDIO_EXTRACTED = "audio_extracted"
    TRANSCRIBED = "transcribed"
    HIGHLIGHTS_SELECTED = "highlights_selected"
    CLIPS_RENDERED = "clips_rendered"
    NARRATION_ATTACHED = "narration_attached"
    TEXT_OUTPUTS_GENERATED = "text_outputs_generated"
    DELIVERED = "delivered"
    FAILED = "failed"


WORKFLOW_STATES: tuple[ClipJobState, ...] = (
    ClipJobState.CREATED,
    ClipJobState.VIDEO_INGESTED,
    ClipJobState.AUDIO_EXTRACTED,
    ClipJobState.TRANSCRIBED,
    ClipJobState.HIGHLIGHTS_SELECTED,
    ClipJobState.CLIPS_RENDERED,
    ClipJobState.NARRATION_ATTACHED,
    ClipJobState.TEXT_OUTPUTS_GENERATED,
    ClipJobState.DELIVERED,
)


@dataclass(frozen=True, slots=True)
class _Identifier:
    value: str

    def __post_init__(self) -> None:
        if not self.value or not self.value.strip():
            raise ValueError(f"{type(self).__name__} cannot be blank")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class MediaAssetId(_Identifier):
    pass


@dataclass(frozen=True, slots=True)
class MediaSourceId(_Identifier):
    pass


@dataclass(frozen=True, slots=True)
class ClipJobId(_Identifier):
    pass


@dataclass(frozen=True, slots=True)
class TranscriptSegmentId(_Identifier):
    pass


@dataclass(frozen=True, slots=True)
class HighlightId(_Identifier):
    pass


@dataclass(frozen=True, slots=True)
class PlatformId(_Identifier):
    pass


@dataclass(frozen=True, slots=True)
class CaptionTemplateId(_Identifier):
    pass

@dataclass(frozen=True, slots=True)
class AccountPackageId(_Identifier):
    pass


DEFAULT_ACCOUNT_ID = "default"
MAX_ACCOUNT_PACKAGE_NAME_CHARS = 80
MAX_ACCOUNT_PACKAGE_NICHE_CHARS = 160


@dataclass(frozen=True, slots=True)
class AccountPackage:
    account_id: AccountPackageId
    owner_id: str
    display_name: str
    niche: str = ""
    created_at: str | None = None
    updated_at: str | None = None

    def __post_init__(self) -> None:
        if not self.account_id.value.strip():
            raise ValueError("account_id cannot be blank")
        if not self.owner_id.strip():
            raise ValueError("owner_id cannot be blank")
        if not self.display_name.strip():
            raise ValueError("display_name cannot be blank")
        if len(self.display_name.strip()) > MAX_ACCOUNT_PACKAGE_NAME_CHARS:
            raise ValueError("display_name is too long")
        if len(self.niche.strip()) > MAX_ACCOUNT_PACKAGE_NICHE_CHARS:
            raise ValueError("niche is too long")



MAX_CAPTION_TEMPLATE_NAME_CHARS = 80
MAX_CAPTION_TEMPLATE_LABEL_CHARS = 64
MAX_CAPTION_TEMPLATE_PROMPT_CHARS = 2_000


@dataclass(frozen=True, slots=True)
class CaptionStyleTemplate:
    template_id: CaptionTemplateId
    owner_id: str
    display_name: str
    platform_label: str
    caption_style_prompt: str
    display_label: str
    created_at: str | None = None
    updated_at: str | None = None

    def __post_init__(self) -> None:
        if not self.owner_id.strip():
            raise ValueError("owner_id cannot be blank")
        if not self.display_name.strip():
            raise ValueError("display_name cannot be blank")
        if len(self.display_name.strip()) > MAX_CAPTION_TEMPLATE_NAME_CHARS:
            raise ValueError("display_name is too long")
        if not self.platform_label.strip():
            raise ValueError("platform_label cannot be blank")
        if len(self.platform_label.strip()) > MAX_CAPTION_TEMPLATE_LABEL_CHARS:
            raise ValueError("platform_label is too long")
        if not self.caption_style_prompt.strip():
            raise ValueError("caption_style_prompt cannot be blank")
        if len(self.caption_style_prompt.strip()) > MAX_CAPTION_TEMPLATE_PROMPT_CHARS:
            raise ValueError("caption_style_prompt is too long")
        if not self.display_label.strip():
            raise ValueError("display_label cannot be blank")
        if len(self.display_label.strip()) > MAX_CAPTION_TEMPLATE_LABEL_CHARS:
            raise ValueError("display_label is too long")


SUBTITLE_STYLE_IDS = frozenset({"none", "clean", "bold", "step", "editorial", "narrative"})


@dataclass(frozen=True, slots=True)
class VideoStyle:
    style_id: str
    display_name: str
    description: str
    min_duration_ms: int
    max_duration_ms: int
    layout: str
    pacing: str

    def __post_init__(self) -> None:
        if not all(value.strip() for value in (self.style_id, self.display_name, self.description)):
            raise ValueError("video style id, name, and description are required")
        if not 0 < self.min_duration_ms <= self.max_duration_ms:
            raise ValueError("video style duration targets must be positive and ordered")
        if self.layout not in {"source", "speaker", "fit"}:
            raise ValueError("unknown video layout")
        if self.pacing not in {"natural", "tight", "story"}:
            raise ValueError("unknown video pacing")


@dataclass(frozen=True, slots=True)
class PublishingPreset:
    preset_id: str
    owner_id: str
    display_name: str
    platform_id: PlatformId
    video_style: VideoStyle
    subtitle_style: str
    caption_style_prompt: str
    max_caption_chars: int = 400
    caption_template_id: CaptionTemplateId | None = None
    is_builtin: bool = False
    created_at: str | None = None
    updated_at: str | None = None

    def __post_init__(self) -> None:
        if not self.preset_id.strip() or "/" in self.preset_id:
            raise ValueError("publishing preset id must be a nonblank path segment")
        if not self.owner_id.strip():
            raise ValueError("owner_id cannot be blank")
        if not self.display_name.strip() or len(self.display_name) > MAX_CAPTION_TEMPLATE_NAME_CHARS:
            raise ValueError("publishing preset display_name must contain 1–80 characters")
        if self.platform_id.value not in {"instagram_reels", "tiktok", "x"}:
            raise ValueError("publishing preset platform_id must be instagram_reels, tiktok, or x")
        if self.subtitle_style not in SUBTITLE_STYLE_IDS:
            raise ValueError("unknown subtitle_style")
        if not self.caption_style_prompt.strip() or len(self.caption_style_prompt) > MAX_CAPTION_TEMPLATE_PROMPT_CHARS:
            raise ValueError("caption_style_prompt must contain 1–2000 characters")
        if type(self.max_caption_chars) is not int or not 1 <= self.max_caption_chars <= 2_200:
            raise ValueError("max_caption_chars must be an integer between 1 and 2200")


@dataclass(frozen=True, slots=True)
class TimestampRange:
    start_ms: int
    end_ms: int

    def __post_init__(self) -> None:
        if self.start_ms < 0:
            raise ValueError("start_ms must be non-negative")
        if self.end_ms <= self.start_ms:
            raise ValueError("end_ms must be after start_ms")

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def contains(self, other: "TimestampRange") -> bool:
        return self.start_ms <= other.start_ms and other.end_ms <= self.end_ms


@dataclass(frozen=True, slots=True)
class MediaSource:
    source_id: MediaSourceId
    original_uri: str
    filename: str
    duration_ms: int
    content_type: str

    def __post_init__(self) -> None:
        if self.duration_ms <= 0:
            raise ValueError("duration_ms must be positive")
        if not self.original_uri:
            raise ValueError("original_uri is required")
        if not self.filename:
            raise ValueError("filename is required")

    @property
    def range(self) -> TimestampRange:
        return TimestampRange(0, self.duration_ms)


@dataclass(frozen=True, slots=True)
class AudioBatch:
    asset_id: MediaAssetId
    source_range: TimestampRange
    uri: str
    sample_rate_hz: int


@dataclass(frozen=True, slots=True)
class TranscriptWord:
    source_range: TimestampRange
    text: str

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("transcript word text cannot be blank")


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    segment_id: TranscriptSegmentId
    source_range: TimestampRange
    text: str
    confidence: float
    words: tuple[TranscriptWord, ...] = ()

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("transcript text cannot be blank")
        if not 0 <= self.confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class HighlightRange:
    highlight_id: HighlightId
    source_range: TimestampRange
    title: str
    reason: str
    source_segment_ids: tuple[TranscriptSegmentId, ...]
    publishing_preset_id: str | None = None
    edit_ranges: tuple[TimestampRange, ...] = ()

    def __post_init__(self) -> None:
        if not self.title.strip():
            raise ValueError("highlight title cannot be blank")
        if not self.reason.strip():
            raise ValueError("highlight reason cannot be blank")
        if not self.source_segment_ids:
            raise ValueError("highlight must reference transcript segments")
        previous_end = self.source_range.start_ms
        for interval in self.edit_ranges:
            if not self.source_range.contains(interval) or interval.start_ms < previous_end:
                raise ValueError("highlight edit_ranges must be ordered, disjoint, and source-bounded")
            previous_end = interval.end_ms


@dataclass(frozen=True, slots=True)
class ClipTimingVerification:
    """Measured clip timing relative to the requested source range.

    Boundary offset fields are signed milliseconds: measured source-relative
    boundary minus the requested highlight boundary. Positive start offsets
    mean the emitted stream begins late; negative end offsets mean it ends
    early.
    For an edited clip, duration and stream offsets refer to the concatenated
    edit timeline; RenderedClipAsset.edit_ranges preserves its source mapping.
    """

    measured_duration_ms: float
    duration_offset_ms: float
    video_start_offset_ms: float | None
    video_end_offset_ms: float | None
    audio_start_offset_ms: float | None
    audio_end_offset_ms: float | None
    max_audio_video_boundary_skew_ms: float | None
    stream_duration_mismatch_ms: float | None
    tolerance_ms: int
    verified: bool
    verification_method: str = "source_boundary"


@dataclass(frozen=True, slots=True)
class RenderedClipAsset:
    asset_id: MediaAssetId
    highlight_id: HighlightId
    source_range: TimestampRange
    uri: str
    filename: str
    content_type: str
    byte_size: int
    video_codec: str
    audio_codec: str
    narration_asset_id: MediaAssetId | None = None
    download_url: str | None = None
    timing_verification: ClipTimingVerification | None = None
    publishing_preset_id: str | None = None
    edit_ranges: tuple[TimestampRange, ...] = ()
    subtitle_uri: str | None = None
    subtitle_download_url: str | None = None

    def __post_init__(self) -> None:
        if self.byte_size <= 0:
            raise ValueError("byte_size must be positive")
        if not self.uri:
            raise ValueError("rendered clip uri is required")
        if not self.filename:
            raise ValueError("rendered clip filename is required")


@dataclass(frozen=True, slots=True)
class PlatformTextConfig:
    platform_id: PlatformId
    display_name: str
    prompt_description: str
    max_caption_chars: int
    headline_required: bool
    hashtag_style: str

    def __post_init__(self) -> None:
        if not self.display_name.strip():
            raise ValueError("display_name cannot be blank")
        if not self.prompt_description.strip():
            raise ValueError("prompt_description cannot be blank")
        if self.max_caption_chars <= 0:
            raise ValueError("max_caption_chars must be positive")


@dataclass(frozen=True, slots=True)
class FullTextOutputArtifact:
    asset_id: MediaAssetId
    uri: str
    transcript_text: str
    summary: str
    segment_count: int
    download_url: str | None = None

    def __post_init__(self) -> None:
        if self.segment_count <= 0:
            raise ValueError("segment_count must be positive")
        if not self.transcript_text.strip():
            raise ValueError("transcript_text cannot be blank")
        if not self.summary.strip():
            raise ValueError("summary cannot be blank")


@dataclass(frozen=True, slots=True)
class PlatformHighlightText:
    platform_id: PlatformId
    headline: str
    caption: str
    tags: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.caption.strip():
            raise ValueError("caption cannot be blank")


@dataclass(frozen=True, slots=True)
class CaptionTemplateHighlightText:
    template_id: CaptionTemplateId
    template_name: str
    display_label: str
    platform_label: str
    caption: str

    def __post_init__(self) -> None:
        if not self.template_name.strip():
            raise ValueError("template_name cannot be blank")
        if not self.display_label.strip():
            raise ValueError("display_label cannot be blank")
        if not self.platform_label.strip():
            raise ValueError("platform_label cannot be blank")
        if not self.caption.strip():
            raise ValueError("caption cannot be blank")


@dataclass(frozen=True, slots=True)
class HighlightTextOutputArtifact:
    highlight_id: HighlightId
    by_platform: Mapping[PlatformId, PlatformHighlightText]
    by_caption_template: Mapping[CaptionTemplateId, CaptionTemplateHighlightText] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.by_platform and not self.by_caption_template:
            raise ValueError("highlight text must include at least one caption")


@dataclass(frozen=True, slots=True)
class DeliveryManifest:
    clip_assets: tuple[RenderedClipAsset, ...]
    full_text_output: FullTextOutputArtifact
    highlight_text_outputs: tuple[HighlightTextOutputArtifact, ...]
    publishing_presets: tuple[PublishingPreset, ...] = ()

    def __post_init__(self) -> None:
        if not self.clip_assets:
            raise ValueError("delivery requires rendered clip assets")
        if not self.highlight_text_outputs:
            raise ValueError("delivery requires highlight text outputs")


@dataclass(frozen=True, slots=True)
class JobStateEvent:
    state: ClipJobState
    step: int



@dataclass(frozen=True, slots=True)
class StageTiming:
    stage: ClipJobState
    started_at: str
    completed_at: str
    duration_ms: int
    status: str
    error: str | None = None

    def __post_init__(self) -> None:
        if self.duration_ms < 0:
            raise ValueError("stage timing duration_ms cannot be negative")
        if self.status not in {"succeeded", "failed"}:
            raise ValueError("stage timing status must be succeeded or failed")
        if self.status == "failed" and not (self.error or "").strip():
            raise ValueError("failed stage timings require error")
        if self.status == "succeeded" and self.error is not None:
            raise ValueError("succeeded stage timings cannot include error")


@dataclass(frozen=True, slots=True)
class ClipJob:
    job_id: ClipJobId
    owner_id: str
    source: MediaSource
    state: ClipJobState = ClipJobState.CREATED
    state_history: tuple[JobStateEvent, ...] = (JobStateEvent(ClipJobState.CREATED, 0),)
    audio_batches: tuple[AudioBatch, ...] = ()
    transcript_segments: tuple[TranscriptSegment, ...] = ()
    highlights: tuple[HighlightRange, ...] = ()
    rendered_clips: tuple[RenderedClipAsset, ...] = ()
    full_text_output: FullTextOutputArtifact | None = None
    highlight_text_outputs: tuple[HighlightTextOutputArtifact, ...] = ()
    selected_caption_templates: tuple[CaptionStyleTemplate, ...] = ()
    delivery: DeliveryManifest | None = None
    failure_reason: str | None = None
    stage_timings: tuple[StageTiming, ...] = ()
    account_id: str = DEFAULT_ACCOUNT_ID
    selected_publishing_presets: tuple[PublishingPreset, ...] = ()

    def __post_init__(self) -> None:
        if not self.owner_id.strip():
            raise ValueError("owner_id cannot be blank")
        if not self.account_id.strip():
            raise ValueError("account_id cannot be blank")
        if self.state_history[-1].state != self.state:
            raise ValueError("state_history must end at the current state")
        if self.state is ClipJobState.FAILED and not self.failure_reason:
            raise ValueError("failed jobs require failure_reason")

    def transition(self, state: ClipJobState, **changes: object) -> "ClipJob":
        if self.state is ClipJobState.FAILED:
            raise ValueError("failed jobs cannot transition")
        if self.state is ClipJobState.DELIVERED:
            raise ValueError("delivered jobs cannot transition")
        if state is not ClipJobState.FAILED:
            current_index = WORKFLOW_STATES.index(self.state)
            expected = WORKFLOW_STATES[current_index + 1]
            if state is not expected:
                raise ValueError(f"invalid transition {self.state.value} -> {state.value}; expected {expected.value}")
        next_event = JobStateEvent(state, self.state_history[-1].step + 1)
        return replace(self, state=state, state_history=(*self.state_history, next_event), **changes)

    def fail(self, reason: str) -> "ClipJob":
        if not reason.strip():
            raise ValueError("failure reason cannot be blank")
        next_event = JobStateEvent(ClipJobState.FAILED, self.state_history[-1].step + 1)
        return replace(
            self,
            state=ClipJobState.FAILED,
            state_history=(*self.state_history, next_event),
            failure_reason=reason,
        )

    def reopen_after_failure(self) -> "ClipJob":
        if self.state is not ClipJobState.FAILED:
            return self
        checkpoint = next(
            event.state for event in reversed(self.state_history[:-1]) if event.state in WORKFLOW_STATES
        )
        next_event = JobStateEvent(checkpoint, self.state_history[-1].step + 1)
        return replace(self, state=checkpoint, state_history=(*self.state_history, next_event))
