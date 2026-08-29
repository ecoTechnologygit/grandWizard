from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from typing import Any, Callable

from .domain import (
    AudioBatch,
    ClipJob,
    ClipJobId,
    DeliveryManifest,
    FullTextOutputArtifact,
    HighlightId,
    HighlightRange,
    HighlightTextOutputArtifact,
    MediaAssetId,
    PlatformHighlightText,
    RenderedClipAsset,
    TimestampRange,
    TranscriptSegment,
    TranscriptSegmentId,
)
from .ports import (
    AssetStore,
    AttachNarrationRequest,
    AudioExtractionRequest,
    AudioExtractionResult,
    ClipRenderRequest,
    HighlightSelectionRequest,
    HighlightSelectionResult,
    NarrationRequest,
    RawVideoUploadInstructions,
    RawVideoUploadSessionRequest,
    RawVideoUploadSessionResponse,
    NarrationResult,
    TextGenerationRequest,
    TextGenerationResult,
    TranscriptionRequest,
    TranscriptionResult,
    UploadSessionConfigurationError,
)
from .serialization import to_primitive


class LocalJobStateStore:
    def __init__(self) -> None:
        self._jobs: dict[ClipJobId, ClipJob] = {}

    def save(self, job: ClipJob) -> None:
        self._jobs[job.job_id] = job

    def get(self, job_id: ClipJobId) -> ClipJob:
        try:
            return self._jobs[job_id]
        except KeyError as exc:
            raise KeyError(f"unknown clip job {job_id.value}") from exc


class LocalAssetStore:
    def __init__(self) -> None:
        self._assets: dict[MediaAssetId, tuple[str, bytes]] = {}

    def put_bytes(self, asset_id: MediaAssetId, content_type: str, data: bytes) -> str:
        if not data:
            raise ValueError("asset data cannot be empty")
        self._assets[asset_id] = (content_type, bytes(data))
        return f"local://assets/{asset_id.value}"

    def get_bytes(self, asset_id: MediaAssetId) -> bytes:
        return self._assets[asset_id][1]


class FirebaseJobStateStore:
    """Firestore-shaped boundary; runtime must inject real clients and decoders."""

    def __init__(self, firestore_client: Any, decode_job: Callable[[dict[str, Any]], ClipJob]) -> None:
        self._firestore_client = firestore_client
        self._decode_job = decode_job

    def save(self, job: ClipJob) -> None:
        self._firestore_client.collection("clip_jobs").document(job.job_id.value).set(to_primitive(job))

    def get(self, job_id: ClipJobId) -> ClipJob:
        snapshot = self._firestore_client.collection("clip_jobs").document(job_id.value).get()
        data = snapshot.to_dict()
        if data is None:
            raise KeyError(f"unknown clip job {job_id.value}")
        return self._decode_job(data)


class FirebaseAssetStore:
    """Cloud Storage-shaped boundary for rendered clips and text artifacts."""

    def __init__(self, storage_bucket: Any, prefix: str = "grand-wizard") -> None:
        self._storage_bucket = storage_bucket
        self._prefix = prefix.strip("/")

    def put_bytes(self, asset_id: MediaAssetId, content_type: str, data: bytes) -> str:
        if not data:
            raise ValueError("asset data cannot be empty")
        blob = self._storage_bucket.blob(f"{self._prefix}/{asset_id.value}")
        blob.upload_from_file(BytesIO(data), content_type=content_type, rewind=True)
        return f"gs://{self._storage_bucket.name}/{blob.name}"

class LocalRawVideoUploadSessionCreator:
    """Deterministic upload-session adapter for local tests and development."""

    def create_upload_session(self, request: RawVideoUploadSessionRequest) -> RawVideoUploadSessionResponse:
        storage_path = raw_video_upload_path(request)
        source_uri = f"local://{storage_path}"
        return RawVideoUploadSessionResponse(
            owner_id=request.owner_id,
            filename=request.filename,
            content_type=request.content_type,
            byte_size=request.byte_size,
            duration_ms=request.duration_ms,
            source_uri=source_uri,
            upload=RawVideoUploadInstructions(
                mode="local-direct",
                method="PUT",
                url=source_uri,
                headers={"Content-Type": request.content_type},
                storage_path=storage_path,
            ),
        )


