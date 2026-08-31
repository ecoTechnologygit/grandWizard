from __future__ import annotations

from array import array
from datetime import datetime, timezone
import hashlib
import json
import subprocess
import shutil
import sys
from threading import Lock
import tempfile
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4
from typing import Any, Callable, Mapping

from .domain import (
    AudioBatch,
    ClipJob,
    CaptionStyleTemplate,
    CaptionTemplateHighlightText,
    CaptionTemplateId,
    ClipJobId,
    ClipTimingVerification,
    ClipJobState,
    DeliveryManifest,
    FullTextOutputArtifact,
    HighlightId,
    HighlightRange,
    HighlightTextOutputArtifact,
    MediaAssetId,
    PlatformHighlightText,
    MediaSource,
    PlatformId,
    PlatformTextConfig,
    RenderedClipAsset,
    TimestampRange,
    TranscriptSegment,
    TranscriptSegmentId,
)
from .ports import (
    AssetStore,
    CaptionTemplateStore,
    AttachNarrationRequest,
    AudioExtractionRequest,
    AudioExtractionResult,
    ClipRenderRequest,
    HighlightSelectionRequest,
    LoadedMediaSource,
    MediaSourceLoader,
    MediaSourceLoadRequest,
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
from .identifiers import OpaqueIdGenerator, generated_id
from .serialization import to_primitive


CLIP_TIMING_TOLERANCE_MS = 40
BOUNDARY_CONTENT_SEARCH_RADIUS_MS = 1_000
VIDEO_BOUNDARY_SEARCH_STEP_MS = 20
VIDEO_BOUNDARY_PROBE_PIXELS = 32
AUDIO_BOUNDARY_PROBE_DURATION_MS = 500
AUDIO_BOUNDARY_PROBE_SAMPLE_RATE_HZ = 8_000



@dataclass(frozen=True, slots=True)
class _StreamTimingProbe:
    start_ms: float
    end_ms: float

    @property
    def duration_ms(self) -> float:
        return self.end_ms - self.start_ms


class _MissingProbeStream(ValueError):
    pass


class LocalJobStateStore:
    def __init__(self) -> None:
        self._jobs: dict[ClipJobId, ClipJob] = {}
        self._save_order: dict[ClipJobId, int] = {}
        self._next_save_order = 0

    def save(self, job: ClipJob) -> None:
        self._next_save_order += 1
        self._jobs[job.job_id] = job
        self._save_order[job.job_id] = self._next_save_order

    def get(self, job_id: ClipJobId) -> ClipJob:
        try:
            return self._jobs[job_id]
        except KeyError as exc:
            raise KeyError(f"unknown clip job {job_id.value}") from exc

    def list_delivered(self, owner_id: str) -> tuple[ClipJob, ...]:
        owner = owner_id.strip()
        jobs = (
            job
            for job in self._jobs.values()
            if job.owner_id == owner and job.state is ClipJobState.DELIVERED and job.delivery is not None
        )
        return tuple(sorted(jobs, key=lambda job: self._save_order.get(job.job_id, 0), reverse=True))


class LocalCaptionTemplateStore:
    def __init__(self) -> None:
        self._templates: dict[tuple[str, CaptionTemplateId], CaptionStyleTemplate] = {}
        self._save_order: dict[tuple[str, CaptionTemplateId], int] = {}
        self._next_save_order = 0

    def create(self, template: CaptionStyleTemplate) -> CaptionStyleTemplate:
        key = (template.owner_id.strip(), template.template_id)
        if key in self._templates:
            raise ValueError("caption template id already exists")
        self._raise_duplicate_name(template)
        self._next_save_order += 1
        self._templates[key] = template
        self._save_order[key] = self._next_save_order
        return template

    def list(self, owner_id: str) -> tuple[CaptionStyleTemplate, ...]:
        owner = owner_id.strip()
        templates = (
            (key, template)
            for key, template in self._templates.items()
            if key[0] == owner
        )
        return tuple(
            template for key, template in sorted(templates, key=lambda item: self._save_order.get(item[0], 0))
        )

    def get(self, owner_id: str, template_id: CaptionTemplateId) -> CaptionStyleTemplate:
        key = (owner_id.strip(), template_id)
        try:
            return self._templates[key]
        except KeyError as exc:
            raise KeyError("caption template not found") from exc

    def update(self, template: CaptionStyleTemplate) -> CaptionStyleTemplate:
        key = (template.owner_id.strip(), template.template_id)
        if key not in self._templates:
            raise KeyError("caption template not found")
        self._raise_duplicate_name(template, ignore_template_id=template.template_id)
        self._templates[key] = template
        return template

    def delete(self, owner_id: str, template_id: CaptionTemplateId) -> None:
        key = (owner_id.strip(), template_id)
        if key not in self._templates:
            raise KeyError("caption template not found")
        del self._templates[key]
        self._save_order.pop(key, None)

    def _raise_duplicate_name(
        self,
        template: CaptionStyleTemplate,
        *,
        ignore_template_id: CaptionTemplateId | None = None,
    ) -> None:
        owner = template.owner_id.strip()
        name_key = _template_name_key(template.display_name)
        for (existing_owner, existing_id), existing in self._templates.items():
            if existing_owner != owner or existing_id == ignore_template_id:
                continue
            if _template_name_key(existing.display_name) == name_key:
                raise ValueError("caption template display_name already exists")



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

    def put_file(self, asset_id: MediaAssetId, content_type: str, path: str) -> str:
        data = Path(path).read_bytes()
        return self.put_bytes(asset_id, content_type, data)

    def download_url(self, uri: str) -> str:
        return uri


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

    def list_delivered(self, owner_id: str) -> tuple[ClipJob, ...]:
        query = (
            self._firestore_client.collection("clip_jobs")
            .where("owner_id", "==", owner_id.strip())
            .where("state", "==", ClipJobState.DELIVERED.value)
        )
        snapshots = tuple(query.stream())
        ordered = sorted(snapshots, key=_snapshot_updated_at, reverse=True)
        jobs = []
        for snapshot in ordered:
            data = snapshot.to_dict()
            if data is not None:
                job = self._decode_job(data)
                if job.delivery is not None:
                    jobs.append(job)
        return tuple(jobs)


class FirebaseCaptionTemplateStore:
    """Firestore-shaped owner-private caption template persistence."""

    def __init__(
        self,
        firestore_client: Any,
        decode_template: Callable[[dict[str, Any]], CaptionStyleTemplate],
    ) -> None:
        self._firestore_client = firestore_client
        self._decode_template = decode_template

    def create(self, template: CaptionStyleTemplate) -> CaptionStyleTemplate:
        self._ensure_no_duplicate_name(template)
        document = self._document(template.owner_id, template.template_id)
        if document.get().to_dict() is not None:
            raise ValueError("caption template id already exists")
        document.set(to_primitive(template))
        return template

    def list(self, owner_id: str) -> tuple[CaptionStyleTemplate, ...]:
        query = self._firestore_client.collection("caption_templates").where("owner_id", "==", owner_id.strip())
        snapshots = tuple(query.stream())
        ordered = sorted(snapshots, key=_snapshot_updated_at)
        templates = []
        for snapshot in ordered:
            data = snapshot.to_dict()
            if data is not None:
                templates.append(self._decode_template(data))
        return tuple(templates)

    def get(self, owner_id: str, template_id: CaptionTemplateId) -> CaptionStyleTemplate:
        data = self._document(owner_id, template_id).get().to_dict()
        if data is None:
            raise KeyError("caption template not found")
        template = self._decode_template(data)
        if template.owner_id != owner_id.strip():
            raise KeyError("caption template not found")
        return template

    def update(self, template: CaptionStyleTemplate) -> CaptionStyleTemplate:
        document = self._document(template.owner_id, template.template_id)
        current = document.get().to_dict()
        if current is None:
            raise KeyError("caption template not found")
        self._ensure_no_duplicate_name(template, ignore_template_id=template.template_id)
        document.set(to_primitive(template))
        return template

    def delete(self, owner_id: str, template_id: CaptionTemplateId) -> None:
        document = self._document(owner_id, template_id)
        if document.get().to_dict() is None:
            raise KeyError("caption template not found")
        document.delete()

    def _document(self, owner_id: str, template_id: CaptionTemplateId) -> Any:
        return self._firestore_client.collection("caption_templates").document(
            f"{_safe_path_segment(owner_id, 'owner')}__{_safe_generated_path_segment(template_id.value)}"
        )

    def _ensure_no_duplicate_name(
        self,
        template: CaptionStyleTemplate,
        *,
        ignore_template_id: CaptionTemplateId | None = None,
    ) -> None:
        name_key = _template_name_key(template.display_name)
        for existing in self.list(template.owner_id):
            if existing.template_id == ignore_template_id:
                continue
            if _template_name_key(existing.display_name) == name_key:
                raise ValueError("caption template display_name already exists")



def _snapshot_updated_at(snapshot: Any) -> object:
    update_time = getattr(snapshot, "update_time", None)
    if update_time is not None:
        return update_time
    read_time = getattr(snapshot, "read_time", None)
    if read_time is not None:
        return read_time
    return ""


class FirebaseAssetStore:
    """Cloud Storage-shaped boundary for rendered clips and text artifacts."""
    _DOWNLOAD_TOKEN_METADATA = "firebaseStorageDownloadTokens"


    def __init__(self, storage_bucket: Any, prefix: str = "grand-wizard") -> None:
        self._storage_bucket = storage_bucket
        self._prefix = prefix.strip("/")

    def put_bytes(self, asset_id: MediaAssetId, content_type: str, data: bytes) -> str:
        if not data:
            raise ValueError("asset data cannot be empty")
        blob = self._storage_bucket.blob(f"{self._prefix}/{asset_id.value}")
        self._attach_download_token(blob)
        blob.upload_from_file(BytesIO(data), content_type=content_type, rewind=True)
        return f"gs://{self._storage_bucket.name}/{blob.name}"

    def get_bytes(self, asset_id: MediaAssetId) -> bytes:
        blob = self._storage_bucket.blob(f"{self._prefix}/{asset_id.value}")
        download_as_bytes = getattr(blob, "download_as_bytes", None)
        if callable(download_as_bytes):
            return bytes(download_as_bytes())
        with tempfile.NamedTemporaryFile() as file_obj:
            download_to_filename = getattr(blob, "download_to_filename")
            download_to_filename(file_obj.name)
            return Path(file_obj.name).read_bytes()

    def put_file(self, asset_id: MediaAssetId, content_type: str, path: str) -> str:
        file_path = Path(path)
        if not file_path.is_file() or file_path.stat().st_size <= 0:
            raise ValueError("asset file cannot be empty")
        blob = self._storage_bucket.blob(f"{self._prefix}/{asset_id.value}")
        self._attach_download_token(blob)
        with file_path.open("rb") as file_obj:
            blob.upload_from_file(file_obj, content_type=content_type, rewind=True)
        return f"gs://{self._storage_bucket.name}/{blob.name}"

    def download_url(self, uri: str) -> str:
        parsed = _parse_gs_uri(uri)
        if parsed is None:
            return uri
        bucket_name, blob_name = parsed
        if bucket_name != self._storage_bucket.name:
            return uri
        blob = self._storage_bucket.blob(blob_name)
        exists = getattr(blob, "exists", None)
        if callable(exists) and not exists():
            return uri
        metadata = getattr(blob, "metadata", None)
        if not metadata:
            reload_blob = getattr(blob, "reload", None)
            if callable(reload_blob):
                reload_blob()
            metadata = getattr(blob, "metadata", None)
        token = self._download_token(metadata)
        if not token:
            self._attach_download_token(blob)
            patch = getattr(blob, "patch", None)
            if callable(patch):
                patch()
            token = self._download_token(getattr(blob, "metadata", None))
        if not token:
            return uri
        return "https://firebasestorage.googleapis.com/v0/b/{bucket}/o/{blob}?alt=media&token={token}".format(
            bucket=quote(bucket_name, safe=""),
            blob=quote(blob_name, safe=""),
            token=quote(token, safe=""),
        )

    def _attach_download_token(self, blob: Any) -> None:
        metadata = dict(getattr(blob, "metadata", None) or {})
        metadata.setdefault(self._DOWNLOAD_TOKEN_METADATA, str(uuid4()))
        blob.metadata = metadata

    def _download_token(self, metadata: object) -> str | None:
        if not isinstance(metadata, Mapping):
            return None
        raw_token = metadata.get(self._DOWNLOAD_TOKEN_METADATA)
        if not isinstance(raw_token, str) or not raw_token.strip():
            return None
        return raw_token.split(",", 1)[0].strip()

class LocalRawVideoUploadSessionCreator:
    """Direct-upload session adapter for local tests and development."""

    def __init__(self, id_generator: OpaqueIdGenerator | None = None) -> None:
        self._id_generator = id_generator

    def create_upload_session(self, request: RawVideoUploadSessionRequest) -> RawVideoUploadSessionResponse:
        upload_session_id = generated_id(self._id_generator, "upload_session_id")
        storage_path = raw_video_upload_path(request, upload_session_id)
        source_uri = f"local://{storage_path}"
        return RawVideoUploadSessionResponse(
            upload_session_id=upload_session_id,
            owner_id=request.owner_id,
            filename=safe_filename(request.filename),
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

    def __init__(self, storage_bucket: Any, id_generator: OpaqueIdGenerator | None = None) -> None:
        self._storage_bucket = storage_bucket
        self._id_generator = id_generator

    def create_upload_session(self, request: RawVideoUploadSessionRequest) -> RawVideoUploadSessionResponse:
        upload_session_id = generated_id(self._id_generator, "upload_session_id")
        storage_path = raw_video_upload_path(request, upload_session_id)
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
            upload_session_id=upload_session_id,
            owner_id=request.owner_id,
            filename=safe_filename(request.filename),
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


def raw_video_upload_path(request: RawVideoUploadSessionRequest, upload_session_id: str) -> str:
    owner_segment = _safe_path_segment(request.owner_id, "owner")
    filename = safe_filename(request.filename)
    session_segment = _safe_generated_path_segment(upload_session_id)
    return f"uploads/{owner_segment}/{session_segment}/{filename}"


def safe_filename(filename: str) -> str:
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


def _safe_filename(filename: str) -> str:
    return safe_filename(filename)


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


def _safe_generated_path_segment(value: str) -> str:
    cleaned = []
    previous_dash = False
    for char in value.strip():
        if char.isalnum() or char in ("-", "_"):
            cleaned.append(char)
            previous_dash = False
        elif not previous_dash:
            cleaned.append("-")
            previous_dash = True
    return "".join(cleaned).strip("-_") or "upload-session"


def _template_name_key(value: str) -> str:
    return " ".join(value.strip().casefold().split())


def _rendered_clip_filename(source_filename: str, highlight_id: HighlightId) -> str:
    safe_source = safe_filename(source_filename)
    stem = safe_source.rsplit(".", 1)[0] if "." in safe_source else safe_source
    highlight_segment = _safe_path_segment(highlight_id.value, "highlight")
    return f"{stem}-{highlight_segment}.mp4"


class LocalMediaSourceLoader:
    """Deterministic local source loader; production uses Firebase Storage."""

    def load_source(self, request: MediaSourceLoadRequest) -> LoadedMediaSource:
        if not request.source.original_uri.strip():
            raise ValueError("source uri is required")
        path = request.source.original_uri.removeprefix("file://")
        return LoadedMediaSource(source=request.source, local_path=path)


def _metadata_value(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file_obj:
        for chunk in iter(lambda: file_obj.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class _FirebaseSourceIdentity:
    job_id: str
    owner_id: str
    source_id: str
    bucket_name: str
    blob_name: str
    generation: str | None
    freshness: str | None

    def to_json(self) -> dict[str, str | None]:
        return {
            "job_id": self.job_id,
            "owner_id": self.owner_id,
            "source_id": self.source_id,
            "bucket_name": self.bucket_name,
            "blob_name": self.blob_name,
            "generation": self.generation,
            "freshness": self.freshness,
        }


@dataclass(frozen=True, slots=True)
class _MaterializedFirebaseSource:
    local_path: str
    metadata_path: str
    identity: _FirebaseSourceIdentity
    local_size: int
    local_sha256: str

    def to_json(self) -> dict[str, object]:
        return {
            "identity": self.identity.to_json(),
            "local_size": self.local_size,
            "local_sha256": self.local_sha256,
        }


class FirebaseStorageMediaSourceLoader:
    """Validate and run-scope materialize Firebase Storage sources under temp."""

    def __init__(self, storage_bucket: Any, configured_bucket: str, temp_dir: str | None = None) -> None:
        self._storage_bucket = storage_bucket
        self._configured_bucket = configured_bucket.strip()
        self._temp_dir = Path(temp_dir or tempfile.gettempdir())
        self._loaded_sources: dict[tuple[str, str, str, str, str], _MaterializedFirebaseSource] = {}
        self._load_lock = Lock()

    def load_source(self, request: MediaSourceLoadRequest) -> LoadedMediaSource:
        bucket_name, blob_name = self._validated_blob_name(request)
        blob = self._storage_bucket.blob(blob_name)
        self._refresh_blob_metadata(blob)
        identity = self._source_identity(request, bucket_name, blob_name, blob)
        cache_key = (identity.job_id, identity.owner_id, identity.source_id, identity.bucket_name, identity.blob_name)
        with self._load_lock:
            cached = self._loaded_sources.get(cache_key)
            if cached is not None and self._materialization_is_valid(cached, identity):
                return LoadedMediaSource(source=request.source, local_path=cached.local_path)

            materialized = self._materialize_source(request, blob, identity)
            self._loaded_sources[cache_key] = materialized
            return LoadedMediaSource(source=request.source, local_path=materialized.local_path)

    def _materialize_source(
        self,
        request: MediaSourceLoadRequest,
        blob: Any,
        identity: _FirebaseSourceIdentity,
    ) -> _MaterializedFirebaseSource:
        source_dir = (
            self._temp_dir
            / "grand-wizard"
            / _safe_path_segment(request.owner_id, "owner")
            / request.job_id.value
            / "source"
        )
        source_dir.mkdir(parents=True, exist_ok=True)
        local_path = source_dir / _safe_filename(request.source.filename)
        partial_path = local_path.with_name(f".{local_path.name}.part")
        metadata_path = local_path.with_name(f"{local_path.name}.source.json")
        partial_metadata_path = metadata_path.with_name(f".{metadata_path.name}.part")

        download = getattr(blob, "download_to_filename", None)
        if not callable(download):
            raise ValueError("Firebase Storage blob does not support source downloads")
        download(str(partial_path))
        if not partial_path.is_file() or partial_path.stat().st_size <= 0:
            raise ValueError("downloaded source video is empty")

        local_sha256 = _file_sha256(partial_path)
        partial_path.replace(local_path)
        stat = local_path.stat()
        materialized = _MaterializedFirebaseSource(
            local_path=str(local_path),
            metadata_path=str(metadata_path),
            identity=identity,
            local_size=stat.st_size,
            local_sha256=local_sha256,
        )
        partial_metadata_path.write_text(json.dumps(materialized.to_json(), sort_keys=True), encoding="utf-8")
        partial_metadata_path.replace(metadata_path)
        return materialized

    def _materialization_is_valid(
        self,
        materialized: _MaterializedFirebaseSource,
        identity: _FirebaseSourceIdentity,
    ) -> bool:
        if materialized.identity != identity:
            return False
        local_path = Path(materialized.local_path)
        metadata_path = Path(materialized.metadata_path)
        if not local_path.is_file() or not metadata_path.is_file():
            return False
        stat = local_path.stat()
        if stat.st_size <= 0 or stat.st_size != materialized.local_size:
            return False
        try:
            stored_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if stored_metadata != materialized.to_json():
            return False
        return _file_sha256(local_path) == materialized.local_sha256

    def _source_identity(
        self,
        request: MediaSourceLoadRequest,
        bucket_name: str,
        blob_name: str,
        blob: Any,
    ) -> _FirebaseSourceIdentity:
        generation = _metadata_value(getattr(blob, "generation", None))
        return _FirebaseSourceIdentity(
            job_id=request.job_id.value,
            owner_id=request.owner_id,
            source_id=request.source.source_id.value,
            bucket_name=bucket_name,
            blob_name=blob_name,
            generation=generation,
            freshness=None if generation is not None else self._blob_freshness_signal(blob),
        )

    @staticmethod
    def _refresh_blob_metadata(blob: Any) -> None:
        reload = getattr(blob, "reload", None)
        if callable(reload):
            reload()

    @staticmethod
    def _blob_freshness_signal(blob: Any) -> str | None:
        fields: list[str] = []
        for name in ("size", "crc32c", "md5_hash"):
            value = _metadata_value(getattr(blob, name, None))
            if value is not None:
                fields.append(f"{name}={value}")
        return "|".join(fields) if fields else None

    def _validated_blob_name(self, request: MediaSourceLoadRequest) -> tuple[str, str]:
        source = request.source
        if not source.content_type.lower().startswith("video/"):
            raise ValueError("source content_type must be a video media type")
        parsed = _parse_gs_uri(source.original_uri)
        if parsed is None:
            raise ValueError("source_uri must be a gs:// Firebase Storage URI in production")
        bucket_name, blob_name = parsed
        configured_bucket = self._configured_bucket or str(getattr(self._storage_bucket, "name", "")).strip()
        runtime_bucket = str(getattr(self._storage_bucket, "name", "")).strip()
        if not configured_bucket or bucket_name != configured_bucket or (runtime_bucket and bucket_name != runtime_bucket):
            raise ValueError("source_uri bucket is not configured for this runtime")
        if not blob_name or blob_name.startswith("/") or ".." in blob_name.split("/"):
            raise ValueError("source_uri path is not a safe uploaded media path")
        owner_prefix = f"uploads/{_safe_path_segment(request.owner_id, 'owner')}/"
        if not blob_name.startswith(owner_prefix):
            raise ValueError("source_uri is not owned by the requesting owner")
        if "/" not in blob_name.removeprefix(owner_prefix):
            raise ValueError("source_uri must reference an uploaded source object")
        return bucket_name, blob_name


class FfmpegMediaProcessor:
    """ffmpeg-backed media work that keeps source/video bytes on disk."""

    def __init__(
        self,
        asset_store: AssetStore,
        source_loader: MediaSourceLoader,
        *,
        temp_dir: str | None = None,
        ffmpeg_executable: str = "ffmpeg",
        runner: Callable[[tuple[str, ...]], None] | None = None,
        probe_runner: Callable[[tuple[str, ...]], str] | None = None,
        audio_sample_rate_hz: int = 16_000,
    ) -> None:
        self._asset_store = asset_store
        self._source_loader = source_loader
        self._temp_dir = Path(temp_dir or tempfile.gettempdir())
        self._ffmpeg_executable = ffmpeg_executable
        self._runner = runner or self._run_ffmpeg
        self._probe_runner = probe_runner or self._run_ffmpeg_probe
        self._audio_sample_rate_hz = audio_sample_rate_hz
        self._rendered_paths: dict[MediaAssetId, str] = {}
        self._rendered_paths_lock = Lock()

    def extract_audio(self, request: AudioExtractionRequest) -> AudioExtractionResult:
        if request.batch_duration_ms <= 0:
            raise ValueError("batch_duration_ms must be positive")
        loaded = self._source_loader.load_source(
            MediaSourceLoadRequest(job_id=request.job_id, owner_id=request.owner_id, source=request.source)
        )
        audio_dir = self._job_temp_dir(request.job_id, "audio")
        batches: list[AudioBatch] = []
        for batch_index, start_ms in enumerate(range(0, request.source.duration_ms, request.batch_duration_ms)):
            end_ms = min(start_ms + request.batch_duration_ms, request.source.duration_ms)
            asset_id = MediaAssetId(f"{request.job_id.value}-audio-{batch_index:02d}")
            output_path = audio_dir / _temp_asset_filename(asset_id, ".wav")
            args = (
                self._ffmpeg_executable,
                "-y",
                "-ss",
                _seconds(start_ms),
                "-t",
                _seconds(end_ms - start_ms),
                "-i",
                loaded.local_path,
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(self._audio_sample_rate_hz),
                "-f",
                "wav",
                str(output_path),
            )
            self._runner(args)
            _require_non_empty_file(output_path, "extracted audio batch")
            uri = self._asset_store.put_file(asset_id, "audio/wav", str(output_path))
            batches.append(
                AudioBatch(
                    asset_id=asset_id,
                    source_range=TimestampRange(start_ms, end_ms),
                    uri=uri,
                    sample_rate_hz=self._audio_sample_rate_hz,
                )
            )
        return AudioExtractionResult(tuple(batches))

    def render_clip(self, request: ClipRenderRequest) -> RenderedClipAsset:
        if not request.source.range.contains(request.highlight.source_range):
            raise ValueError("highlight range must stay within the source media")
        loaded = self._source_loader.load_source(
            MediaSourceLoadRequest(job_id=request.job_id, owner_id=request.owner_id, source=request.source)
        )
        source_path = Path(loaded.local_path)
        expected_streams = self._probe_retained_source_streams(source_path)
        clip_dir = self._job_temp_dir(request.job_id, "clips")
        asset_id = MediaAssetId(f"{request.job_id.value}-{request.highlight.highlight_id.value}-clip")
        output_path = clip_dir / _temp_asset_filename(asset_id, ".mp4")
        source_range = request.highlight.source_range
        args = (
            self._ffmpeg_executable,
            "-y",
            "-i",
            str(source_path),
            "-ss",
            _seconds(source_range.start_ms),
            "-t",
            _seconds(source_range.duration_ms),
            "-map",
            "0:v:0?",
            "-map",
            "0:a:0?",
            "-vf",
            "setpts=PTS-STARTPTS",
            "-af",
            "asetpts=PTS-STARTPTS",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(output_path),
        )
        self._runner(args)
        _require_non_empty_file(output_path, "rendered clip")
        timing_verification = self._verify_clip_timing(source_path, output_path, source_range, expected_streams)
        uri = self._asset_store.put_file(asset_id, "video/mp4", str(output_path))
        download_url = _asset_download_url(self._asset_store, uri)
        with self._rendered_paths_lock:
            self._rendered_paths[asset_id] = str(output_path)
        return RenderedClipAsset(
            asset_id=asset_id,
            highlight_id=request.highlight.highlight_id,
            source_range=source_range,
            uri=uri,
            filename=_rendered_clip_filename(request.source.filename, request.highlight.highlight_id),
            content_type="video/mp4",
            byte_size=output_path.stat().st_size,
            video_codec="source",
            download_url=download_url,
            audio_codec="source",
            timing_verification=timing_verification,
        )

    def attach_narration(self, request: AttachNarrationRequest) -> RenderedClipAsset:
        narration_path = _file_uri_path(request.narration.local_uri or request.narration.uri)
        if narration_path is None:
            raise ValueError("narration audio must be materialized locally before ffmpeg muxing")
        _require_non_empty_file(Path(narration_path), "narration audio")
        output_dir = self._job_temp_dir(request.job_id, "narrated")
        asset_id = MediaAssetId(f"{request.clip.asset_id.value}-narrated")
        output_path = output_dir / _temp_asset_filename(asset_id, ".mp4")
        with self._rendered_paths_lock:
            clip_path = self._rendered_paths.get(request.clip.asset_id)
        clip_path = clip_path or _file_uri_path(request.clip.uri)
        if clip_path is None:
            raise ValueError("rendered clip must be materialized locally before narration muxing")
        args = (
            self._ffmpeg_executable,
            "-y",
            "-i",
            clip_path,
            "-i",
            narration_path,
            "-map",
            "0:v:0?",
            "-map",
            "0:a:0?",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-shortest",
            str(output_path),
        )
        self._runner(args)
        _require_non_empty_file(output_path, "narrated clip")
        uri = self._asset_store.put_file(asset_id, request.clip.content_type, str(output_path))
        download_url = _asset_download_url(self._asset_store, uri)
        with self._rendered_paths_lock:
            self._rendered_paths[asset_id] = str(output_path)
        return replace(
            request.clip,
            asset_id=asset_id,
            uri=uri,
            filename=request.clip.filename.replace(".mp4", "-narrated.mp4"),
            byte_size=output_path.stat().st_size,
            audio_codec="aac+narration",
            narration_asset_id=request.narration.asset_id,
            download_url=download_url,
        )

    def _job_temp_dir(self, job_id: ClipJobId, stage: str) -> Path:
        path = self._temp_dir / "grand-wizard" / job_id.value / stage
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def _run_ffmpeg(args: tuple[str, ...]) -> None:
        subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    @staticmethod
    def _run_ffmpeg_probe(args: tuple[str, ...]) -> str:
        try:
            result = subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except subprocess.CalledProcessError as exc:
            stderr = exc.stderr or ""
            if "matches no streams" in stderr:
                raise _MissingProbeStream(stderr.strip()) from exc
            message = stderr.strip() or "ffmpeg probe command failed"
            raise ValueError(f"rendered clip timing probe failed: {message}") from exc
        return result.stdout

    def _probe_retained_source_streams(self, source_path: Path) -> frozenset[str]:
        streams = frozenset(
            stream_kind
            for stream_kind, stream_specifier in (("video", "0:v:0"), ("audio", "0:a:0"))
            if self._probe_stream_exists(source_path, stream_specifier, f"source {stream_kind}")
        )
        if not streams:
            raise ValueError("source media contains no retained audio or video streams")
        return streams

    def _probe_stream_exists(self, media_path: Path, stream_specifier: str, label: str) -> bool:
        frame_limit_flag = "-frames:v" if stream_specifier.startswith("0:v") else "-frames:a"
        args = (
            self._ffmpeg_executable,
            "-v",
            "error",
            "-i",
            str(media_path),
            "-map",
            stream_specifier,
            frame_limit_flag,
            "1",
            "-f",
            "framehash",
            "-",
        )
        try:
            framehash_output = self._probe_runner(args)
        except _MissingProbeStream:
            return False
        except Exception as exc:
            raise ValueError(f"source stream probe failed for {label} stream") from exc
        _parse_framehash_timing(framehash_output, label)
        return True

    def _verify_clip_timing(
        self,
        source_path: Path,
        output_path: Path,
        source_range: TimestampRange,
        expected_streams: frozenset[str],
    ) -> ClipTimingVerification:
        output_video_timing = self._probe_stream_timing(output_path, "0:v:0", "video", ignore_editlist=True)
        output_audio_timing = self._probe_stream_timing(output_path, "0:a:0", "audio", ignore_editlist=True)
        output_timings = {"video": output_video_timing, "audio": output_audio_timing}
        missing_streams = tuple(
            stream_kind for stream_kind in ("video", "audio") if stream_kind in expected_streams and output_timings[stream_kind] is None
        )
        if missing_streams:
            missing_list = " and ".join(missing_streams)
            raise ValueError(f"rendered clip timing verification failed: output missing expected {missing_list} stream")
        timings = tuple(timing for stream_kind, timing in output_timings.items() if stream_kind in expected_streams and timing is not None)
        if not timings:
            raise ValueError("rendered clip timing verification failed: output contains no expected audio or video streams")

        requested_duration_ms = source_range.duration_ms
        source_relative_boundaries: dict[str, tuple[float, float]] = {}
        for stream_kind, output_timing in output_timings.items():
            if stream_kind not in expected_streams or output_timing is None:
                continue
            start_offset_ms = self._measure_stream_start_offset_ms(
                source_path,
                output_path,
                source_range,
                stream_kind,
                output_timing,
            )
            end_offset_ms = start_offset_ms + output_timing.duration_ms - requested_duration_ms
            source_relative_boundaries[stream_kind] = (
                source_range.start_ms + start_offset_ms,
                source_range.end_ms + end_offset_ms,
            )

        measured_duration_ms = max(end_ms for _, end_ms in source_relative_boundaries.values()) - min(
            start_ms for start_ms, _ in source_relative_boundaries.values()
        )
        duration_offset_ms = measured_duration_ms - requested_duration_ms
        video_start_offset_ms = (
            source_relative_boundaries["video"][0] - source_range.start_ms if "video" in source_relative_boundaries else None
        )
        video_end_offset_ms = (
            source_relative_boundaries["video"][1] - source_range.end_ms if "video" in source_relative_boundaries else None
        )
        audio_start_offset_ms = (
            source_relative_boundaries["audio"][0] - source_range.start_ms if "audio" in source_relative_boundaries else None
        )
        audio_end_offset_ms = (
            source_relative_boundaries["audio"][1] - source_range.end_ms if "audio" in source_relative_boundaries else None
        )
        max_audio_video_boundary_skew_ms = (
            max(
                abs(source_relative_boundaries["video"][0] - source_relative_boundaries["audio"][0]),
                abs(source_relative_boundaries["video"][1] - source_relative_boundaries["audio"][1]),
            )
            if "video" in source_relative_boundaries and "audio" in source_relative_boundaries
            else None
        )
        stream_duration_mismatch_ms = (
            abs(output_video_timing.duration_ms - output_audio_timing.duration_ms)
            if output_video_timing is not None and output_audio_timing is not None and {"video", "audio"}.issubset(expected_streams)
            else None
        )
        verification = ClipTimingVerification(
            measured_duration_ms=measured_duration_ms,
            duration_offset_ms=duration_offset_ms,
            video_start_offset_ms=video_start_offset_ms,
            video_end_offset_ms=video_end_offset_ms,
            audio_start_offset_ms=audio_start_offset_ms,
            audio_end_offset_ms=audio_end_offset_ms,
            max_audio_video_boundary_skew_ms=max_audio_video_boundary_skew_ms,
            stream_duration_mismatch_ms=stream_duration_mismatch_ms,
            tolerance_ms=CLIP_TIMING_TOLERANCE_MS,
            verified=True,
        )
        violations: list[str] = []
        # `duration_offset_ms` is the span from the earliest retained-stream start
        # to the latest retained-stream end. It can legitimately exceed 40 ms
        # when both boundaries are still inside their own ±40 ms tolerance in
        # opposite directions, so fail on concrete boundary/skew violations below.
        for label, signed_value in (
            ("video start offset", video_start_offset_ms),
            ("video end offset", video_end_offset_ms),
            ("audio start offset", audio_start_offset_ms),
            ("audio end offset", audio_end_offset_ms),
        ):
            if signed_value is not None and abs(signed_value) > CLIP_TIMING_TOLERANCE_MS:
                violations.append(f"{label} {signed_value:+.3f} ms exceeds ±{CLIP_TIMING_TOLERANCE_MS} ms")
        for label, unsigned_value in (
            ("maximum audio/video boundary skew", max_audio_video_boundary_skew_ms),
            ("audio/video stream-duration mismatch", stream_duration_mismatch_ms),
        ):
            if unsigned_value is not None and unsigned_value > CLIP_TIMING_TOLERANCE_MS:
                violations.append(f"{label} {unsigned_value:.3f} ms exceeds {CLIP_TIMING_TOLERANCE_MS} ms")
        if violations:
            raise ValueError("rendered clip timing verification failed: " + "; ".join(violations))
        return verification

    def _measure_stream_start_offset_ms(
        self,
        source_path: Path,
        output_path: Path,
        source_range: TimestampRange,
        stream_kind: str,
        output_timing: _StreamTimingProbe,
    ) -> float:
        if not self._can_probe_content_boundaries():
            return output_timing.start_ms
        try:
            if stream_kind == "video":
                return self._match_video_start_offset_ms(source_path, output_path, source_range.start_ms)
            if stream_kind == "audio":
                return self._match_audio_start_offset_ms(source_path, output_path, source_range.start_ms)
        except Exception as exc:
            raise ValueError(f"rendered clip timing probe failed for {stream_kind} source boundary") from exc
        raise ValueError(f"unknown retained stream kind {stream_kind!r}")

    def _can_probe_content_boundaries(self) -> bool:
        return Path(self._ffmpeg_executable).exists() or shutil.which(self._ffmpeg_executable) is not None

    def _match_video_start_offset_ms(self, source_path: Path, output_path: Path, requested_start_ms: int) -> float:
        output_frame = self._decode_video_frame(output_path, 0, ignore_editlist=True)
        best_offset_ms = 0.0
        best_score: float | None = None
        for offset_ms in range(-BOUNDARY_CONTENT_SEARCH_RADIUS_MS, BOUNDARY_CONTENT_SEARCH_RADIUS_MS + 1, VIDEO_BOUNDARY_SEARCH_STEP_MS):
            candidate_ms = max(0, requested_start_ms + offset_ms)
            source_frame = self._decode_video_frame(source_path, candidate_ms, ignore_editlist=False)
            score = _mean_squared_byte_error(output_frame, source_frame)
            signed_offset_ms = candidate_ms - requested_start_ms
            if best_score is None or score < best_score or (
                abs(score - best_score) <= max(1.0, best_score * 0.03) and abs(signed_offset_ms) < abs(best_offset_ms)
            ):
                best_score = score
                best_offset_ms = float(signed_offset_ms)
        return best_offset_ms

    def _decode_video_frame(self, media_path: Path, timestamp_ms: float, *, ignore_editlist: bool) -> bytes:
        args = [self._ffmpeg_executable, "-v", "error"]
        if ignore_editlist:
            args.extend(("-ignore_editlist", "1"))
        args.extend(
            (
                "-ss",
                _seconds(int(max(0, timestamp_ms))),
                "-i",
                str(media_path),
                "-map",
                "0:v:0",
                "-frames:v",
                "1",
                "-vf",
                f"scale={VIDEO_BOUNDARY_PROBE_PIXELS}:{VIDEO_BOUNDARY_PROBE_PIXELS},format=gray",
                "-f",
                "rawvideo",
                "-",
            )
        )
        frame = self._run_ffmpeg_probe_bytes(tuple(args))
        expected_size = VIDEO_BOUNDARY_PROBE_PIXELS * VIDEO_BOUNDARY_PROBE_PIXELS
        if len(frame) < expected_size:
            raise ValueError("video boundary probe decoded no frame")
        return frame[:expected_size]

    def _match_audio_start_offset_ms(self, source_path: Path, output_path: Path, requested_start_ms: int) -> float:
        output_samples = self._decode_audio_samples(
            output_path,
            start_ms=0,
            duration_ms=AUDIO_BOUNDARY_PROBE_DURATION_MS,
            ignore_editlist=True,
        )
        window_start_ms = max(0, requested_start_ms - BOUNDARY_CONTENT_SEARCH_RADIUS_MS)
        window_duration_ms = AUDIO_BOUNDARY_PROBE_DURATION_MS + BOUNDARY_CONTENT_SEARCH_RADIUS_MS * 2
        source_samples = self._decode_audio_samples(
            source_path,
            start_ms=window_start_ms,
            duration_ms=window_duration_ms,
            ignore_editlist=False,
        )
        matched_source_ms = _best_audio_source_offset_ms(
            source_samples,
            output_samples,
            base_source_ms=window_start_ms,
            sample_rate_hz=AUDIO_BOUNDARY_PROBE_SAMPLE_RATE_HZ,
        )
        return matched_source_ms - requested_start_ms

    def _decode_audio_samples(
        self,
        media_path: Path,
        *,
        start_ms: int,
        duration_ms: int,
        ignore_editlist: bool,
    ) -> list[int]:
        args = [self._ffmpeg_executable, "-v", "error"]
        if ignore_editlist:
            args.extend(("-ignore_editlist", "1"))
        args.extend(
            (
                "-ss",
                _seconds(max(0, start_ms)),
                "-t",
                _seconds(duration_ms),
                "-i",
                str(media_path),
                "-map",
                "0:a:0",
                "-f",
                "s16le",
                "-acodec",
                "pcm_s16le",
                "-ac",
                "1",
                "-ar",
                str(AUDIO_BOUNDARY_PROBE_SAMPLE_RATE_HZ),
                "-",
            )
        )
        payload = self._run_ffmpeg_probe_bytes(tuple(args))
        samples = array("h")
        samples.frombytes(payload)
        if sys.byteorder != "little":
            samples.byteswap()
        if not samples:
            raise ValueError("audio boundary probe decoded no samples")
        return list(samples)

    def _run_ffmpeg_probe_bytes(self, args: tuple[str, ...]) -> bytes:
        try:
            result = subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as exc:
            stderr = (exc.stderr or b"").decode("utf-8", errors="replace")
            if "matches no streams" in stderr:
                raise _MissingProbeStream(stderr.strip()) from exc
            message = stderr.strip() or "ffmpeg boundary probe command failed"
            raise ValueError(f"rendered clip timing probe failed: {message}") from exc
        return result.stdout

    def _probe_stream_timing(
        self,
        output_path: Path,
        stream_specifier: str,
        label: str,
        *,
        ignore_editlist: bool = False,
    ) -> _StreamTimingProbe | None:
        args = [self._ffmpeg_executable, "-v", "error"]
        if ignore_editlist:
            args.extend(("-ignore_editlist", "1"))
        args.extend(
            (
                "-i",
                str(output_path),
                "-map",
                stream_specifier,
                "-f",
                "framehash",
                "-",
            )
        )
        try:
            framehash_output = self._probe_runner(tuple(args))
        except _MissingProbeStream:
            return None
        except Exception as exc:
            raise ValueError(f"rendered clip timing probe failed for {label} stream") from exc
        return _parse_framehash_timing(framehash_output, label)


def _mean_squared_byte_error(left: bytes, right: bytes) -> float:
    if len(left) != len(right):
        raise ValueError("video boundary probe frame sizes do not match")
    if not left:
        raise ValueError("video boundary probe frame is empty")
    return sum((left[index] - right[index]) ** 2 for index in range(len(left))) / len(left)


def _best_audio_source_offset_ms(
    source_samples: list[int],
    output_samples: list[int],
    *,
    base_source_ms: int,
    sample_rate_hz: int,
) -> float:
    window_size = min(2_400, len(source_samples), len(output_samples))
    if window_size <= 0:
        raise ValueError("audio boundary probe samples were empty")
    stride = 4
    downsample = 2
    output_window = output_samples[:window_size:downsample]
    output_mean = sum(output_window) / len(output_window)
    centered_output = [sample - output_mean for sample in output_window]
    best_score: float | None = None
    best_offset = 0
    for offset in range(0, len(source_samples) - window_size + 1, stride):
        source_window = source_samples[offset : offset + window_size : downsample]
        source_mean = sum(source_window) / len(source_window)
        score = sum((source_window[index] - source_mean) * centered_output[index] for index in range(len(centered_output)))
        if best_score is None or score > best_score:
            best_score = score
            best_offset = offset
    return base_source_ms + best_offset * 1000 / sample_rate_hz


def _parse_framehash_timing(framehash_output: str | bytes, label: str) -> _StreamTimingProbe:
    text = framehash_output.decode("utf-8") if isinstance(framehash_output, bytes) else framehash_output
    timebase: tuple[int, int] | None = None
    first_pts: int | None = None
    last_end_pts: int | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#tb "):
            _, _, fraction = line.partition(":")
            numerator_text, separator, denominator_text = fraction.strip().partition("/")
            if not separator:
                raise ValueError(f"rendered clip timing probe malformed for {label} stream: bad time base")
            try:
                numerator = int(numerator_text)
                denominator = int(denominator_text)
            except ValueError as exc:
                raise ValueError(f"rendered clip timing probe malformed for {label} stream: bad time base") from exc
            if denominator <= 0:
                raise ValueError(f"rendered clip timing probe malformed for {label} stream: bad time base")
            timebase = (numerator, denominator)
            continue
        if line.startswith("#"):
            continue
        fields = [field.strip() for field in line.split(",")]
        if len(fields) < 4:
            raise ValueError(f"rendered clip timing probe malformed for {label} stream: frame row is incomplete")
        try:
            pts = int(fields[2])
            duration = int(fields[3])
        except ValueError as exc:
            raise ValueError(f"rendered clip timing probe malformed for {label} stream: frame row is not numeric") from exc
        if duration <= 0:
            raise ValueError(f"rendered clip timing probe malformed for {label} stream: non-positive frame duration")
        if first_pts is None:
            first_pts = pts
        last_end_pts = pts + duration
    if timebase is None:
        raise ValueError(f"rendered clip timing probe malformed for {label} stream: missing time base")
    if first_pts is None or last_end_pts is None:
        raise ValueError(f"rendered clip timing probe malformed for {label} stream: no decoded frames")
    numerator, denominator = timebase
    return _StreamTimingProbe(
        start_ms=first_pts * numerator * 1000 / denominator,
        end_ms=last_end_pts * numerator * 1000 / denominator,
    )


# Whisper timestamps are expected to be batch-relative, but real responses can
# drift past an extracted batch boundary or occasionally come back as source-
# absolute seconds. Never fail the whole media job for a timestamp escape:
# choose the batch-relative interpretation when it overlaps the batch, fall back
# to source-absolute timestamps when those overlap, and finally assign the text
# to the full batch so transcript/highlight generation can continue.
def _whisper_segment_source_range(batch: AudioBatch, start_seconds: Any, end_seconds: Any) -> TimestampRange:
    try:
        raw_start_ms = int(float(start_seconds) * 1000)
        raw_end_ms = int(float(end_seconds) * 1000)
    except (TypeError, ValueError):
        return batch.source_range

    relative = _clamped_batch_overlap(
        batch,
        batch.source_range.start_ms + raw_start_ms,
        batch.source_range.start_ms + raw_end_ms,
    )
    if relative is not None:
        return relative

    absolute = _clamped_batch_overlap(batch, raw_start_ms, raw_end_ms)
    if absolute is not None:
        return absolute

    return batch.source_range


def _clamped_batch_overlap(batch: AudioBatch, start_ms: int, end_ms: int) -> TimestampRange | None:
    if end_ms <= start_ms:
        return None
    clamped_start = max(start_ms, batch.source_range.start_ms)
    clamped_end = min(end_ms, batch.source_range.end_ms)
    if clamped_end <= clamped_start:
        return None
    return TimestampRange(clamped_start, clamped_end)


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
                text = _optional_transcript_text(item)
                if text is None:
                    continue
                source_range = _whisper_segment_source_range(
                    batch,
                    _optional_field(item, "start"),
                    _optional_field(item, "end"),
                )
                segments.append(
                    TranscriptSegment(
                        segment_id=TranscriptSegmentId(f"seg-{batch_index:02d}-{segment_index:02d}"),
                        source_range=source_range,
                        text=text,
                        confidence=_confidence_from_logprob(_optional_field(item, "avg_logprob")),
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
        temp_dir: str | None = None,
    ) -> None:
        self._openai_client = openai_client
        self._asset_store = asset_store
        self._model = model
        self._voice = voice
        self._temp_dir = Path(temp_dir or tempfile.gettempdir())

    def synthesize(self, request: NarrationRequest) -> NarrationResult:
        speech = self._openai_client.audio.speech.create(
            model=self._model,
            voice=self._voice,
            input=request.script,
        )
        audio_bytes = speech.read() if hasattr(speech, "read") else bytes(speech)
        if not audio_bytes:
            raise ValueError("OpenAI speech returned empty narration audio")
        asset_id = MediaAssetId(f"{request.job_id.value}-{request.highlight.highlight_id.value}-tts")
        local_uri = None
        if self._temp_dir is not None:
            narration_dir = self._temp_dir / "grand-wizard" / request.job_id.value / "narration"
            narration_dir.mkdir(parents=True, exist_ok=True)
            local_path = narration_dir / _temp_asset_filename(asset_id, ".mp3")
            local_path.write_bytes(audio_bytes)
            local_uri = f"file://{local_path}"
            uri = self._asset_store.put_file(asset_id, "audio/mpeg", str(local_path))
        else:
            uri = self._asset_store.put_bytes(asset_id, "audio/mpeg", audio_bytes)
        return NarrationResult(
            asset_id=asset_id,
            uri=uri,
            source_range=request.highlight.source_range,
            script=request.script,
            local_uri=local_uri,
        )

def _optional_field(value: Any, name: str) -> Any:
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


def _optional_transcript_text(segment: Any) -> str | None:
    value = _optional_field(segment, "text")
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _field(value: Any, name: str) -> Any:
    if isinstance(value, dict):
        return value[name]
    return getattr(value, name)


def _confidence_from_logprob(avg_logprob: Any) -> float:
    if avg_logprob is None:
        return 1.0
    score = 1.0 + float(avg_logprob)
    return min(1.0, max(0.0, score))


class OpenAIResponsesHighlightSelector:
    """Select source-bounded highlights with OpenAI structured output."""

    def __init__(self, openai_client: Any, model: str) -> None:
        self._openai_client = openai_client
        self._model = model

    def select(self, request: HighlightSelectionRequest) -> HighlightSelectionResult:
        if not request.transcript_segments:
            raise ValueError("transcript segments are required for highlight selection")
        response = self._openai_client.responses.create(
            model=self._model,
            input=_highlight_prompt(request),
            text={"format": _highlight_json_schema()},
        )
        payload = _json_response_payload(response)
        raw_highlights = payload.get("highlights")
        if not isinstance(raw_highlights, list) or not raw_highlights:
            raise ValueError("OpenAI highlight output must include highlights")
        known_segments = {segment.segment_id.value: segment for segment in request.transcript_segments}
        highlights: list[HighlightRange] = []
        seen_ids: set[str] = set()
        for index, raw in enumerate(raw_highlights, start=1):
            item = _require_mapping(raw, "highlight")
            highlight_id_value = _required_payload_text(item, "id")
            if highlight_id_value in seen_ids:
                raise ValueError("OpenAI highlight output contains duplicate highlight ids")
            seen_ids.add(highlight_id_value)
            source_range = TimestampRange(_required_payload_int(item, "start_ms"), _required_payload_int(item, "end_ms"))
            if not request.source.range.contains(source_range):
                raise ValueError("OpenAI highlight range falls outside the source media")
            segment_ids = _validated_segment_ids(item.get("segment_ids"), known_segments)
            highlights.append(
                HighlightRange(
                    highlight_id=HighlightId(highlight_id_value or f"highlight-{index:02d}"),
                    source_range=source_range,
                    title=_required_payload_text(item, "title"),
                    reason=_required_payload_text(item, "reason"),
                    source_segment_ids=segment_ids,
                )
            )
        return HighlightSelectionResult(tuple(highlights))


class OpenAIResponsesTextGenerationService:
    """Generate full transcript summary and platform copy from structured output."""

    def __init__(self, openai_client: Any, asset_store: AssetStore, model: str) -> None:
        self._openai_client = openai_client
        self._asset_store = asset_store
        self._model = model

    def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        if not request.highlights:
            raise ValueError("highlights are required for text generation")
        if not request.platform_configs and not request.caption_templates:
            raise ValueError("platform configs or caption templates are required")
        response = self._openai_client.responses.create(
            model=self._model,
            input=_text_generation_prompt(request),
            text={"format": _text_output_json_schema(request.platform_configs, request.caption_templates)},
        )
        payload = _json_response_payload(response)
        summary = _required_payload_text(payload, "full_transcript_summary")
        raw_highlights = payload.get("highlights")
        if not isinstance(raw_highlights, list):
            raise ValueError("OpenAI text output must include highlight copy")

        configs_by_id = {config.platform_id.value: config for config in request.platform_configs}
        templates_by_id = {template.template_id.value: template for template in request.caption_templates}
        highlight_ids = {highlight.highlight_id.value for highlight in request.highlights}
        outputs_by_id: dict[str, HighlightTextOutputArtifact] = {}
        for raw in raw_highlights:
            item = _require_mapping(raw, "highlight text")
            highlight_id = _required_payload_text(item, "id")
            if highlight_id not in highlight_ids:
                raise ValueError("OpenAI text output referenced an unknown highlight id")
            by_platform: dict[PlatformId, PlatformHighlightText] = {}
            if configs_by_id:
                platforms = _require_mapping(item.get("platforms"), "platform copy")
                unknown_platforms = sorted(str(platform_id) for platform_id in platforms if str(platform_id) not in configs_by_id)
                if unknown_platforms:
                    raise ValueError("OpenAI text output referenced an unknown platform id")
                for platform_id_value, config in configs_by_id.items():
                    platform_payload = _require_mapping(platforms.get(platform_id_value), "platform copy")
                    caption = _required_payload_text(platform_payload, "caption")
                    if len(caption) > config.max_caption_chars:
                        raise ValueError("OpenAI platform caption exceeds configured limit")
                    headline = str(platform_payload.get("headline", "")).strip()
                    if config.headline_required and not headline:
                        raise ValueError("OpenAI platform headline is required by platform config")
                    by_platform[config.platform_id] = PlatformHighlightText(
                        platform_id=config.platform_id,
                        headline=headline,
                        caption=caption,
                        tags=_validated_tags(platform_payload.get("tags")),
                    )
            by_caption_template: dict[CaptionTemplateId, CaptionTemplateHighlightText] = {}
            if templates_by_id:
                template_payloads = _require_mapping(item.get("caption_templates"), "caption template copy")
                unknown_templates = sorted(str(template_id) for template_id in template_payloads if str(template_id) not in templates_by_id)
                if unknown_templates:
                    raise ValueError("OpenAI text output referenced an unknown caption template id")
                for template_id_value, template in templates_by_id.items():
                    template_payload = _require_mapping(template_payloads.get(template_id_value), "caption template copy")
                    caption = _required_payload_text(template_payload, "caption")
                    by_caption_template[template.template_id] = CaptionTemplateHighlightText(
                        template_id=template.template_id,
                        template_name=template.display_name,
                        display_label=template.display_label,
                        platform_label=template.platform_label,
                        caption=caption,
                    )
            outputs_by_id[highlight_id] = HighlightTextOutputArtifact(
                highlight_id=HighlightId(highlight_id),
                by_platform=by_platform,
                by_caption_template=by_caption_template,
            )

        if set(outputs_by_id) != highlight_ids:
            raise ValueError("OpenAI text output must include copy for every highlight")
        transcript_text = " ".join(segment.text for segment in request.transcript_segments)
        artifact_payload = _full_text_artifact_payload(
            source=request.source,
            summary=summary,
            transcript_text=transcript_text,
            transcript_segments=request.transcript_segments,
            highlights=request.highlights,
            highlight_outputs_by_id=outputs_by_id,
        )
        asset_id = MediaAssetId(f"{request.job_id.value}-full-text")
        uri = self._asset_store.put_bytes(
            asset_id,
            "application/json",
            json.dumps(artifact_payload, sort_keys=True, ensure_ascii=False).encode("utf-8"),
        )
        download_url = _asset_download_url(self._asset_store, uri)
        full_output = FullTextOutputArtifact(
            asset_id=asset_id,
            uri=uri,
            transcript_text=transcript_text,
            summary=summary,
            segment_count=len(request.transcript_segments),
            download_url=download_url,
        )
        ordered_outputs = tuple(outputs_by_id[highlight.highlight_id.value] for highlight in request.highlights)
        return TextGenerationResult(full_output, ordered_outputs)



def audio_batch_asset_loader(asset_store: AssetStore) -> Callable[[AudioBatch], bytes]:
    def load(batch: AudioBatch) -> bytes:
        try:
            return asset_store.get_bytes(batch.asset_id)
        except KeyError:
            return audio_batch_file_loader(batch)

    return load


def audio_batch_file_loader(batch: AudioBatch) -> bytes:
    path = _file_uri_path(batch.uri)
    if path is None:
        raise ValueError("audio batch URI must be a local file for OpenAI transcription")
    return Path(path).read_bytes()


def _highlight_prompt(request: HighlightSelectionRequest) -> str:
    payload = {
        "task": "Select concise posting highlights from transcript segments.",
        "source": {
            "uri": request.source.original_uri,
            "filename": request.source.filename,
            "duration_ms": request.source.duration_ms,
        },
        "segments": [_segment_payload(segment) for segment in request.transcript_segments],
        "rules": [
            "Return ranges in source milliseconds.",
            "Ranges must stay inside 0..duration_ms.",
            "Every highlight must reference existing segment ids.",
        ],
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


def _text_generation_prompt(request: TextGenerationRequest) -> str:
    payload = {
        "task": "Generate a transcript summary and caption-only copy for short clips that keep the original video and audio.",
        "source": {
            "uri": request.source.original_uri,
            "filename": request.source.filename,
            "duration_ms": request.source.duration_ms,
        },
        "segments": [_segment_payload(segment) for segment in request.transcript_segments],
        "highlights": [
            {
                "id": highlight.highlight_id.value,
                "start_ms": highlight.source_range.start_ms,
                "end_ms": highlight.source_range.end_ms,
                "title": highlight.title,
                "reason": highlight.reason,
                "segment_ids": [segment_id.value for segment_id in highlight.source_segment_ids],
            }
            for highlight in request.highlights
        ],
    }
    if request.caption_templates:
        payload["caption_templates"] = [
            {
                "id": template.template_id.value,
                "display_name": template.display_name,
                "platform_label": template.platform_label,
                "display_label": template.display_label,
                "prompt": template.caption_style_prompt,
            }
            for template in request.caption_templates
        ]
    else:
        payload["platforms"] = [
            {
                "id": config.platform_id.value,
                "display_name": config.display_name,
                "prompt": config.prompt_description,
                "max_caption_chars": config.max_caption_chars,
                "headline_required": config.headline_required,
                "hashtag_style": config.hashtag_style,
            }
            for config in request.platform_configs
        ]
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


def _highlight_json_schema() -> dict[str, object]:
    return {
        "type": "json_schema",
        "name": "grand_wizard_highlight_selection",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["highlights"],
            "properties": {
                "highlights": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["id", "start_ms", "end_ms", "title", "reason", "segment_ids"],
                        "properties": {
                            "id": {"type": "string", "minLength": 1},
                            "start_ms": {"type": "integer", "minimum": 0},
                            "end_ms": {"type": "integer", "minimum": 1},
                            "title": {"type": "string", "minLength": 1},
                            "reason": {"type": "string", "minLength": 1},
                            "segment_ids": {
                                "type": "array",
                                "minItems": 1,
                                "items": {"type": "string", "minLength": 1},
                            },
                        },
                    },
                }
            },
        },
    }


def _text_output_json_schema(
    platform_configs: tuple[PlatformTextConfig, ...],
    caption_templates: tuple[CaptionStyleTemplate, ...] = (),
) -> dict[str, object]:
    platform_properties = {
        config.platform_id.value: {
            "type": "object",
            "additionalProperties": False,
            "required": ["headline", "caption", "tags"],
            "properties": {
                "headline": {"type": "string"},
                "caption": {"type": "string", "minLength": 1, "maxLength": config.max_caption_chars},
                "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 12},
            },
        }
        for config in platform_configs
    }
    template_properties = {
        template.template_id.value: {
            "type": "object",
            "additionalProperties": False,
            "required": ["caption"],
            "properties": {
                "caption": {"type": "string", "minLength": 1, "maxLength": 2_000},
            },
        }
        for template in caption_templates
    }
    highlight_required = ["id"]
    highlight_properties: dict[str, object] = {"id": {"type": "string", "minLength": 1}}
    if platform_properties:
        highlight_required.append("platforms")
        highlight_properties["platforms"] = {
            "type": "object",
            "additionalProperties": False,
            "required": [config.platform_id.value for config in platform_configs],
            "properties": platform_properties,
        }
    if template_properties:
        highlight_required.append("caption_templates")
        highlight_properties["caption_templates"] = {
            "type": "object",
            "additionalProperties": False,
            "required": [template.template_id.value for template in caption_templates],
            "properties": template_properties,
        }
    return {
        "type": "json_schema",
        "name": "grand_wizard_text_outputs",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["full_transcript_summary", "highlights"],
            "properties": {
                "full_transcript_summary": {"type": "string", "minLength": 1},
                "highlights": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": highlight_required,
                        "properties": highlight_properties,
                    },
                },
            },
        },
    }


