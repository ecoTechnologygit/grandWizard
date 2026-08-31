from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from dataclasses import dataclass, replace
from typing import Callable

from .adapters import (
    DeterministicHighlightSelector,
    DeterministicMediaProcessor,
    DeterministicTextGenerationService,
    DeterministicTranscriptionService,
    FirebaseAssetStore,
    FirebaseCaptionTemplateStore,
    FirebaseJobStateStore,
    FirebaseRawVideoUploadSessionCreator,
    FirebaseStorageMediaSourceLoader,
    FfmpegMediaProcessor,
    LocalCaptionTemplateStore,
    LocalAssetStore,
    LocalDeliveryService,
    LocalJobStateStore,
    LocalRawVideoUploadSessionCreator,
    OpenAIResponsesHighlightSelector,
    OpenAIResponsesTextGenerationService,
    OpenAIWhisperTranscriptionService,
    audio_batch_asset_loader,
    safe_filename,
)
from .domain import CaptionStyleTemplate, CaptionTemplateId, ClipJob, ClipJobId, ClipJobState, MediaSource, MediaSourceId, PlatformId, RenderedClipAsset
from .identifiers import OpaqueIdGenerator, generated_id
from .platforms import PlatformRegistry, default_platform_registry
from .ports import (
    AssetStore,
    CaptionTemplateStore,
    AudioExtractionRequest,
    ClipJobCreateRequest,
    ClipRenderRequest,
    DeliveryService,
    HighlightSelectionRequest,
    HighlightSelector,
    JobStateStore,
    MediaProcessor,
    TextGenerationRequest,
    TextGenerationService,
    TranscriptionRequest,
    TranscriptionService,
)
from .serialization import decode_caption_template, decode_clip_job
from .settings import RuntimeSettings