class FirebaseRawVideoUploadSessionCreator:
    """Creates Firebase Storage resumable upload sessions without receiving media bytes."""

    _CONFIGURATION_ERROR = "Firebase Storage upload sessions could not be created from production configuration"

    def __init__(self, storage_bucket: Any) -> None:
        self._storage_bucket = storage_bucket

    def create_upload_session(self, request: RawVideoUploadSessionRequest) -> RawVideoUploadSessionResponse:
        storage_path = raw_video_upload_path(request)
        bucket_name = str(getattr(self._storage_bucket, "name", "")).strip()
        if not bucket_name:
            raise UploadSessionConfigurationError("Firebase Storage bucket name is required for upload sessions")
        try:
            blob = self._storage_bucket.blob(storage_path)
            create_session = getattr(blob, "create_resumable_upload_session", None)
            if not callable(create_session):
                raise UploadSessionConfigurationError(
                    "Firebase Storage bucket does not support resumable upload sessions"
                )
            session_kwargs: dict[str, object] = {"content_type": request.content_type, "size": request.byte_size}
            if request.browser_origin is not None:
                session_kwargs["origin"] = request.browser_origin
            try:
                upload_url = create_session(**session_kwargs)
            except TypeError:
                fallback_kwargs: dict[str, object] = {"content_type": request.content_type}
                if request.browser_origin is not None:
                    fallback_kwargs["origin"] = request.browser_origin
                upload_url = create_session(**fallback_kwargs)
        except UploadSessionConfigurationError:
            raise
        except Exception as exc:
            raise UploadSessionConfigurationError(self._CONFIGURATION_ERROR) from exc
        return RawVideoUploadSessionResponse(
            owner_id=request.owner_id,
            filename=request.filename,
            content_type=request.content_type,
            byte_size=request.byte_size,
            duration_ms=request.duration_ms,
            source_uri=f"gs://{bucket_name}/{storage_path}",
            upload=RawVideoUploadInstructions(
                mode="firebase-resumable",
                method="PUT",
                url=str(upload_url),
                headers={"Content-Type": request.content_type},
                storage_path=storage_path,
            ),
        )


def raw_video_upload_path(request: RawVideoUploadSessionRequest) -> str:
    owner_segment = _safe_path_segment(request.owner_id, "owner")
    filename = _safe_filename(request.filename)
    size_token = request.byte_size if request.byte_size is not None else "unknown-size"
    duration_token = request.duration_ms if request.duration_ms is not None else "unknown-duration"
    session_segment = _safe_path_segment(
        f"{request.owner_id}-{request.filename}-{size_token}-{duration_token}",
        "raw-video",
    )
    return f"uploads/{owner_segment}/{session_segment}/{filename}"


def _safe_filename(filename: str) -> str:
    leaf = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if leaf in ("", ".", ".."):
        return "video-upload"
    cleaned = []
    previous_dash = False
    for char in leaf:
        if char.isalnum() or char in ("-", "_", "."):
            cleaned.append(char)
            previous_dash = False
        elif not previous_dash:
            cleaned.append("-")
            previous_dash = True
    safe = "".join(cleaned).strip(".-")
    return safe or "video-upload"


def _safe_path_segment(value: str, fallback: str) -> str:
    cleaned = []
    previous_dash = False
    for char in value.lower():
        if char.isalnum() or char == "_":
            cleaned.append(char)
            previous_dash = False
        elif not previous_dash:
            cleaned.append("-")
            previous_dash = True
    return "".join(cleaned).strip("-_") or fallback


class OpenAIWhisperTranscriptionService:
    """Whisper-compatible boundary; local runtime never constructs this adapter."""

    def __init__(self, openai_client: Any, audio_loader: Callable[[AudioBatch], bytes], model: str = "whisper-1") -> None:
        self._openai_client = openai_client
        self._audio_loader = audio_loader
        self._model = model

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        segments: list[TranscriptSegment] = []
        for batch_index, batch in enumerate(request.audio_batches):
            audio_bytes = self._audio_loader(batch)
            if not audio_bytes:
                raise ValueError(f"audio batch {batch.asset_id.value} is empty")
            response = self._openai_client.audio.transcriptions.create(
                model=self._model,
                file=(f"{batch.asset_id.value}.wav", audio_bytes),
                response_format="verbose_json",
                timestamp_granularities=["segment"],
            )
            for segment_index, item in enumerate(_field(response, "segments") or ()):
                start_ms = batch.source_range.start_ms + int(float(_field(item, "start")) * 1000)
                end_ms = batch.source_range.start_ms + int(float(_field(item, "end")) * 1000)
                source_range = TimestampRange(start_ms, end_ms)
                if not batch.source_range.contains(source_range):
                    raise ValueError("Whisper segment timestamp escaped its audio batch range")
                segments.append(
                    TranscriptSegment(
                        segment_id=TranscriptSegmentId(f"seg-{batch_index:02d}-{segment_index:02d}"),
                        source_range=source_range,
                        text=str(_field(item, "text")).strip(),
                        confidence=_confidence_from_logprob(_field(item, "avg_logprob")),
                    )
                )
        if not segments:
            raise ValueError("Whisper returned no timestamped transcript segments")
        return TranscriptionResult(tuple(segments))