def _json_response_payload(response: Any) -> Mapping[str, Any]:
    text = _response_text(response)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("OpenAI structured output was not valid JSON") from exc
    return _require_mapping(payload, "OpenAI structured output")


def _response_text(response: Any) -> str:
    if isinstance(response, Mapping):
        output_text = response.get("output_text")
    else:
        output_text = getattr(response, "output_text", None)
    if isinstance(output_text, str) and output_text.strip():
        return output_text

    output = response.get("output") if isinstance(response, Mapping) else getattr(response, "output", None)
    if isinstance(output, list):
        chunks: list[str] = []
        for item in output:
            content = item.get("content") if isinstance(item, Mapping) else getattr(item, "content", None)
            if not isinstance(content, list):
                continue
            for part in content:
                text = part.get("text") if isinstance(part, Mapping) else getattr(part, "text", None)
                if isinstance(text, str):
                    chunks.append(text)
        if chunks:
            return "".join(chunks)
    raise ValueError("OpenAI structured output did not include response text")


def _segment_payload(segment: TranscriptSegment) -> dict[str, object]:
    return {
        "id": segment.segment_id.value,
        "start_ms": segment.source_range.start_ms,
        "end_ms": segment.source_range.end_ms,
        "text": segment.text,
        "confidence": segment.confidence,
    }