@dataclass(frozen=True, slots=True)
class PipelineComponents:
    job_store: JobStateStore
    caption_template_store: CaptionTemplateStore
    asset_store: AssetStore
    media_processor: MediaProcessor
    transcriber: TranscriptionService
    highlight_selector: HighlightSelector
    text_generator: TextGenerationService
    delivery: DeliveryService
    platform_registry: PlatformRegistry
    id_generator: OpaqueIdGenerator | None = None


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

    @property
    def asset_store(self) -> AssetStore:
        return self._components.asset_store

    @property
    def caption_template_store(self) -> CaptionTemplateStore:
        return self._components.caption_template_store


    def create_caption_template(
        self,
        *,
        owner_id: str,
        display_name: str,
        platform_label: str,
        caption_style_prompt: str,
        display_label: str,
    ) -> CaptionStyleTemplate:
        timestamp = _utc_timestamp()
        template = CaptionStyleTemplate(
            template_id=CaptionTemplateId(generated_id(self._components.id_generator, "caption_template_id")),
            owner_id=owner_id.strip(),
            display_name=display_name.strip(),
            platform_label=platform_label.strip(),
            caption_style_prompt=caption_style_prompt.strip(),
            display_label=display_label.strip(),
            created_at=timestamp,
            updated_at=timestamp,
        )
        return self._components.caption_template_store.create(template)

    def list_caption_templates(self, owner_id: str) -> tuple[CaptionStyleTemplate, ...]:
        return self._components.caption_template_store.list(owner_id)

    def get_caption_template(self, owner_id: str, template_id: CaptionTemplateId) -> CaptionStyleTemplate:
        return self._components.caption_template_store.get(owner_id, template_id)

    def update_caption_template(
        self,
        *,
        owner_id: str,
        template_id: CaptionTemplateId,
        display_name: str,
        platform_label: str,
        caption_style_prompt: str,
        display_label: str,
    ) -> CaptionStyleTemplate:
        current = self._components.caption_template_store.get(owner_id, template_id)
        updated = CaptionStyleTemplate(
            template_id=current.template_id,
            owner_id=current.owner_id,
            display_name=display_name.strip(),
            platform_label=platform_label.strip(),
            caption_style_prompt=caption_style_prompt.strip(),
            display_label=display_label.strip(),
            created_at=current.created_at,
            updated_at=_utc_timestamp(),
        )
        return self._components.caption_template_store.update(updated)

    def delete_caption_template(self, owner_id: str, template_id: CaptionTemplateId) -> None:
        self._components.caption_template_store.delete(owner_id, template_id)

    def create(self, request: ClipJobCreateRequest) -> ClipJob:
        job = self._new_job(request)
        self._components.job_store.save(job)
        return job

    def run(self, request: ClipJobCreateRequest) -> ClipJob:
        job = self.create(request)
        while job.state not in (ClipJobState.DELIVERED, ClipJobState.FAILED):
            job = self.advance(
                job.job_id,
                platform_ids=request.platform_ids,
                caption_template_ids=request.caption_template_ids,
            )
        return job

    def advance(
        self,
        job_id: ClipJobId,
        *,
        platform_ids: tuple[PlatformId, ...] = (),
        caption_template_ids: tuple[CaptionTemplateId, ...] = (),
    ) -> ClipJob:
        job = self._components.job_store.get(job_id)
        if job.state is ClipJobState.DELIVERED:
            return job
        if job.state is ClipJobState.FAILED:
            job = job.reopen_after_failure()
            self._components.job_store.save(job)
        job = self._with_caption_template_selection(job, caption_template_ids)
        try:
            if job.state is ClipJobState.CREATED:
                job = job.transition(ClipJobState.VIDEO_INGESTED)
            elif job.state is ClipJobState.VIDEO_INGESTED:
                audio_result = self._components.media_processor.extract_audio(
                    AudioExtractionRequest(job_id=job.job_id, owner_id=job.owner_id, source=job.source)
                )
                job = job.transition(ClipJobState.AUDIO_EXTRACTED, audio_batches=audio_result.batches)
            elif job.state is ClipJobState.AUDIO_EXTRACTED:
                transcription_result = self._components.transcriber.transcribe(
                    TranscriptionRequest(job_id=job.job_id, audio_batches=job.audio_batches)
                )
                job = job.transition(
                    ClipJobState.TRANSCRIBED,
                    transcript_segments=transcription_result.segments,
                )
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
                job = self._render_original_clips(job)
            elif job.state is ClipJobState.CLIPS_RENDERED:
                self._require_rendered_clips_for_highlights(job)
                job = job.transition(ClipJobState.NARRATION_ATTACHED)
            elif job.state is ClipJobState.NARRATION_ATTACHED:
                selected_templates = self._refresh_selected_caption_templates(job)
                if selected_templates != job.selected_caption_templates:
                    job = replace(job, selected_caption_templates=selected_templates)
                text_result = self._components.text_generator.generate(
                    TextGenerationRequest(
                        job_id=job.job_id,
                        source=job.source,
                        transcript_segments=job.transcript_segments,
                        highlights=job.highlights,
                        platform_configs=() if selected_templates else self._platform_configs_for_ids(platform_ids),
                        caption_templates=selected_templates,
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
            failed_job = job.fail(str(exc) or exc.__class__.__name__)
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

    def _with_caption_template_selection(
        self,
        job: ClipJob,
        caption_template_ids: tuple[CaptionTemplateId, ...],
    ) -> ClipJob:
        if not caption_template_ids:
            return job
        current_ids = tuple(template.template_id for template in job.selected_caption_templates)
        if current_ids == caption_template_ids:
            return job
        if job.state in (ClipJobState.TEXT_OUTPUTS_GENERATED, ClipJobState.DELIVERED):
            raise ValueError("caption_template_ids cannot change after text generation")
        selected = self._resolve_caption_templates(job.owner_id, caption_template_ids)
        updated = replace(job, selected_caption_templates=selected)
        self._components.job_store.save(updated)
        return updated

    def _refresh_selected_caption_templates(self, job: ClipJob) -> tuple[CaptionStyleTemplate, ...]:
        selected_ids = tuple(template.template_id for template in job.selected_caption_templates)
        if not selected_ids:
            return ()
        return self._resolve_caption_templates(job.owner_id, selected_ids)

    def _resolve_caption_templates(
        self,
        owner_id: str,
        caption_template_ids: tuple[CaptionTemplateId, ...],
    ) -> tuple[CaptionStyleTemplate, ...]:
        if not caption_template_ids:
            return ()
        seen: set[str] = set()
        templates: list[CaptionStyleTemplate] = []
        for template_id in caption_template_ids:
            if template_id.value in seen:
                raise ValueError("caption_template_ids must not contain duplicates")
            seen.add(template_id.value)
            try:
                templates.append(self._components.caption_template_store.get(owner_id, template_id))
            except KeyError as exc:
                raise ValueError("caption_template_id is not available for this owner") from exc
        return tuple(templates)


    def _render_original_clips(self, job: ClipJob) -> ClipJob:
        if not job.highlights:
            return job.transition(ClipJobState.CLIPS_RENDERED, rendered_clips=())

        def render_original_clip(highlight: HighlightRange) -> RenderedClipAsset:
            return self._components.media_processor.render_clip(
                ClipRenderRequest(
                    job_id=job.job_id,
                    owner_id=job.owner_id,
                    source=job.source,
                    highlight=highlight,
                )
            )

        worker_count = min(_CLIP_ASSET_WORKER_LIMIT, len(job.highlights))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            clips = tuple(executor.map(render_original_clip, job.highlights))
        return job.transition(ClipJobState.CLIPS_RENDERED, rendered_clips=clips)

    @staticmethod
    def _require_rendered_clips_for_highlights(job: ClipJob) -> None:
        expected_highlight_ids = tuple(highlight.highlight_id for highlight in job.highlights)
        rendered_highlight_ids = tuple(clip.highlight_id for clip in job.rendered_clips)
        if rendered_highlight_ids != expected_highlight_ids:
            raise ValueError("clips_rendered checkpoint does not contain one rendered clip per selected highlight")

    def _new_job(self, request: ClipJobCreateRequest) -> ClipJob:
        source_id = MediaSourceId(
            request.upload_session_id.strip()
            if request.upload_session_id is not None
            else generated_id(self._components.id_generator, "source_id")
        )
        source = MediaSource(
            source_id=source_id,
            original_uri=request.source_uri,
            filename=safe_filename(request.filename),
            duration_ms=request.duration_ms,
            content_type=request.content_type,
        )
        job_id = ClipJobId(generated_id(self._components.id_generator, "job_id"))
        selected_templates = self._resolve_caption_templates(request.owner_id, request.caption_template_ids)
        return ClipJob(
            job_id=job_id,
            owner_id=request.owner_id,
            source=source,
            selected_caption_templates=selected_templates,
        )


def build_pipeline(components: PipelineComponents) -> ClipPipeline:
    return ClipPipeline(components)


def build_local_pipeline(
    platform_registry: PlatformRegistry | None = None,
    *,
    id_generator: OpaqueIdGenerator | None = None,
) -> ClipPipeline:
    asset_store = LocalAssetStore()
    return _build_deterministic_pipeline(
        job_store=LocalJobStateStore(),
        caption_template_store=LocalCaptionTemplateStore(),
        asset_store=asset_store,
        platform_registry=platform_registry,
        id_generator=id_generator,
    )


def build_runtime_pipeline(
    settings: RuntimeSettings | None = None,
    *,
    firestore_client: object | None = None,
    storage_bucket: object | None = None,
    openai_client: object | None = None,
    ffmpeg_runner: Callable[[tuple[str, ...]], None] | None = None,
    ffmpeg_probe_runner: Callable[[tuple[str, ...]], str] | None = None,
    ffmpeg_executable: str | None = None,
    platform_registry: PlatformRegistry | None = None,
    id_generator: OpaqueIdGenerator | None = None,
) -> ClipPipeline:
    runtime_settings = settings or RuntimeSettings.from_env()
    if runtime_settings.grand_wizard_env == "local":
        return build_local_pipeline(platform_registry=platform_registry, id_generator=id_generator)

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
            caption_template_store=FirebaseCaptionTemplateStore(firestore_client, decode_caption_template),
            asset_store=asset_store,
            media_processor=FfmpegMediaProcessor(
                asset_store,
                source_loader,
                temp_dir=temp_dir,
                ffmpeg_executable=ffmpeg_executable or _ffmpeg_executable(),
                runner=ffmpeg_runner,
                probe_runner=ffmpeg_probe_runner,
            ),
            transcriber=OpenAIWhisperTranscriptionService(
                actual_openai_client,
                audio_batch_asset_loader(asset_store),
                model=runtime_settings.openai_transcription_model,
            ),
            highlight_selector=OpenAIResponsesHighlightSelector(
                actual_openai_client,
                model=runtime_settings.openai_text_model,
            ),
            text_generator=OpenAIResponsesTextGenerationService(
                actual_openai_client,
                asset_store,
                model=runtime_settings.openai_text_model,
            ),
            delivery=LocalDeliveryService(),
            platform_registry=platform_registry or default_platform_registry(),
            id_generator=id_generator,
        )
    )


