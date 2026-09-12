from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol

from .domain import (
    AccountPackage,
    AudioBatch,
    ClipJob,
    CaptionStyleTemplate,
    CaptionTemplateId,
    ClipJobId,
    DEFAULT_ACCOUNT_ID,
    DeliveryManifest,
    FullTextOutputArtifact,
    HighlightRange,
    HighlightTextOutputArtifact,
    MediaAssetId,
    MediaSource,
    PlatformId,
    PlatformTextConfig,
    RenderedClipAsset,
    PublishingPreset,
    TimestampRange,
    TranscriptSegment,
)

# 16 kHz mono AAC/M4A at 48 kbps is roughly 5.4 MB per 15-minute batch,
# safely below OpenAI's 25 MB transcription upload cap while allowing a
# one-hour video to transcribe as four concurrent requests.
DEFAULT_AUDIO_BATCH_DURATION_MS = 900_000


@dataclass(frozen=True, slots=True)
class ClipJobCreateRequest:
    owner_id: str
    source_uri: str
    filename: str
    duration_ms: int
    content_type: str = "video/mp4"
    platform_ids: tuple[PlatformId, ...] = ()
    platform_config_selection: str | None = None
    caption_template_ids: tuple[CaptionTemplateId, ...] = ()
    upload_session_id: str | None = None
    account_id: str = DEFAULT_ACCOUNT_ID
    publishing_preset_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.owner_id.strip():
            raise ValueError("owner_id is required")
        if not self.account_id.strip():
            raise ValueError("account_id is required")
        if not self.source_uri.strip():
            raise ValueError("source_uri is required")
        if not self.filename.strip():
            raise ValueError("filename is required")
        if self.duration_ms <= 0:
            raise ValueError("duration_ms must be positive")
        if not self.content_type.strip():
            raise ValueError("content_type is required")
        if self.platform_config_selection not in (None, "default"):
            raise ValueError("platform_config_selection must be default when provided")
        if self.upload_session_id is not None and not self.upload_session_id.strip():
            raise ValueError("upload_session_id cannot be blank when provided")
        seen_template_ids: set[str] = set()
        for template_id in self.caption_template_ids:
            if template_id.value in seen_template_ids:
                raise ValueError("caption_template_ids must not contain duplicates")
            seen_template_ids.add(template_id.value)
        if self.publishing_preset_ids:
            if self.caption_template_ids or self.platform_ids or self.platform_config_selection is not None:
                raise ValueError("publishing_preset_ids cannot be mixed with independent caption or platform selections")
            if any(not value.strip() or "/" in value for value in self.publishing_preset_ids):
                raise ValueError("publishing_preset_ids must contain nonblank path segments")
            if len(set(self.publishing_preset_ids)) != len(self.publishing_preset_ids):
                raise ValueError("publishing_preset_ids must not contain duplicates")


@dataclass(frozen=True, slots=True)
class ClipJobCreateResponse:
    job: ClipJob




@dataclass(frozen=True, slots=True)
class AccountPackageCreateResponse:
    account: AccountPackage


@dataclass(frozen=True, slots=True)
class AccountPackageListResponse:
    accounts: tuple[AccountPackage, ...]


@dataclass(frozen=True, slots=True)
class ClipJobStateResponse:
    job: ClipJob


@dataclass(frozen=True, slots=True)
class ClipJobDeliveryResponse:
    delivery: DeliveryManifest


@dataclass(frozen=True, slots=True)
class ClipJobLibraryItem:
    job_id: ClipJobId
    owner_id: str
    account_id: str
    filename: str
    duration_ms: int
    content_type: str
    clip_count: int
    completed_at: str | None = None


@dataclass(frozen=True, slots=True)
class ClipJobLibraryResponse:
    jobs: tuple[ClipJobLibraryItem, ...]


@dataclass(frozen=True, slots=True)
class SourceVideoAccess:
    filename: str
    content_type: str
    download_url: str | None
    unavailable_reason: str | None = None


@dataclass(frozen=True, slots=True)
class ClipJobResultResponse:
    job: ClipJob
    delivery: DeliveryManifest
    source_video: SourceVideoAccess


