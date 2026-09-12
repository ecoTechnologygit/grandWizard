from __future__ import annotations

from enum import Enum
from typing import Any, Mapping

from .domain import (
    AccountPackage,
    AccountPackageId,
    DEFAULT_ACCOUNT_ID,
    AudioBatch,
    CaptionStyleTemplate,
    CaptionTemplateHighlightText,
    CaptionTemplateId,
    ClipJob,
    ClipTimingVerification,
    ClipJobId,
    ClipJobState,
    DeliveryManifest,
    FullTextOutputArtifact,
    HighlightId,
    HighlightRange,
    HighlightTextOutputArtifact,
    JobStateEvent,
    MediaAssetId,
    MediaSource,
    MediaSourceId,
    PlatformHighlightText,
    PlatformId,
    RenderedClipAsset,
    PublishingPreset,
    StageTiming,
    TimestampRange,
    TranscriptSegment,
    TranscriptSegmentId,
    TranscriptWord,
    VideoStyle,
    _Identifier,
)
from .settings import RuntimeSettings


def to_primitive(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, _Identifier):
        return value.value
    if isinstance(value, RuntimeSettings):
        return value.safe_config_payload()
    if hasattr(value, "__dataclass_fields__"):
        return {field: to_primitive(getattr(value, field)) for field in value.__dataclass_fields__}
    if isinstance(value, Mapping):
        return {to_primitive(key): to_primitive(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [to_primitive(item) for item in value]
    if isinstance(value, list):
        return [to_primitive(item) for item in value]
    return value


def decode_account_package(payload: Mapping[str, Any]) -> AccountPackage:
    return AccountPackage(
        account_id=AccountPackageId(_str(payload, "account_id")),
        owner_id=_str(payload, "owner_id"),
        display_name=_str(payload, "display_name"),
        niche=_optional_str(payload, "niche") or "",
        created_at=_optional_str(payload, "created_at"),
        updated_at=_optional_str(payload, "updated_at"),
    )


def decode_clip_job(payload: Mapping[str, Any]) -> ClipJob:
    full_text_output = _decode_full_text_output(payload.get("full_text_output"))
    highlight_text_outputs = tuple(
        _decode_highlight_text_output(item) for item in _list(payload, "highlight_text_outputs")
    )
    selected_caption_templates = tuple(
        decode_caption_template(_ensure_mapping(item))
        for item in _optional_list(payload, "selected_caption_templates")
    )
    return ClipJob(
        job_id=ClipJobId(_str(payload, "job_id")),
        owner_id=_str(payload, "owner_id"),
        source=_decode_media_source(_mapping(payload, "source")),
        state=ClipJobState(_str(payload, "state")),
        state_history=tuple(_decode_state_event(item) for item in _list(payload, "state_history")),
        audio_batches=tuple(_decode_audio_batch(item) for item in _list(payload, "audio_batches")),
        transcript_segments=tuple(_decode_transcript_segment(item) for item in _list(payload, "transcript_segments")),
        highlights=tuple(_decode_highlight(item) for item in _list(payload, "highlights")),
        rendered_clips=tuple(_decode_rendered_clip(item) for item in _list(payload, "rendered_clips")),
        full_text_output=full_text_output,
        highlight_text_outputs=highlight_text_outputs,
        selected_caption_templates=selected_caption_templates,
        delivery=_decode_delivery(payload.get("delivery")),
        failure_reason=payload.get("failure_reason"),
        stage_timings=tuple(_decode_stage_timing(item) for item in _optional_list(payload, "stage_timings")),
        account_id=_optional_str(payload, "account_id") or DEFAULT_ACCOUNT_ID,
        selected_publishing_presets=tuple(
            decode_publishing_preset(_ensure_mapping(item))
            for item in _optional_list(payload, "selected_publishing_presets")
        ),
    )


def _decode_media_source(payload: Mapping[str, Any]) -> MediaSource:
    return MediaSource(
        source_id=MediaSourceId(_str(payload, "source_id")),
        original_uri=_str(payload, "original_uri"),
        filename=_str(payload, "filename"),
        duration_ms=_int(payload, "duration_ms"),
        content_type=_str(payload, "content_type"),
    )


def _decode_timestamp_range(payload: Mapping[str, Any]) -> TimestampRange:
    return TimestampRange(start_ms=_int(payload, "start_ms"), end_ms=_int(payload, "end_ms"))


def _decode_audio_batch(payload: Mapping[str, Any]) -> AudioBatch:
    return AudioBatch(
        asset_id=MediaAssetId(_str(payload, "asset_id")),
        source_range=_decode_timestamp_range(_mapping(payload, "source_range")),
        uri=_str(payload, "uri"),
        sample_rate_hz=_int(payload, "sample_rate_hz"),
    )


def _decode_transcript_segment(payload: Mapping[str, Any]) -> TranscriptSegment:
    return TranscriptSegment(
        segment_id=TranscriptSegmentId(_str(payload, "segment_id")),
        source_range=_decode_timestamp_range(_mapping(payload, "source_range")),
        text=_str(payload, "text"),
        confidence=float(payload["confidence"]),
        words=tuple(
            TranscriptWord(
                source_range=_decode_timestamp_range(_mapping(_ensure_mapping(word), "source_range")),
                text=_str(_ensure_mapping(word), "text"),
            )
            for word in _optional_list(payload, "words")
        ),
    )


def _decode_highlight(payload: Mapping[str, Any]) -> HighlightRange:
    return HighlightRange(
        highlight_id=HighlightId(_str(payload, "highlight_id")),
        source_range=_decode_timestamp_range(_mapping(payload, "source_range")),
        title=_str(payload, "title"),
        reason=_str(payload, "reason"),
        source_segment_ids=tuple(TranscriptSegmentId(str(item)) for item in _list(payload, "source_segment_ids")),
        publishing_preset_id=_optional_str(payload, "publishing_preset_id"),
        edit_ranges=tuple(
            _decode_timestamp_range(_ensure_mapping(item)) for item in _optional_list(payload, "edit_ranges")
        ),
    )


def _decode_rendered_clip(payload: Mapping[str, Any]) -> RenderedClipAsset:
    narration_asset_id = payload.get("narration_asset_id")
    return RenderedClipAsset(
        asset_id=MediaAssetId(_str(payload, "asset_id")),
        highlight_id=HighlightId(_str(payload, "highlight_id")),
        source_range=_decode_timestamp_range(_mapping(payload, "source_range")),
        uri=_str(payload, "uri"),
        filename=_str(payload, "filename"),
        content_type=_str(payload, "content_type"),
        byte_size=_int(payload, "byte_size"),
        video_codec=_str(payload, "video_codec"),
        audio_codec=_str(payload, "audio_codec"),
        narration_asset_id=MediaAssetId(str(narration_asset_id)) if narration_asset_id else None,
        download_url=str(payload["download_url"]) if payload.get("download_url") else None,
        timing_verification=_decode_clip_timing(payload.get("timing_verification")),
        publishing_preset_id=_optional_str(payload, "publishing_preset_id"),
        edit_ranges=tuple(
            _decode_timestamp_range(_ensure_mapping(item)) for item in _optional_list(payload, "edit_ranges")
        ),
        subtitle_uri=_optional_str(payload, "subtitle_uri"),
        subtitle_download_url=_optional_str(payload, "subtitle_download_url"),
    )

def _decode_stage_timing(payload: object) -> StageTiming:
    mapping = _ensure_mapping(payload)
    return StageTiming(
        stage=ClipJobState(_str(mapping, "stage")),
        started_at=_str(mapping, "started_at"),
        completed_at=_str(mapping, "completed_at"),
        duration_ms=_int(mapping, "duration_ms"),
        status=_str(mapping, "status"),
        error=_optional_str(mapping, "error"),
    )


def _decode_clip_timing(payload: object) -> ClipTimingVerification | None:
    if payload is None:
        return None
    mapping = _ensure_mapping(payload)
    return ClipTimingVerification(
        measured_duration_ms=_float(mapping, "measured_duration_ms"),
        duration_offset_ms=_float(mapping, "duration_offset_ms"),
        video_start_offset_ms=_optional_float(mapping, "video_start_offset_ms"),
        video_end_offset_ms=_optional_float(mapping, "video_end_offset_ms"),
        audio_start_offset_ms=_optional_float(mapping, "audio_start_offset_ms"),
        audio_end_offset_ms=_optional_float(mapping, "audio_end_offset_ms"),
        max_audio_video_boundary_skew_ms=_optional_float(mapping, "max_audio_video_boundary_skew_ms"),
        stream_duration_mismatch_ms=_optional_float(mapping, "stream_duration_mismatch_ms"),
        tolerance_ms=_int(mapping, "tolerance_ms"),
        verified=_bool(mapping, "verified"),
        verification_method=_optional_str(mapping, "verification_method") or "source_boundary",
    )



def _decode_full_text_output(payload: object) -> FullTextOutputArtifact | None:
    if payload is None:
        return None
    mapping = _ensure_mapping(payload)
    return FullTextOutputArtifact(
        asset_id=MediaAssetId(_str(mapping, "asset_id")),
        uri=_str(mapping, "uri"),
        transcript_text=_str(mapping, "transcript_text"),
        summary=_str(mapping, "summary"),
        segment_count=_int(mapping, "segment_count"),
        download_url=str(mapping["download_url"]) if mapping.get("download_url") else None,
    )


def _decode_highlight_text_output(payload: Mapping[str, Any]) -> HighlightTextOutputArtifact:
    by_platform = {}
    for key, value in _optional_mapping(payload, "by_platform").items():
        text = _decode_platform_highlight_text(_ensure_mapping(value), PlatformId(str(key)))
        by_platform[text.platform_id] = text
    by_caption_template = {}
    for key, value in _optional_mapping(payload, "by_caption_template").items():
        text = _decode_caption_template_highlight_text(_ensure_mapping(value), CaptionTemplateId(str(key)))
        by_caption_template[text.template_id] = text
    return HighlightTextOutputArtifact(
        highlight_id=HighlightId(_str(payload, "highlight_id")),
        by_platform=by_platform,
        by_caption_template=by_caption_template,
    )


def _decode_platform_highlight_text(payload: Mapping[str, Any], fallback_platform_id: PlatformId) -> PlatformHighlightText:
    platform_id = PlatformId(str(payload.get("platform_id") or fallback_platform_id.value))
    return PlatformHighlightText(
        platform_id=platform_id,
        headline=_str(payload, "headline"),
        caption=_str(payload, "caption"),
        tags=tuple(str(item) for item in _list(payload, "tags")),
    )

def _decode_caption_template_highlight_text(
    payload: Mapping[str, Any],
    fallback_template_id: CaptionTemplateId,
) -> CaptionTemplateHighlightText:
    template_id = CaptionTemplateId(str(payload.get("template_id") or fallback_template_id.value))
    return CaptionTemplateHighlightText(
        template_id=template_id,
        template_name=_str(payload, "template_name"),
        display_label=_str(payload, "display_label"),
        platform_label=_str(payload, "platform_label"),
        caption=_str(payload, "caption"),
    )


def decode_caption_template(payload: Mapping[str, Any]) -> CaptionStyleTemplate:
    return CaptionStyleTemplate(
        template_id=CaptionTemplateId(_str(payload, "template_id")),
        owner_id=_str(payload, "owner_id"),
        display_name=_str(payload, "display_name"),
        platform_label=_str(payload, "platform_label"),
        caption_style_prompt=_str(payload, "caption_style_prompt"),
        display_label=_str(payload, "display_label"),
        created_at=str(payload["created_at"]) if payload.get("created_at") else None,
        updated_at=str(payload["updated_at"]) if payload.get("updated_at") else None,
    )


def decode_publishing_preset(payload: Mapping[str, Any]) -> PublishingPreset:
    style = _mapping(payload, "video_style")
    template_id = _optional_str(payload, "caption_template_id")
    return PublishingPreset(
        preset_id=_str(payload, "preset_id"),
        owner_id=_str(payload, "owner_id"),
        display_name=_str(payload, "display_name"),
        platform_id=PlatformId(_str(payload, "platform_id")),
        video_style=VideoStyle(
            style_id=_str(style, "style_id"),
            display_name=_str(style, "display_name"),
            description=_str(style, "description"),
            min_duration_ms=_int(style, "min_duration_ms"),
            max_duration_ms=_int(style, "max_duration_ms"),
            layout=_str(style, "layout"),
            pacing=_str(style, "pacing"),
        ),
        subtitle_style=_str(payload, "subtitle_style"),
        caption_style_prompt=_str(payload, "caption_style_prompt"),
        max_caption_chars=_int(payload, "max_caption_chars"),
        caption_template_id=CaptionTemplateId(template_id) if template_id else None,
        is_builtin=bool(payload.get("is_builtin", False)),
        created_at=_optional_str(payload, "created_at"),
        updated_at=_optional_str(payload, "updated_at"),
    )


def _decode_delivery(payload: object) -> DeliveryManifest | None:
    if payload is None:
        return None
    mapping = _ensure_mapping(payload)
    full_text_output = _decode_full_text_output(mapping.get("full_text_output"))
    if full_text_output is None:
        raise ValueError("delivery full_text_output is required")
    return DeliveryManifest(
        clip_assets=tuple(_decode_rendered_clip(item) for item in _list(mapping, "clip_assets")),
        full_text_output=full_text_output,
        highlight_text_outputs=tuple(
            _decode_highlight_text_output(item) for item in _list(mapping, "highlight_text_outputs")
        ),
        publishing_presets=tuple(
            decode_publishing_preset(_ensure_mapping(item))
            for item in _optional_list(mapping, "publishing_presets")
        ),
    )


def _decode_state_event(payload: Mapping[str, Any]) -> JobStateEvent:
    return JobStateEvent(state=ClipJobState(_str(payload, "state")), step=_int(payload, "step"))


def _mapping(payload: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    return _ensure_mapping(payload[key])

def _optional_mapping(payload: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = payload.get(key)
    if value is None:
        return {}
    return _ensure_mapping(value)




def _list(payload: Mapping[str, Any], key: str) -> list[Any]:
    value = payload[key]
    if not isinstance(value, list):
        raise ValueError(f"{key} must be a list")
    return value

def _optional_list(payload: Mapping[str, Any], key: str) -> list[Any]:
    value = payload.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{key} must be a list")
    return value



def _str(payload: Mapping[str, Any], key: str) -> str:
    value = payload[key]
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    return value



def _optional_str(payload: Mapping[str, Any], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string when provided")
    return value

def _int(payload: Mapping[str, Any], key: str) -> int:
    value = payload[key]
    if not isinstance(value, int):
        raise ValueError(f"{key} must be an integer")
    return value

def _float(payload: Mapping[str, Any], key: str) -> float:
    value = payload[key]
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{key} must be a number")
    return float(value)


def _optional_float(payload: Mapping[str, Any], key: str) -> float | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{key} must be a number when provided")
    return float(value)


def _bool(payload: Mapping[str, Any], key: str) -> bool:
    value = payload[key]
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be a boolean")
    return value


def _ensure_mapping(value: object) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("expected object payload")
    return value
