from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from .adapters import (
    DeterministicHighlightSelector,
    DeterministicMediaProcessor,
    DeterministicNarrationService,
    DeterministicTextGenerationService,
    DeterministicTranscriptionService,
    FirebaseAssetStore,
    FirebaseJobStateStore,
    FirebaseRawVideoUploadSessionCreator,
    FirebaseStorageMediaSourceLoader,
    FfmpegMediaProcessor,
    LocalAssetStore,
    LocalDeliveryService,
    LocalJobStateStore,
    LocalRawVideoUploadSessionCreator,
    OpenAIResponsesHighlightSelector,
    OpenAIResponsesTextGenerationService,
    OpenAITtsNarrationService,
    OpenAIWhisperTranscriptionService,
    audio_batch_file_loader,
)
from .domain import ClipJob, ClipJobId, ClipJobState, MediaSource, MediaSourceId, PlatformId, RenderedClipAsset
from .platforms import PlatformRegistry, default_platform_registry
from .ports import (
    AssetStore,
    AttachNarrationRequest,
    AudioExtractionRequest,
    ClipJobCreateRequest,
    ClipRenderRequest,
    DeliveryService,
    HighlightSelectionRequest,
    HighlightSelector,
    JobStateStore,
    MediaProcessor,
    NarrationRequest,
    RawVideoUploadSessionCreator,
    NarrationService,
    TextGenerationRequest,
    TextGenerationService,
    TranscriptionRequest,
    TranscriptionService,
)
from .serialization import decode_clip_job
from .settings import RuntimeSettings


@dataclass(frozen=True, slots=True)
class PipelineComponents:
    job_store: JobStateStore
    asset_store: AssetStore
    media_processor: MediaProcessor
    transcriber: TranscriptionService
    highlight_selector: HighlightSelector
    narrator: NarrationService
    text_generator: TextGenerationService
    delivery: DeliveryService
    platform_registry: PlatformRegistry


class RuntimeConfigurationError(RuntimeError):
    """Raised when a runtime would otherwise fall back to unsafe local state."""

_FIREBASE_CLIENT_CONSTRUCTION_ERROR = (
    "Firebase clients could not be constructed from production configuration; "
    "verify Firebase credentials, project, billing, and storage bucket configuration"
)
_OPENAI_CLIENT_CONSTRUCTION_ERROR = (
    "OpenAI client could not be constructed from production configuration; "
    "verify OPENAI_API_KEY and OpenAI SDK installation"
)

_CLIP_ASSET_WORKER_LIMIT = 3