@dataclass(frozen=True, slots=True)
class RawVideoUploadSessionRequest:
    owner_id: str
    filename: str
    content_type: str
    byte_size: int | None = None
    duration_ms: int | None = None
    browser_origin: str | None = None
    account_id: str = DEFAULT_ACCOUNT_ID

    def __post_init__(self) -> None:
        if not self.owner_id.strip():
            raise ValueError("owner_id is required")
        if not self.account_id.strip():
            raise ValueError("account_id is required")
        if not self.filename.strip():
            raise ValueError("filename is required")
        if not self.content_type.strip():
            raise ValueError("content_type is required")
        if not self.content_type.strip().lower().startswith("video/"):
            raise ValueError("content_type must be a video media type")
        if self.byte_size is not None and self.byte_size <= 0:
            raise ValueError("byte_size must be positive when provided")
        if self.duration_ms is not None and self.duration_ms <= 0:
            raise ValueError("duration_ms must be positive when provided")


@dataclass(frozen=True, slots=True)
class RawVideoUploadInstructions:
    mode: str
    method: str
    url: str
    headers: Mapping[str, str]
    storage_path: str


@dataclass(frozen=True, slots=True)
class RawVideoUploadSessionResponse:
    upload_session_id: str
    owner_id: str
    account_id: str
    filename: str
    content_type: str
    byte_size: int | None
    duration_ms: int | None
    source_uri: str
    upload: RawVideoUploadInstructions



class UploadSessionConfigurationError(RuntimeError):
    """Raised when upload session instructions cannot be created safely."""


class RawVideoUploadSessionCreator(Protocol):
    def create_upload_session(self, request: RawVideoUploadSessionRequest) -> RawVideoUploadSessionResponse:
        """Create direct-to-storage upload instructions for a raw video."""



@dataclass(frozen=True, slots=True)
class AudioExtractionRequest:
    job_id: ClipJobId
    owner_id: str
    source: MediaSource
    account_id: str = DEFAULT_ACCOUNT_ID
    batch_duration_ms: int = DEFAULT_AUDIO_BATCH_DURATION_MS


@dataclass(frozen=True, slots=True)
class AudioExtractionResult:
    batches: tuple[AudioBatch, ...]


@dataclass(frozen=True, slots=True)
class TranscriptionRequest:
    job_id: ClipJobId
    audio_batches: tuple[AudioBatch, ...]


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    segments: tuple[TranscriptSegment, ...]


@dataclass(frozen=True, slots=True)
class HighlightSelectionRequest:
    job_id: ClipJobId
    source: MediaSource
    transcript_segments: tuple[TranscriptSegment, ...]
    publishing_preset: PublishingPreset | None = None


@dataclass(frozen=True, slots=True)
class HighlightSelectionResult:
    highlights: tuple[HighlightRange, ...]


@dataclass(frozen=True, slots=True)
class ClipRenderRequest:
    job_id: ClipJobId
    owner_id: str
    source: MediaSource
    highlight: HighlightRange
    account_id: str = DEFAULT_ACCOUNT_ID
    publishing_preset: PublishingPreset | None = None
    transcript_segments: tuple[TranscriptSegment, ...] = ()


@dataclass(frozen=True, slots=True)
class NarrationRequest:
    job_id: ClipJobId
    highlight: HighlightRange
    script: str


@dataclass(frozen=True, slots=True)
class NarrationResult:
    asset_id: MediaAssetId
    uri: str
    source_range: TimestampRange
    script: str
    local_uri: str | None = None


@dataclass(frozen=True, slots=True)
class AttachNarrationRequest:
    job_id: ClipJobId
    clip: RenderedClipAsset
    narration: NarrationResult


@dataclass(frozen=True, slots=True)
class TextGenerationRequest:
    job_id: ClipJobId
    source: MediaSource
    transcript_segments: tuple[TranscriptSegment, ...]
    highlights: tuple[HighlightRange, ...]
    platform_configs: tuple[PlatformTextConfig, ...] = ()
    caption_templates: tuple[CaptionStyleTemplate, ...] = ()
    publishing_presets: tuple[PublishingPreset, ...] = ()

@dataclass(frozen=True, slots=True)
class TextGenerationResult:
    full_text_output: FullTextOutputArtifact
    highlight_text_outputs: tuple[HighlightTextOutputArtifact, ...]