def _full_text_artifact_payload(
    *,
    source: MediaSource,
    summary: str,
    transcript_text: str,
    transcript_segments: tuple[TranscriptSegment, ...],
    highlights: tuple[HighlightRange, ...],
    highlight_outputs_by_id: Mapping[str, HighlightTextOutputArtifact],
) -> dict[str, object]:
    return {
        "source_uri": source.original_uri,
        "summary": summary,
        "transcript_text": transcript_text,
        "segments": [_segment_payload(segment) for segment in transcript_segments],
        "highlights": [
            {
                "id": highlight.highlight_id.value,
                "start_ms": highlight.source_range.start_ms,
                "end_ms": highlight.source_range.end_ms,
                "title": highlight.title,
                "reason": highlight.reason,
                "segment_ids": [segment_id.value for segment_id in highlight.source_segment_ids],
            }
            for highlight in highlights
        ],
        "platform_copy": {
            highlight_id: {
                platform_id.value: to_primitive(platform_text)
                for platform_id, platform_text in output.by_platform.items()
            }
            for highlight_id, output in highlight_outputs_by_id.items()
        },
        "caption_template_copy": {
            highlight_id: {
                template_id.value: to_primitive(template_text)
                for template_id, template_text in output.by_caption_template.items()
            }
            for highlight_id, output in highlight_outputs_by_id.items()
        },
    }


