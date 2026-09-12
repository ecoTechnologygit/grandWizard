from __future__ import annotations

import os
import shutil
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from datetime import datetime, timezone
from dataclasses import dataclass, field, replace
from time import perf_counter
from typing import Callable

from .adapters import (
    DeterministicHighlightSelector,
    DeterministicMediaProcessor,
    DeterministicTextGenerationService,
    DeterministicTranscriptionService,
    FirebaseAssetStore,
    FirebaseAccountPackageStore,
    FirebaseCaptionTemplateStore,
    FirebaseJobStateStore,
    FirebaseRawVideoUploadSessionCreator,
    FirebaseStorageMediaSourceLoader,
    FfmpegMediaProcessor,
    LocalAccountPackageStore,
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
from .domain import (
    AccountPackage, AccountPackageId, CaptionStyleTemplate, CaptionTemplateId,
    ClipJob, ClipJobId, ClipJobState, DEFAULT_ACCOUNT_ID, HighlightId,
    MediaSource, MediaSourceId, PlatformId, PublishingPreset,
    RenderedClipAsset, StageTiming, WORKFLOW_STATES,
)
from .identifiers import OpaqueIdGenerator, generated_id
from .platforms import PlatformRegistry, default_platform_registry
from .presets import (
    FirebasePublishingPresetStore, LocalPublishingPresetStore,
    default_publishing_presets, get_video_style,
)
from .ports import (
    AssetStore,
    AccountPackageStore,
    CaptionTemplateStore,
    AudioExtractionRequest,
    ClipJobCreateRequest,
    ClipRenderRequest,
    DeliveryService,
    HighlightSelectionRequest,
    HighlightSelector,
    JobStateStore,
    MediaProcessor,
    PublishingPresetStore,
    TextGenerationRequest,
    TextGenerationService,
    TextGenerationResult,
    TranscriptionRequest,
    TranscriptionService,
    RawVideoUploadSessionCreator,
)
from .serialization import decode_account_package, decode_caption_template, decode_clip_job
from .settings import RuntimeSettings


def _emit_stage_log(message: str) -> None:
    if os.environ.get("GRAND_WIZARD_ENV") == "production":
        print(message, flush=True)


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
    account_store: AccountPackageStore = field(default_factory=LocalAccountPackageStore)
    publishing_preset_store: PublishingPresetStore = field(default_factory=LocalPublishingPresetStore)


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

_CLIP_ASSET_WORKER_LIMIT = 4


class ClipPipeline:
    def __init__(self, components: PipelineComponents) -> None:
        self._components = components
        self._advance_locks: dict[ClipJobId, Lock] = {}
        self._advance_locks_guard = Lock()

    @property
    def job_store(self) -> JobStateStore:
        return self._components.job_store

    @property
    def asset_store(self) -> AssetStore:
        return self._components.asset_store

    @property
    def caption_template_store(self) -> CaptionTemplateStore:
        return self._components.caption_template_store



    @property
    def account_store(self) -> AccountPackageStore:
        return self._components.account_store

    def create_account_package(self, *, owner_id: str, display_name: str, niche: str = "") -> AccountPackage:
        timestamp = _utc_timestamp()
        account = AccountPackage(
            account_id=AccountPackageId(generated_id(self._components.id_generator, "account_id")),
            owner_id=owner_id.strip(),
            display_name=display_name.strip(),
            niche=niche.strip(),
            created_at=timestamp,
            updated_at=timestamp,
        )
        return self._components.account_store.create(account)

    def list_account_packages(self, owner_id: str) -> tuple[AccountPackage, ...]:
        default = self._default_account_package(owner_id)
        accounts = self._components.account_store.list(owner_id)
        visible = tuple(account for account in accounts if account.account_id.value != DEFAULT_ACCOUNT_ID)
        return (default, *visible)

    def get_account_package(self, owner_id: str, account_id: str) -> AccountPackage:
        if account_id.strip() == DEFAULT_ACCOUNT_ID:
            return self._default_account_package(owner_id)
        return self._components.account_store.get(owner_id, account_id)

    def _default_account_package(self, owner_id: str) -> AccountPackage:
        return AccountPackage(
            account_id=AccountPackageId(DEFAULT_ACCOUNT_ID),
            owner_id=owner_id.strip(),
            display_name="Default account",
            niche="Legacy/default workspace",
        )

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

    def list_publishing_presets(self, owner_id: str) -> tuple[PublishingPreset, ...]:
        return (*default_publishing_presets(owner_id), *self._components.publishing_preset_store.list(owner_id))

    def get_publishing_preset(self, owner_id: str, preset_id: str) -> PublishingPreset:
        for preset in default_publishing_presets(owner_id):
            if preset.preset_id == preset_id:
                return preset
        return self._components.publishing_preset_store.get(owner_id, preset_id)

    def create_publishing_preset(
        self,
        *,
        owner_id: str,
        display_name: str,
        platform_id: str,
        video_style_id: str,
        subtitle_style: str,
        caption_style_prompt: str = "",
        max_caption_chars: int = 400,
        caption_template_id: CaptionTemplateId | None = None,
    ) -> PublishingPreset:
        timestamp = _utc_timestamp()
        preset = PublishingPreset(
            preset_id=generated_id(self._components.id_generator, "publishing_preset_id"),
            owner_id=owner_id.strip(),
            display_name=display_name.strip(),
            platform_id=PlatformId(platform_id),
            video_style=get_video_style(video_style_id),
            subtitle_style=subtitle_style,
            caption_style_prompt=self._publishing_caption_prompt(owner_id, caption_style_prompt, caption_template_id),
            max_caption_chars=max_caption_chars,
            caption_template_id=caption_template_id,
            created_at=timestamp,
            updated_at=timestamp,
        )
        self._require_distinct_preset_name(preset)
        return self._components.publishing_preset_store.create(preset)

    def update_publishing_preset(
        self,
        *,
        owner_id: str,
        preset_id: str,
        display_name: str,
        platform_id: str,
        video_style_id: str,
        subtitle_style: str,
        caption_style_prompt: str = "",
        max_caption_chars: int = 400,
        caption_template_id: CaptionTemplateId | None = None,
    ) -> PublishingPreset:
        current = self.get_publishing_preset(owner_id, preset_id)
        if current.is_builtin:
            raise ValueError("built-in publishing presets are read-only; save a custom copy")
        updated = replace(
            current,
            display_name=display_name.strip(),
            platform_id=PlatformId(platform_id),
            video_style=get_video_style(video_style_id),
            subtitle_style=subtitle_style,
            caption_style_prompt=self._publishing_caption_prompt(owner_id, caption_style_prompt, caption_template_id),
            max_caption_chars=max_caption_chars,
            caption_template_id=caption_template_id,
            updated_at=_utc_timestamp(),
        )
        self._require_distinct_preset_name(updated)
        return self._components.publishing_preset_store.update(updated)

    def delete_publishing_preset(self, owner_id: str, preset_id: str) -> None:
        preset = self.get_publishing_preset(owner_id, preset_id)
        if preset.is_builtin:
            raise ValueError("built-in publishing presets cannot be deleted")
        self._components.publishing_preset_store.delete(owner_id, preset_id)

    def _require_distinct_preset_name(self, preset: PublishingPreset) -> None:
        name_key = " ".join(preset.display_name.casefold().split())
        for existing in self.list_publishing_presets(preset.owner_id):
            if existing.preset_id != preset.preset_id and " ".join(existing.display_name.casefold().split()) == name_key:
                raise ValueError("publishing preset display_name already exists")

    def _publishing_caption_prompt(
        self, owner_id: str, prompt: str, template_id: CaptionTemplateId | None,
    ) -> str:
        if template_id is None:
            return prompt.strip()
        try:
            return self._components.caption_template_store.get(owner_id, template_id).caption_style_prompt
        except KeyError as exc:
            raise ValueError("linked caption_template_id is not available for this owner") from exc

    def _resolve_publishing_presets(self, owner_id: str, preset_ids: tuple[str, ...]) -> tuple[PublishingPreset, ...]:
        snapshots = []
        for preset_id in preset_ids:
            try:
                preset = self.get_publishing_preset(owner_id, preset_id)
            except KeyError as exc:
                raise ValueError("publishing_preset_id is not available for this owner") from exc
            snapshots.append(replace(
                preset,
                caption_style_prompt=self._publishing_caption_prompt(
                    owner_id, preset.caption_style_prompt, preset.caption_template_id,
                ),
            ))
        return tuple(snapshots)

    def create(self, request: ClipJobCreateRequest) -> ClipJob:
        self.get_account_package(request.owner_id, request.account_id)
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
                platform_config_selection=request.platform_config_selection,
            )
        return job

    def advance(
        self,
        job_id: ClipJobId,
        *,
        platform_ids: tuple[PlatformId, ...] = (),
        caption_template_ids: tuple[CaptionTemplateId, ...] = (),
        platform_config_selection: str | None = None,
    ) -> ClipJob:
        with self._lock_for_job(job_id):
            return self._advance_locked(
                job_id,
                platform_ids=platform_ids,
                caption_template_ids=caption_template_ids,
                platform_config_selection=platform_config_selection,
            )

    def advance_until_terminal(
        self,
        job_id: ClipJobId,
        *,
        platform_ids: tuple[PlatformId, ...] = (),
        caption_template_ids: tuple[CaptionTemplateId, ...] = (),
        platform_config_selection: str | None = None,
    ) -> ClipJob:
        with self._lock_for_job(job_id):
            job = self._components.job_store.get(job_id)
            for _ in range(len(WORKFLOW_STATES) + 1):
                if job.state in (ClipJobState.DELIVERED, ClipJobState.FAILED):
                    return job
                previous_state = job.state
                job = self._advance_locked(
                    job_id,
                    platform_ids=platform_ids,
                    caption_template_ids=caption_template_ids,
                    platform_config_selection=platform_config_selection,
                )
                if job.state is previous_state:
                    return job
            raise RuntimeError("job did not reach a terminal or blocked state")

    def _lock_for_job(self, job_id: ClipJobId) -> Lock:
        with self._advance_locks_guard:
            lock = self._advance_locks.get(job_id)
            if lock is None:
                lock = Lock()
                self._advance_locks[job_id] = lock
            return lock

    def _advance_locked(
        self,
        job_id: ClipJobId,
        *,
        platform_ids: tuple[PlatformId, ...] = (),
        caption_template_ids: tuple[CaptionTemplateId, ...] = (),
        platform_config_selection: str | None = None,
    ) -> ClipJob:
        if platform_config_selection not in (None, "default"):
            raise ValueError("platform_config_selection must be default when provided")
        job = self._components.job_store.get(job_id)
        if job.selected_publishing_presets and (caption_template_ids or platform_ids or platform_config_selection is not None):
            raise ValueError("publishing preset jobs cannot change independent caption or platform selections")
        if job.state is ClipJobState.DELIVERED:
            return job
        if job.state is ClipJobState.FAILED:
            job = job.reopen_after_failure()
            self._components.job_store.save(job)
        stage = job.state
        started_at = _utc_timestamp()
        started = perf_counter()
        _emit_stage_log(f"advance stage started job_id={job.job_id.value} stage={stage.value} account_id={job.account_id}")
        job = self._with_caption_template_selection(job, caption_template_ids)
        try:
            if job.state is ClipJobState.CREATED:
                job = job.transition(ClipJobState.VIDEO_INGESTED)
            elif job.state is ClipJobState.VIDEO_INGESTED:
                audio_result = self._components.media_processor.extract_audio(
                    AudioExtractionRequest(job_id=job.job_id, owner_id=job.owner_id, source=job.source, account_id=job.account_id)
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
                job = self._select_highlights(job)
            elif job.state is ClipJobState.HIGHLIGHTS_SELECTED:
                job = self._render_clips(job)
            elif job.state is ClipJobState.CLIPS_RENDERED:
                self._require_rendered_clips_for_highlights(job)
                job = job.transition(ClipJobState.NARRATION_ATTACHED)
            elif job.state is ClipJobState.NARRATION_ATTACHED:
                selected_templates = job.selected_caption_templates
                text_result = self._components.text_generator.generate(
                    TextGenerationRequest(
                        job_id=job.job_id,
                        source=job.source,
                        transcript_segments=job.transcript_segments,
                        highlights=job.highlights,
                        platform_configs=() if selected_templates or job.selected_publishing_presets else self._platform_configs_for_ids(platform_ids, platform_config_selection),
                        caption_templates=selected_templates,
                        publishing_presets=job.selected_publishing_presets,
                    )
                )
                self._require_paired_text_outputs(job, text_result)
                job = job.transition(
                    ClipJobState.TEXT_OUTPUTS_GENERATED,
                    full_text_output=text_result.full_text_output,
                    highlight_text_outputs=text_result.highlight_text_outputs,
                )
            elif job.state is ClipJobState.TEXT_OUTPUTS_GENERATED:
                delivery = self._components.delivery.deliver(job)
                job = job.transition(ClipJobState.DELIVERED, delivery=delivery)
            if job.state is not stage:
                job = self._with_stage_timing(job, stage, started_at, started, "succeeded")
            self._components.job_store.save(job)
            _emit_stage_log(
                f"advance stage completed job_id={job.job_id.value} stage={stage.value} "
                f"next_state={job.state.value} duration_ms={round((perf_counter() - started) * 1000)}"
            )
            return job
        except Exception as exc:
            error = str(exc) or exc.__class__.__name__
            failed_job = job.fail(error)
            failed_job = self._with_stage_timing(failed_job, stage, started_at, started, "failed", error)
            self._components.job_store.save(failed_job)
            _emit_stage_log(
                f"advance stage failed job_id={job.job_id.value} stage={stage.value} "
                f"duration_ms={round((perf_counter() - started) * 1000)} error={error}"
            )
            raise

    def _with_stage_timing(
        self,
        job: ClipJob,
        stage: ClipJobState,
        started_at: str,
        started: float,
        status: str,
        error: str | None = None,
    ) -> ClipJob:
        duration_ms = max(0, round((perf_counter() - started) * 1000))
        timing = StageTiming(
            stage=stage,
            started_at=started_at,
            completed_at=_utc_timestamp(),
            duration_ms=duration_ms,
            status=status,
            error=error,
        )
        return replace(job, stage_timings=(*job.stage_timings, timing))

    def _platform_configs_for_ids(self, platform_ids: tuple[PlatformId, ...], platform_config_selection: str | None = None):
        if not platform_ids and platform_config_selection != "default":
            return ()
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


    def _select_highlights(self, job: ClipJob) -> ClipJob:
        if not job.selected_publishing_presets:
            result = self._components.highlight_selector.select(HighlightSelectionRequest(
                job_id=job.job_id, source=job.source, transcript_segments=job.transcript_segments,
            ))
            if not result.highlights:
                raise ValueError("No self-contained clips with a complete payoff passed editorial review. Try a source with a full explanation, answer, or story.")
            return job.transition(ClipJobState.HIGHLIGHTS_SELECTED, highlights=result.highlights)

        def select_for_preset(preset: PublishingPreset):
            result = self._components.highlight_selector.select(HighlightSelectionRequest(
                job_id=job.job_id,
                source=job.source,
                transcript_segments=job.transcript_segments,
                publishing_preset=preset,
            ))
            return tuple(replace(
                highlight,
                highlight_id=HighlightId(f"{preset.preset_id}--{highlight.highlight_id.value}"),
                publishing_preset_id=preset.preset_id,
            ) for highlight in result.highlights)

        with ThreadPoolExecutor(max_workers=min(_CLIP_ASSET_WORKER_LIMIT, len(job.selected_publishing_presets))) as executor:
            highlights = tuple(
                highlight
                for group in executor.map(select_for_preset, job.selected_publishing_presets)
                for highlight in group
            )
        if not highlights:
            raise ValueError("No self-contained clips with a complete payoff passed editorial review. Try a source with a full explanation, answer, or story.")
        if len({highlight.highlight_id for highlight in highlights}) != len(highlights):
            raise ValueError("highlight selection returned duplicate variant identities")
        return job.transition(ClipJobState.HIGHLIGHTS_SELECTED, highlights=highlights)

    @staticmethod
    def _require_paired_text_outputs(job: ClipJob, result: TextGenerationResult) -> None:
        if not job.selected_publishing_presets:
            return
        expected = {highlight.highlight_id: highlight for highlight in job.highlights}
        outputs = {output.highlight_id: output for output in result.highlight_text_outputs}
        if len(outputs) != len(result.highlight_text_outputs) or outputs.keys() != expected.keys():
            raise ValueError("caption generation must return one output per rendered variant")
        presets = {preset.preset_id: preset for preset in job.selected_publishing_presets}
        for highlight_id, output in outputs.items():
            preset = presets[expected[highlight_id].publishing_preset_id]
            if set(output.by_platform) != {preset.platform_id} or output.by_caption_template:
                raise ValueError("caption generation must match each variant's publishing preset")

    def _render_clips(self, job: ClipJob) -> ClipJob:
        if not job.highlights:
            return job.transition(ClipJobState.CLIPS_RENDERED, rendered_clips=())

        rendered_by_id = {clip.highlight_id: clip for clip in job.rendered_clips}
        missing_highlights = tuple(highlight for highlight in job.highlights if highlight.highlight_id not in rendered_by_id)
        presets = {preset.preset_id: preset for preset in job.selected_publishing_presets}
        if missing_highlights:
            def render_highlight(highlight):
                render_started = perf_counter()
                _emit_stage_log(
                    f"render clip started job_id={job.job_id.value} highlight_id={highlight.highlight_id.value} "
                    f"remaining={len(missing_highlights)} rendered={len(rendered_by_id)} total={len(job.highlights)} "
                    f"start_ms={highlight.source_range.start_ms} end_ms={highlight.source_range.end_ms} "
                    f"duration_ms={highlight.source_range.duration_ms}"
                )
                clip = self._components.media_processor.render_clip(
                    ClipRenderRequest(
                        job_id=job.job_id,
                        owner_id=job.owner_id,
                        source=job.source,
                        highlight=highlight,
                        account_id=job.account_id,
                        publishing_preset=presets.get(highlight.publishing_preset_id),
                        transcript_segments=job.transcript_segments,
                    )
                )
                _emit_stage_log(
                    f"render clip completed job_id={job.job_id.value} highlight_id={highlight.highlight_id.value} "
                    f"duration_ms={round((perf_counter() - render_started) * 1000)}"
                )
                return clip

            worker_count = min(_CLIP_ASSET_WORKER_LIMIT, len(missing_highlights))
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                for clip in executor.map(render_highlight, missing_highlights):
                    rendered_by_id[clip.highlight_id] = clip

        rendered_clips = tuple(rendered_by_id[highlight.highlight_id] for highlight in job.highlights if highlight.highlight_id in rendered_by_id)
        job = replace(job, rendered_clips=rendered_clips)
        if len(rendered_clips) < len(job.highlights):
            return job
        return job.transition(ClipJobState.CLIPS_RENDERED, rendered_clips=rendered_clips)

    @staticmethod
    def _require_rendered_clips_for_highlights(job: ClipJob) -> None:
        expected_highlight_ids = tuple(highlight.highlight_id for highlight in job.highlights)
        rendered_highlight_ids = tuple(clip.highlight_id for clip in job.rendered_clips)
        if rendered_highlight_ids != expected_highlight_ids:
            raise ValueError("clips_rendered checkpoint does not contain one rendered clip per selected highlight")
        if any(
            clip.publishing_preset_id != highlight.publishing_preset_id
            for clip, highlight in zip(job.rendered_clips, job.highlights, strict=True)
        ):
            raise ValueError("rendered clip does not match its highlight publishing preset")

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
            account_id=request.account_id.strip(),
            selected_publishing_presets=self._resolve_publishing_presets(request.owner_id, request.publishing_preset_ids),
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
        account_store=LocalAccountPackageStore(),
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
    selected_ffmpeg_executable = ffmpeg_executable or _ffmpeg_executable()
    if ffmpeg_runner is None and not _executable_available(selected_ffmpeg_executable):
        raise RuntimeConfigurationError(f"ffmpeg executable is not available: {selected_ffmpeg_executable}")
    if ffmpeg_probe_runner is None and not _executable_available(selected_ffmpeg_executable):
        raise RuntimeConfigurationError(f"ffmpeg probe executable is not available: {selected_ffmpeg_executable}")
    source_loader = FirebaseStorageMediaSourceLoader(storage_bucket, runtime_settings.firebase_storage_bucket, temp_dir)
    return build_pipeline(
        PipelineComponents(
            job_store=FirebaseJobStateStore(firestore_client, decode_clip_job),
            account_store=FirebaseAccountPackageStore(firestore_client, decode_account_package),
            caption_template_store=FirebaseCaptionTemplateStore(firestore_client, decode_caption_template),
            publishing_preset_store=FirebasePublishingPresetStore(firestore_client),
            asset_store=asset_store,
            media_processor=FfmpegMediaProcessor(
                asset_store,
                source_loader,
                temp_dir=temp_dir,
                ffmpeg_executable=selected_ffmpeg_executable,
                runner=ffmpeg_runner,
                probe_runner=ffmpeg_probe_runner,
                clip_encoder_preset=runtime_settings.clip_encoder_preset,
                clip_max_edge_px=runtime_settings.clip_max_edge_px,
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
    cached_pipeline: ClipPipeline | None = None
    pipeline_lock = Lock()


    def make_pipeline() -> ClipPipeline:
        nonlocal cached_pipeline
        with pipeline_lock:
            if cached_pipeline is not None:
                return cached_pipeline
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
            cached_pipeline = build_runtime_pipeline(
                runtime_settings,
                firestore_client=firestore_client,
                storage_bucket=storage_bucket,
                platform_registry=platform_registry,
                id_generator=id_generator,
            )
            return cached_pipeline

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
    if not runtime_settings.firebase_admin_auth_configured:
        raise RuntimeConfigurationError("Firebase admin authentication must be configured in production")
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
        return OpenAI(api_key=api_key, max_retries=0)
    except Exception as exc:
        raise RuntimeConfigurationError(_OPENAI_CLIENT_CONSTRUCTION_ERROR) from exc


def _ffmpeg_executable() -> str:
    try:
        import imageio_ffmpeg
    except Exception:
        return "ffmpeg"
    return str(imageio_ffmpeg.get_ffmpeg_exe())


def _executable_available(executable: str) -> bool:
    return Path(executable).exists() or shutil.which(executable) is not None


def sample_video_request() -> ClipJobCreateRequest:
    return ClipJobCreateRequest(
        owner_id="owner-local",
        source_uri="file://local-dev/sample-footage.mp4",
        platform_config_selection="default",
        filename="sample-footage.mp4",
        duration_ms=600_000,
    )


def _build_deterministic_pipeline(
    *,
    job_store: JobStateStore,
    account_store: AccountPackageStore,
    caption_template_store: CaptionTemplateStore,
    asset_store: AssetStore,
    platform_registry: PlatformRegistry | None,
    id_generator: OpaqueIdGenerator | None,
) -> ClipPipeline:
    return build_pipeline(
        PipelineComponents(
            account_store=account_store,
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