class ClipPipeline:
    def __init__(self, components: PipelineComponents) -> None:
        self._components = components

    @property
    def job_store(self) -> JobStateStore:
        return self._components.job_store

    def create(self, request: ClipJobCreateRequest) -> ClipJob:
        job = self._new_job(request)
        self._components.job_store.save(job)
        return job

    def run(self, request: ClipJobCreateRequest) -> ClipJob:
        job = self.create(request)
        while job.state not in (ClipJobState.DELIVERED, ClipJobState.FAILED):
            job = self.advance(job.job_id, platform_ids=request.platform_ids)
        return job

    def advance(self, job_id: ClipJobId, *, platform_ids: tuple[PlatformId, ...] = ()) -> ClipJob:
        job = self._components.job_store.get(job_id)
        if job.state in (ClipJobState.DELIVERED, ClipJobState.FAILED):
            return job
        try:
            if job.state is ClipJobState.CREATED:
                job = job.transition(ClipJobState.VIDEO_INGESTED)
            elif job.state is ClipJobState.VIDEO_INGESTED:
                job = self._extract_and_transcribe(job)
            elif job.state is ClipJobState.AUDIO_EXTRACTED:
                job = self._extract_and_transcribe(job)
            elif job.state is ClipJobState.TRANSCRIBED:
                highlight_result = self._components.highlight_selector.select(
                    HighlightSelectionRequest(
                        job_id=job.job_id,
                        source=job.source,
                        transcript_segments=job.transcript_segments,
                    )
                )
                job = job.transition(ClipJobState.HIGHLIGHTS_SELECTED, highlights=highlight_result.highlights)
            elif job.state is ClipJobState.HIGHLIGHTS_SELECTED:
                job = self._render_and_attach_narration(job)
            elif job.state is ClipJobState.CLIPS_RENDERED:
                job = self._render_and_attach_narration(job, record_clips_rendered=False)
            elif job.state is ClipJobState.NARRATION_ATTACHED:
                text_result = self._components.text_generator.generate(
                    TextGenerationRequest(
                        job_id=job.job_id,
                        source=job.source,
                        transcript_segments=job.transcript_segments,
                        highlights=job.highlights,
                        platform_configs=self._platform_configs_for_ids(platform_ids),
                    )
                )
                job = job.transition(
                    ClipJobState.TEXT_OUTPUTS_GENERATED,
                    full_text_output=text_result.full_text_output,
                    highlight_text_outputs=text_result.highlight_text_outputs,
                )
            elif job.state is ClipJobState.TEXT_OUTPUTS_GENERATED:
                delivery = self._components.delivery.deliver(job)
                job = job.transition(ClipJobState.DELIVERED, delivery=delivery)
            self._components.job_store.save(job)
            return job
        except Exception as exc:
            failed_job = job.fail(str(exc))
            self._components.job_store.save(failed_job)
            raise

    def _platform_configs_for_ids(self, platform_ids: tuple[PlatformId, ...]):
        if not platform_ids:
            return self._components.platform_registry.configs()
        try:
            return tuple(self._components.platform_registry.get(platform_id) for platform_id in platform_ids)
        except KeyError as exc:
            missing = exc.args[0]
            if isinstance(missing, PlatformId):
                raise ValueError(f"unknown platform_id {missing.value}") from exc
            raise ValueError("unknown platform_id") from exc

    def _extract_and_transcribe(self, job: ClipJob) -> ClipJob:
        audio_result = self._components.media_processor.extract_audio(
            AudioExtractionRequest(job_id=job.job_id, owner_id=job.owner_id, source=job.source)
        )
        audio_job = job.transition(ClipJobState.AUDIO_EXTRACTED, audio_batches=audio_result.batches)
        transcription_result = self._components.transcriber.transcribe(
            TranscriptionRequest(job_id=audio_job.job_id, audio_batches=audio_job.audio_batches)
        )
        return audio_job.transition(
            ClipJobState.TRANSCRIBED,
            transcript_segments=transcription_result.segments,
        )

    def _render_and_attach_narration(self, job: ClipJob, *, record_clips_rendered: bool = True) -> ClipJob:
        rendered_job = job.transition(ClipJobState.CLIPS_RENDERED, rendered_clips=()) if record_clips_rendered else job
        if not job.highlights:
            return rendered_job.transition(ClipJobState.NARRATION_ATTACHED, rendered_clips=())

        def render_attach(highlight: HighlightRange) -> RenderedClipAsset:
            clip = self._components.media_processor.render_clip(
                ClipRenderRequest(
                    job_id=job.job_id,
                    owner_id=job.owner_id,
                    source=job.source,
                    highlight=highlight,
                )
            )
            return self._attach_narration(rendered_job, clip)

        worker_count = min(_CLIP_ASSET_WORKER_LIMIT, len(job.highlights))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            narrated_clips = tuple(executor.map(render_attach, job.highlights))
        return rendered_job.transition(ClipJobState.NARRATION_ATTACHED, rendered_clips=narrated_clips)

    def _attach_narration(self, job: ClipJob, clip: RenderedClipAsset) -> RenderedClipAsset:
        highlight = next(item for item in job.highlights if item.highlight_id == clip.highlight_id)
        narration = self._components.narrator.synthesize(
            NarrationRequest(
                job_id=job.job_id,
                highlight=highlight,
                script=f"Narration for {highlight.title}: {highlight.reason}",
            )
        )
        return self._components.media_processor.attach_narration(
            AttachNarrationRequest(job_id=job.job_id, clip=clip, narration=narration)
        )

    @staticmethod
    def _new_job(request: ClipJobCreateRequest) -> ClipJob:
        source_id = MediaSourceId(_slug(f"{request.owner_id}-{request.filename}"))
        source = MediaSource(
            source_id=source_id,
            original_uri=request.source_uri,
            filename=request.filename,
            duration_ms=request.duration_ms,
            content_type=request.content_type,
        )
        return ClipJob(job_id=ClipJobId(f"job-{source_id.value}"), owner_id=request.owner_id, source=source)