def runtime_pipeline_factory(
    settings: RuntimeSettings | None = None,
    *,
    firestore_client_factory: Callable[[], object] | None = None,
    storage_bucket_factory: Callable[[str], object] | None = None,
    platform_registry: PlatformRegistry | None = None,
    id_generator: OpaqueIdGenerator | None = None,
) -> Callable[[], ClipPipeline]:
    runtime_settings = settings or RuntimeSettings.from_env()
    if runtime_settings.grand_wizard_env == "local":
        pipeline = build_local_pipeline(platform_registry=platform_registry, id_generator=id_generator)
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
            id_generator=id_generator,
        )

    return make_pipeline

def build_upload_session_creator(
    settings: RuntimeSettings | None = None,
    *,
    storage_bucket: object | None = None,
    id_generator: OpaqueIdGenerator | None = None,
) -> RawVideoUploadSessionCreator:
    runtime_settings = settings or RuntimeSettings.from_env()
    if runtime_settings.grand_wizard_env == "local":
        return LocalRawVideoUploadSessionCreator(id_generator)

    _validate_production_base_settings(runtime_settings)
    if storage_bucket is None:
        raise RuntimeConfigurationError("Firebase Storage bucket is required for upload sessions in production")
    return FirebaseRawVideoUploadSessionCreator(storage_bucket, id_generator)