class OpenAITtsNarrationService:
    """OpenAI TTS-compatible boundary; local runtime never constructs this adapter."""

    def __init__(
        self,
        openai_client: Any,
        asset_store: AssetStore,
        model: str = "tts-1",
        voice: str = "alloy",
    ) -> None:
        self._openai_client = openai_client
        self._asset_store = asset_store
        self._model = model
        self._voice = voice

    def synthesize(self, request: NarrationRequest) -> NarrationResult:
        speech = self._openai_client.audio.speech.create(
            model=self._model,
            voice=self._voice,
            input=request.script,
        )
        audio_bytes = speech.read() if hasattr(speech, "read") else bytes(speech)
        asset_id = MediaAssetId(f"{request.job_id.value}-{request.highlight.highlight_id.value}-tts")
        uri = self._asset_store.put_bytes(asset_id, "audio/mpeg", audio_bytes)
        return NarrationResult(
            asset_id=asset_id,
            uri=uri,
            source_range=request.highlight.source_range,
            script=request.script,
        )


def _field(value: Any, name: str) -> Any:
    if isinstance(value, dict):
        return value[name]
    return getattr(value, name)


def _confidence_from_logprob(avg_logprob: Any) -> float:
    if avg_logprob is None:
        return 1.0
    score = 1.0 + float(avg_logprob)
    return min(1.0, max(0.0, score))


class DeterministicMediaProcessor:
    def __init__(self, asset_store: AssetStore) -> None:
        self._asset_store = asset_store

    def extract_audio(self, request: AudioExtractionRequest) -> AudioExtractionResult:
        if request.batch_duration_ms <= 0:
            raise ValueError("batch_duration_ms must be positive")
        batches: list[AudioBatch] = []
        batch_index = 0
        for start_ms in range(0, request.source.duration_ms, request.batch_duration_ms):
            end_ms = min(start_ms + request.batch_duration_ms, request.source.duration_ms)
            asset_id = MediaAssetId(f"{request.job_id.value}-audio-{batch_index:02d}")
            payload = f"audio:{request.source.source_id.value}:{start_ms}:{end_ms}".encode()
            uri = self._asset_store.put_bytes(asset_id, "audio/wav", payload)
            batches.append(
                AudioBatch(
                    asset_id=asset_id,
                    source_range=TimestampRange(start_ms, end_ms),
                    uri=uri,
                    sample_rate_hz=48_000,
                )
            )
            batch_index += 1
        return AudioExtractionResult(tuple(batches))

    def render_clip(self, request: ClipRenderRequest) -> RenderedClipAsset:
        highlight = request.highlight
        asset_id = MediaAssetId(f"{request.job_id.value}-{highlight.highlight_id.value}-clip")
        payload = (
            f"clip:{request.source.source_id.value}:"
            f"{highlight.source_range.start_ms}:{highlight.source_range.end_ms}"
        ).encode()
        uri = self._asset_store.put_bytes(asset_id, "video/mp4", payload)
        return RenderedClipAsset(
            asset_id=asset_id,
            highlight_id=highlight.highlight_id,
            source_range=highlight.source_range,
            uri=uri,
            filename=f"{request.job_id.value}-{highlight.highlight_id.value}.mp4",
            content_type="video/mp4",
            byte_size=max(1, highlight.source_range.duration_ms * 12),
            video_codec="h264",
            audio_codec="aac",
        )

    def attach_narration(self, request: AttachNarrationRequest) -> RenderedClipAsset:
        asset_id = MediaAssetId(f"{request.clip.asset_id.value}-narrated")
        payload = f"narrated:{request.clip.asset_id.value}:{request.narration.asset_id.value}".encode()
        uri = self._asset_store.put_bytes(asset_id, request.clip.content_type, payload)
        return replace(
            request.clip,
            asset_id=asset_id,
            uri=uri,
            filename=request.clip.filename.replace(".mp4", "-narrated.mp4"),
            byte_size=request.clip.byte_size + len(request.narration.script.encode()),
            audio_codec="aac+narration",
            narration_asset_id=request.narration.asset_id,
        )