def build_pipeline(components: PipelineComponents) -> ClipPipeline:
    return ClipPipeline(components)


def build_local_pipeline(platform_registry: PlatformRegistry | None = None) -> ClipPipeline:
    asset_store = LocalAssetStore()
    return _build_deterministic_pipeline(
        job_store=LocalJobStateStore(),
        asset_store=asset_store,
        platform_registry=platform_registry,
    )


def build_runtime_pipeline(
    settings: RuntimeSettings | None = None,
    *,
    firestore_client: object | None = None,
    storage_bucket: object | None = None,
    openai_client: object | None = None,
    ffmpeg_runner: Callable[[tuple[str, ...]], None] | None = None,
    ffmpeg_executable: str | None = None,
    platform_registry: PlatformRegistry | None = None,
) -> ClipPipeline:
    runtime_settings = settings or RuntimeSettings.from_env()
    if runtime_settings.grand_wizard_env == "local":
        return build_local_pipeline(platform_registry=platform_registry)

    _validate_production_job_settings(runtime_settings)
    if firestore_client is None or storage_bucket is None:
        raise RuntimeConfigurationError("Firebase Firestore and Storage clients are required in production")

    asset_store = FirebaseAssetStore(storage_bucket)
    actual_openai_client = openai_client or _build_openai_client(runtime_settings.openai_api_key)
    temp_dir = runtime_settings.runtime_temp_dir or None
    source_loader = FirebaseStorageMediaSourceLoader(storage_bucket, runtime_settings.firebase_storage_bucket, temp_dir)
    return build_pipeline(
        PipelineComponents(
            job_store=FirebaseJobStateStore(firestore_client, decode_clip_job),
            asset_store=asset_store,
            media_processor=FfmpegMediaProcessor(
                asset_store,
                source_loader,
                temp_dir=temp_dir,
                ffmpeg_executable=ffmpeg_executable or _ffmpeg_executable(),
                runner=ffmpeg_runner,
            ),
            transcriber=OpenAIWhisperTranscriptionService(
                actual_openai_client,
                audio_batch_file_loader,
                model=runtime_settings.openai_transcription_model,
            ),
            highlight_selector=OpenAIResponsesHighlightSelector(
                actual_openai_client,
                model=runtime_settings.openai_text_model,
            ),
            narrator=OpenAITtsNarrationService(
                actual_openai_client,
                asset_store,
                model=runtime_settings.openai_tts_model,
                voice=runtime_settings.openai_tts_voice,
                temp_dir=temp_dir,
            ),
            text_generator=OpenAIResponsesTextGenerationService(
                actual_openai_client,
                asset_store,
                model=runtime_settings.openai_text_model,
            ),
            delivery=LocalDeliveryService(),
            platform_registry=platform_registry or default_platform_registry(),
        )
    )


def runtime_pipeline_factory(
    settings: RuntimeSettings | None = None,
    *,
    firestore_client_factory: Callable[[], object] | None = None,
    storage_bucket_factory: Callable[[str], object] | None = None,
    platform_registry: PlatformRegistry | None = None,
) -> Callable[[], ClipPipeline]:
    runtime_settings = settings or RuntimeSettings.from_env()
    if runtime_settings.grand_wizard_env == "local":
        pipeline = build_local_pipeline(platform_registry=platform_registry)
        return lambda: pipeline

    def make_pipeline() -> ClipPipeline:
        _validate_production_job_settings(runtime_settings)
        try:
            firestore_client = firestore_client_factory() if firestore_client_factory is not None else None
            storage_bucket = (
                storage_bucket_factory(runtime_settings.firebase_storage_bucket)
                if storage_bucket_factory is not None
                else None
            )
        except Exception as exc:
            raise RuntimeConfigurationError(_FIREBASE_CLIENT_CONSTRUCTION_ERROR) from exc
        return build_runtime_pipeline(
            runtime_settings,
            firestore_client=firestore_client,
            storage_bucket=storage_bucket,
            platform_registry=platform_registry,
        )

    return make_pipeline