def upload_session_creator_factory(
    settings: RuntimeSettings | None = None,
    *,
    storage_bucket_factory: Callable[[str], object] | None = None,
    id_generator: OpaqueIdGenerator | None = None,
) -> Callable[[], RawVideoUploadSessionCreator]:
    runtime_settings = settings or RuntimeSettings.from_env()
    if runtime_settings.grand_wizard_env == "local":
        creator = LocalRawVideoUploadSessionCreator(id_generator)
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
        return build_upload_session_creator(runtime_settings, storage_bucket=storage_bucket, id_generator=id_generator)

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
    caption_template_store: CaptionTemplateStore,
    asset_store: AssetStore,
    platform_registry: PlatformRegistry | None,
    id_generator: OpaqueIdGenerator | None,
) -> ClipPipeline:
    return build_pipeline(
        PipelineComponents(
            job_store=job_store,
            caption_template_store=caption_template_store,
            asset_store=asset_store,
            media_processor=DeterministicMediaProcessor(asset_store),
            transcriber=DeterministicTranscriptionService(),
            highlight_selector=DeterministicHighlightSelector(),
            text_generator=DeterministicTextGenerationService(asset_store),
            delivery=LocalDeliveryService(),
            platform_registry=platform_registry or default_platform_registry(),
            id_generator=id_generator,
        )
    )


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