class DeterministicTranscriptionService:
    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        if not request.audio_batches:
            raise ValueError("audio batches are required for transcription")
        segments: list[TranscriptSegment] = []
        phrases = (
            "Opening context sets up the source footage.",
            "Milestone moment lands with a clear reaction and useful posting hook.",
            "Follow through explains why the moment matters for the audience.",
        )
        for index, batch in enumerate(request.audio_batches):
            segments.append(
                TranscriptSegment(
                    segment_id=TranscriptSegmentId(f"seg-{index:02d}"),
                    source_range=batch.source_range,
                    text=phrases[index % len(phrases)],
                    confidence=0.98,
                )
            )
        return TranscriptionResult(tuple(segments))


class DeterministicHighlightSelector:
    def select(self, request: HighlightSelectionRequest) -> HighlightSelectionResult:
        if not request.transcript_segments:
            raise ValueError("transcript segments are required for highlight selection")
        selected = next(
            (segment for segment in request.transcript_segments if "milestone" in segment.text.lower()),
            request.transcript_segments[0],
        )
        if not request.source.range.contains(selected.source_range):
            raise ValueError("selected highlight falls outside the source media")
        return HighlightSelectionResult(
            (
                HighlightRange(
                    highlight_id=HighlightId("highlight-01"),
                    source_range=selected.source_range,
                    title="Milestone reaction",
                    reason="The transcript marks this range as the strongest standalone posting hook.",
                    source_segment_ids=(selected.segment_id,),
                ),
            )
        )


class DeterministicNarrationService:
    def __init__(self, asset_store: AssetStore) -> None:
        self._asset_store = asset_store

    def synthesize(self, request: NarrationRequest) -> NarrationResult:
        if not request.script.strip():
            raise ValueError("narration script cannot be blank")
        asset_id = MediaAssetId(f"{request.job_id.value}-{request.highlight.highlight_id.value}-narration")
        uri = self._asset_store.put_bytes(asset_id, "audio/mpeg", request.script.encode())
        return NarrationResult(
            asset_id=asset_id,
            uri=uri,
            source_range=request.highlight.source_range,
            script=request.script,
        )


class DeterministicTextGenerationService:
    def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        if not request.platform_configs:
            raise ValueError("platform configs are required")
        transcript_text = " ".join(segment.text for segment in request.transcript_segments)
        full_output = FullTextOutputArtifact(
            asset_id=MediaAssetId(f"{request.job_id.value}-full-text"),
            uri=f"local://jobs/{request.job_id.value}/full-text.json",
            transcript_text=transcript_text,
            summary=f"{request.source.filename}: {len(request.highlights)} highlight selected from {len(request.transcript_segments)} transcript segments.",
            segment_count=len(request.transcript_segments),
        )
        highlight_outputs: list[HighlightTextOutputArtifact] = []
        for highlight in request.highlights:
            by_platform: dict[Any, PlatformHighlightText] = {}
            for config in request.platform_configs:
                caption = self._caption_for(config.prompt_description, highlight, config.max_caption_chars)
                by_platform[config.platform_id] = PlatformHighlightText(
                    platform_id=config.platform_id,
                    headline=highlight.title if config.headline_required else "",
                    caption=caption,
                    tags=self._tags_for(config.hashtag_style, config.platform_id.value),
                )
            highlight_outputs.append(
                HighlightTextOutputArtifact(highlight_id=highlight.highlight_id, by_platform=by_platform)
            )
        return TextGenerationResult(full_output, tuple(highlight_outputs))

    @staticmethod
    def _caption_for(prompt_description: str, highlight: HighlightRange, max_chars: int) -> str:
        caption = f"{highlight.title}: {highlight.reason} Prompt: {prompt_description}"
        if len(caption) <= max_chars:
            return caption
        return caption[: max_chars - 1].rstrip() + "…"

    @staticmethod
    def _tags_for(hashtag_style: str, platform_value: str) -> tuple[str, ...]:
        style_token = hashtag_style.split()[0].strip("-_").lower() or "clip"
        return ("#GrandWizard", f"#{platform_value.replace('_', '').title()}", f"#{style_token.title()}")


class LocalDeliveryService:
    def deliver(self, job: ClipJob) -> DeliveryManifest:
        if job.full_text_output is None:
            raise ValueError("full text output is required before delivery")
        return DeliveryManifest(
            clip_assets=job.rendered_clips,
            full_text_output=job.full_text_output,
            highlight_text_outputs=job.highlight_text_outputs,
        )