class JobStateStore(Protocol):
    def save(self, job: ClipJob) -> None:
        """Persist the complete job state."""

    def get(self, job_id: ClipJobId) -> ClipJob:
        """Load the latest complete job state."""

    def list_delivered(self, owner_id: str, account_id: str | None = None) -> tuple[ClipJob, ...]:
        """List delivered jobs for one owner/account, newest completed first."""



class AccountPackageStore(Protocol):
    def create(self, account: AccountPackage) -> AccountPackage:
        """Persist a new owner-private account package."""

    def list(self, owner_id: str) -> tuple[AccountPackage, ...]:
        """List one owner's account packages."""

    def get(self, owner_id: str, account_id: str) -> AccountPackage:
        """Load one owner account package without leaking cross-owner existence."""

class PublishingPresetStore(Protocol):
    def create(self, preset: PublishingPreset) -> PublishingPreset:
        """Persist an owner-private publishing preset."""

    def list(self, owner_id: str) -> tuple[PublishingPreset, ...]:
        """List one owner's custom pairings."""

    def get(self, owner_id: str, preset_id: str) -> PublishingPreset:
        """Load a pairing without leaking cross-owner existence."""

    def update(self, preset: PublishingPreset) -> PublishingPreset:
        """Replace a custom pairing without modifying existing job snapshots."""

    def delete(self, owner_id: str, preset_id: str) -> None:
        """Delete a custom pairing, leaving existing jobs unchanged."""


class CaptionTemplateStore(Protocol):
    def create(self, template: CaptionStyleTemplate) -> CaptionStyleTemplate:
        """Persist a new owner-private caption template."""

    def list(self, owner_id: str) -> tuple[CaptionStyleTemplate, ...]:
        """List one owner's caption templates."""

    def get(self, owner_id: str, template_id: CaptionTemplateId) -> CaptionStyleTemplate:
        """Load one owner's caption template without leaking cross-owner existence."""

    def update(self, template: CaptionStyleTemplate) -> CaptionStyleTemplate:
        """Replace an existing owner-private caption template."""

    def delete(self, owner_id: str, template_id: CaptionTemplateId) -> None:
        """Delete one owner's caption template."""



class AssetStore(Protocol):
    def put_bytes(self, asset_id: MediaAssetId, content_type: str, data: bytes) -> str:
        """Persist asset bytes and return a delivery URI."""

    def get_bytes(self, asset_id: MediaAssetId) -> bytes:
        """Load a persisted asset by stable id for restart-safe processor handoff."""

    def put_file(self, asset_id: MediaAssetId, content_type: str, path: str) -> str:
        """Persist an asset from a local file path and return a delivery URI."""

    def download_url(self, uri: str) -> str:
        """Return a browser-readable download URL for a persisted asset URI."""


@dataclass(frozen=True, slots=True)
class MediaSourceLoadRequest:
    job_id: ClipJobId
    owner_id: str
    source: MediaSource
    account_id: str = DEFAULT_ACCOUNT_ID


@dataclass(frozen=True, slots=True)
class LoadedMediaSource:
    source: MediaSource
    local_path: str


class MediaSourceLoader(Protocol):
    def load_source(self, request: MediaSourceLoadRequest) -> LoadedMediaSource:
        """Validate and materialize an uploaded media source for processing."""

class MediaProcessor(Protocol):
    def extract_audio(self, request: AudioExtractionRequest) -> AudioExtractionResult:
        """Extract source audio into timestamp-preserving batches."""

    def render_clip(self, request: ClipRenderRequest) -> RenderedClipAsset:
        """Cut one highlight clip from the original media source."""

    def attach_narration(self, request: AttachNarrationRequest) -> RenderedClipAsset:
        """Attach narration while preserving source highlight metadata."""


class TranscriptionService(Protocol):
    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        """Transcribe audio batches and preserve source timestamps."""


class HighlightSelector(Protocol):
    def select(self, request: HighlightSelectionRequest) -> HighlightSelectionResult:
        """Choose timestamped highlights from transcript/audio context."""


class NarrationService(Protocol):
    def synthesize(self, request: NarrationRequest) -> NarrationResult:
        """Create narration audio for a highlight."""


class TextGenerationService(Protocol):
    def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        """Generate full-text and platform-specific highlight text artifacts."""


class DeliveryService(Protocol):
    def deliver(self, job: ClipJob) -> DeliveryManifest:
        """Expose rendered clips and text artifacts for the owner."""