def _validated_segment_ids(value: object, known_segments: Mapping[str, TranscriptSegment]) -> tuple[TranscriptSegmentId, ...]:
    if not isinstance(value, list) or not value:
        raise ValueError("OpenAI highlight output must reference transcript segments")
    segment_ids: list[TranscriptSegmentId] = []
    for item in value:
        if not isinstance(item, str) or not item.strip() or item.strip() not in known_segments:
            raise ValueError("OpenAI highlight output referenced an unknown transcript segment")
        segment_ids.append(TranscriptSegmentId(item.strip()))
    return tuple(segment_ids)


def _validated_tags(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError("OpenAI platform tags must be a list")
    tags: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError("OpenAI platform tags must be strings")
        tag = item.strip()
        if tag:
            tags.append(tag)
    return tuple(tags)


def _require_mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be an object")
    return value


def _required_payload_text(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"OpenAI output field {key} must be a non-empty string")
    return value.strip()


def _required_payload_int(payload: Mapping[str, Any], key: str) -> int:
    value = payload.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"OpenAI output field {key} must be an integer")
    return value


def _parse_gs_uri(uri: str) -> tuple[str, str] | None:
    if not uri.startswith("gs://"):
        return None
    without_scheme = uri[5:]
    bucket, separator, blob = without_scheme.partition("/")
    if not separator or not bucket.strip() or not blob.strip():
        return None
    return bucket.strip(), blob.strip()