def build_upload_session_creator(
    settings: RuntimeSettings | None = None,
    *,
    storage_bucket: object | None = None,
) -> RawVideoUploadSessionCreator:
    runtime_settings = settings or RuntimeSettings.from_env()
    if runtime_settings.grand_wizard_env == "local":
        return LocalRawVideoUploadSessionCreator()

    _validate_production_base_settings(runtime_settings)
    if storage_bucket is None:
        raise RuntimeConfigurationError("Firebase Storage bucket is required for upload sessions in production")
    return FirebaseRawVideoUploadSessionCreator(storage_bucket)


def upload_session_creator_factory(
    settings: RuntimeSettings | None = None,
    *,
    storage_bucket_factory: Callable[[str], object] | None = None,
) -> Callable[[], RawVideoUploadSessionCreator]:
    runtime_settings = settings or RuntimeSettings.from_env()
    if runtime_settings.grand_wizard_env == "local":
        creator = LocalRawVideoUploadSessionCreator()
        return lambda: creator

    def make_creator() -> RawVideoUploadSessionCreator:
        _validate_production_base_settings(runtime_settings)
        try:
            storage_bucket = (
                storage_bucket_factory(runtime_settings.firebase_storage_bucket)
                if storage_bucket_factory is not None
                else None
            )
        except Exception as exc:
            raise RuntimeConfigurationError(_FIREBASE_CLIENT_CONSTRUCTION_ERROR) from exc
        return build_upload_session_creator(runtime_settings, storage_bucket=storage_bucket)

    return make_creator


def _validate_production_base_settings(runtime_settings: RuntimeSettings) -> None:
    if not runtime_settings.owner_auth_configured:
        raise RuntimeConfigurationError("owner authentication must be configured in production")
    if not runtime_settings.firebase_configured:
        raise RuntimeConfigurationError("Firebase project and storage bucket must be configured in production")


def _validate_production_job_settings(runtime_settings: RuntimeSettings) -> None:
    _validate_production_base_settings(runtime_settings)
    if not runtime_settings.openai_api_key:
        raise RuntimeConfigurationError("OPENAI_API_KEY must be configured in production for media jobs")
    if not runtime_settings.openai_transcription_model:
        raise RuntimeConfigurationError("OPENAI_TRANSCRIPTION_MODEL must be configured in production")
    if not runtime_settings.openai_text_model:
        raise RuntimeConfigurationError("OPENAI_TEXT_MODEL must be configured in production")
    if not runtime_settings.openai_tts_model or not runtime_settings.openai_tts_voice:
        raise RuntimeConfigurationError("OpenAI speech model and voice must be configured in production")


def _build_openai_client(api_key: str) -> object:
    try:
        from openai import OpenAI
    except Exception as exc:
        raise RuntimeConfigurationError(_OPENAI_CLIENT_CONSTRUCTION_ERROR) from exc
    try:
        return OpenAI(api_key=api_key)
    except Exception as exc:
        raise RuntimeConfigurationError(_OPENAI_CLIENT_CONSTRUCTION_ERROR) from exc


def _ffmpeg_executable() -> str:
    try:
        import imageio_ffmpeg
    except Exception:
        return "ffmpeg"
    return str(imageio_ffmpeg.get_ffmpeg_exe())


def sample_video_request() -> ClipJobCreateRequest:
    return ClipJobCreateRequest(
        owner_id="owner-local",
        source_uri="file://local-dev/sample-footage.mp4",
        filename="sample-footage.mp4",
        duration_ms=600_000,
    )


def _build_deterministic_pipeline(
    *,
    job_store: JobStateStore,
    asset_store: AssetStore,
    platform_registry: PlatformRegistry | None,
) -> ClipPipeline:
    return build_pipeline(
        PipelineComponents(
            job_store=job_store,
            asset_store=asset_store,
            media_processor=DeterministicMediaProcessor(asset_store),
            transcriber=DeterministicTranscriptionService(),
            highlight_selector=DeterministicHighlightSelector(),
            narrator=DeterministicNarrationService(asset_store),
            text_generator=DeterministicTextGenerationService(),
            delivery=LocalDeliveryService(),
            platform_registry=platform_registry or default_platform_registry(),
        )
    )


def _slug(value: str) -> str:
    cleaned = []
    previous_dash = False
    for char in value.lower():
        if char.isalnum():
            cleaned.append(char)
            previous_dash = False
        elif not previous_dash:
            cleaned.append("-")
            previous_dash = True
    return "".join(cleaned).strip("-") or "media-source"