def _asset_download_url(asset_store: Any, uri: str) -> str | None:
    download_url = getattr(asset_store, "download_url", None)
    try:
        raw_url = download_url(uri) if callable(download_url) else uri
    except Exception:
        return None
    if not isinstance(raw_url, str):
        return None
    candidate = raw_url.strip()
    if candidate.startswith(("http://", "https://", "file://", "local://")):
        return candidate
    return None


def _file_uri_path(uri: str | None) -> str | None:
    if uri is None or not uri.startswith("file://"):
        return None
    return uri[7:]

def _temp_asset_filename(asset_id: MediaAssetId, suffix: str) -> str:
    digest = hashlib.sha256(asset_id.value.encode("utf-8")).hexdigest()[:12]
    stem = _safe_filename(asset_id.value)[:80].strip("-") or "asset"
    return f"{stem}-{digest}{suffix}"


def _seconds(milliseconds: int) -> str:
    return f"{milliseconds / 1000:.3f}"


def _require_non_empty_file(path: Path, label: str) -> None:
    if not path.is_file() or path.stat().st_size <= 0:
        raise ValueError(f"{label} was not written")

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
        download_url = _asset_download_url(self._asset_store, uri)
        return RenderedClipAsset(
            asset_id=asset_id,
            highlight_id=highlight.highlight_id,
            source_range=highlight.source_range,
            uri=uri,
            filename=_rendered_clip_filename(request.source.filename, highlight.highlight_id),
            content_type="video/mp4",
            byte_size=max(1, highlight.source_range.duration_ms * 12),
            video_codec="source",
            audio_codec="source",
            download_url=download_url,
        )

    def attach_narration(self, request: AttachNarrationRequest) -> RenderedClipAsset:
        asset_id = MediaAssetId(f"{request.clip.asset_id.value}-narrated")
        payload = f"narrated:{request.clip.asset_id.value}:{request.narration.asset_id.value}".encode()
        uri = self._asset_store.put_bytes(asset_id, request.clip.content_type, payload)
        download_url = _asset_download_url(self._asset_store, uri)
        return replace(
            request.clip,
            asset_id=asset_id,
            uri=uri,
            filename=request.clip.filename.replace(".mp4", "-narrated.mp4"),
            byte_size=request.clip.byte_size + len(request.narration.script.encode()),
            audio_codec="aac+narration",
            narration_asset_id=request.narration.asset_id,
            download_url=download_url,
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
    def __init__(self, asset_store: AssetStore) -> None:
        self._asset_store = asset_store

    def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        if not request.platform_configs and not request.caption_templates:
            raise ValueError("platform configs or caption templates are required")
        transcript_text = " ".join(segment.text for segment in request.transcript_segments)
        summary = f"{request.source.filename}: {len(request.highlights)} highlight selected from {len(request.transcript_segments)} transcript segments."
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
            by_caption_template: dict[CaptionTemplateId, CaptionTemplateHighlightText] = {}
            for template in request.caption_templates:
                by_caption_template[template.template_id] = CaptionTemplateHighlightText(
                    template_id=template.template_id,
                    template_name=template.display_name,
                    display_label=template.display_label,
                    platform_label=template.platform_label,
                    caption=self._caption_for(template.caption_style_prompt, highlight, 2_000),
                )
            highlight_outputs.append(
                HighlightTextOutputArtifact(
                    highlight_id=highlight.highlight_id,
                    by_platform=by_platform,
                    by_caption_template=by_caption_template,
                )
            )
        outputs_by_id = {output.highlight_id.value: output for output in highlight_outputs}
        asset_id = MediaAssetId(f"{request.job_id.value}-full-text")
        uri = self._asset_store.put_bytes(
            asset_id,
            "application/json",
            json.dumps(
                _full_text_artifact_payload(
                    source=request.source,
                    summary=summary,
                    transcript_text=transcript_text,
                    transcript_segments=request.transcript_segments,
                    highlights=request.highlights,
                    highlight_outputs_by_id=outputs_by_id,
                ),
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8"),
        )
        full_output = FullTextOutputArtifact(
            asset_id=asset_id,
            uri=uri,
            transcript_text=transcript_text,
            summary=summary,
            segment_count=len(request.transcript_segments),
            download_url=_asset_download_url(self._asset_store, uri),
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
