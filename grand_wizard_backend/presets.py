from __future__ import annotations

from typing import Any, Callable

from .adapters import _safe_generated_path_segment, _safe_path_segment, _snapshot_updated_at, _template_name_key
from .domain import PlatformId, PublishingPreset, VideoStyle
from .serialization import decode_publishing_preset, to_primitive


DEFAULT_PUBLISHING_PRESET_IDS = ("instagram-clean-insight", "tiktok-fast-insight")

_VIDEO_STYLES = (
    VideoStyle(
        style_id="clean-insight",
        display_name="Clean Insight",
        description="One complete insight, naturally paced. Editorial target: 30–60 seconds. Use a vertical speaker crop only with reliable face framing; otherwise fit the full source without cropping content.",
        min_duration_ms=30_000,
        max_duration_ms=60_000,
        layout="speaker",
        pacing="natural",
    ),
    VideoStyle(
        style_id="mini-lesson",
        display_name="Mini Lesson",
        description="A short practical lesson with its necessary steps. Editorial target: 35–75 seconds. Fit the full source in a vertical frame so demonstrations and on-screen material remain visible.",
        min_duration_ms=35_000,
        max_duration_ms=75_000,
        layout="fit",
        pacing="natural",
    ),
    VideoStyle(
        style_id="quote-context",
        display_name="Quote & Context",
        description="An exact spoken quote with enough context to preserve its meaning. Editorial target: 20–45 seconds. Use a vertical speaker crop only with reliable face framing; otherwise fit the full source.",
        min_duration_ms=20_000,
        max_duration_ms=45_000,
        layout="speaker",
        pacing="natural",
    ),
    VideoStyle(
        style_id="fast-insight",
        display_name="Fast Insight",
        description="A complete conversational takeaway with conservative pause tightening. Editorial target: 20–45 seconds. Use a vertical speaker crop only with reliable face framing; otherwise fit the full source.",
        min_duration_ms=20_000,
        max_duration_ms=45_000,
        layout="speaker",
        pacing="tight",
    ),
    VideoStyle(
        style_id="searchable-answer",
        display_name="Searchable Answer",
        description="A real question and its self-contained answer, naturally paced. Editorial target: 25–60 seconds. Fit the full source in a vertical frame to retain demonstrations and other visual context.",
        min_duration_ms=25_000,
        max_duration_ms=60_000,
        layout="fit",
        pacing="natural",
    ),
    VideoStyle(
        style_id="story-interview",
        display_name="Story / Interview",
        description="A coherent story or interview exchange with setup and payoff intact. Editorial target: 45–90 seconds. Use a vertical speaker crop only with reliable face framing; otherwise fit the full source, preserving multiple speakers.",
        min_duration_ms=45_000,
        max_duration_ms=90_000,
        layout="speaker",
        pacing="story",
    ),
    VideoStyle(
        style_id="source-original",
        display_name="Source Original",
        description="A naturally paced highlight in the original source framing and aspect ratio. Editorial target: 30–90 seconds; no vertical crop. Subtitle appearance is controlled separately by the pairing.",
        min_duration_ms=30_000,
        max_duration_ms=90_000,
        layout="source",
        pacing="natural",
    ),
)

_CAPTION_GUARDRAILS = (
    " Preserve the actual clip's meaning and qualifications. Use only facts supported by this clip; "
    "do not import unrelated context, invent hooks, fabricate quotes, or imply events not shown. "
    "Hashtags are optional: use zero to three relevant hashtags only when useful. "
    "The character budget is an editorial target, not a claim about the platform's upload limits."
)

_PRESET_PROFILES = (
    (
        "instagram-clean-insight", "IG Clean Insight", "instagram_reels", "clean-insight", "clean", 1800,
        "Write an Instagram caption that states the insight's practical value and a few grounded takeaways. Keep it readable and proportionate to the clip; do not pad to the character budget.",
    ),
    (
        "instagram-mini-lesson", "IG Mini Lesson", "instagram_reels", "mini-lesson", "step", 1800,
        "Write a short, practical Instagram guide to the lesson in this clip. Present only the steps actually explained and preserve important caveats; do not invent missing steps.",
    ),
    (
        "instagram-quote-context", "IG Quote & Context", "instagram_reels", "quote-context", "editorial", 1800,
        "Write an Instagram caption around an exact quote spoken in this clip, followed by the context needed to interpret it accurately. Copy quoted words exactly; if no suitable direct quote is present, summarize without quotation marks.",
    ),
    (
        "tiktok-fast-insight", "TikTok Fast Insight", "tiktok", "fast-insight", "bold", 400,
        "Write a brief, conversational TikTok caption focused on the clip's concrete takeaway. Lead with the real idea, not a manufactured curiosity gap or exaggerated claim.",
    ),
    (
        "tiktok-searchable-answer", "TikTok Searchable Answer", "tiktok", "searchable-answer", "clean", 400,
        "Write a TikTok caption as a natural question this clip actually answers, followed by a concise, accurate answer. Use ordinary topic language, not keyword stuffing; do not suggest the speaker asked a question they did not ask.",
    ),
    (
        "tiktok-story-interview", "TikTok Story / Interview", "tiktok", "story-interview", "narrative", 400,
        "Write a concise TikTok caption that accurately sets up the story or interview exchange in this clip. Preserve who did or said what and the sequence of events, without invented suspense or misleading omissions.",
    ),
    (
        "source-original", "Source Original / X", "x", "source-original", "none", 280,
        "Write concise, factual copy for X describing the source-format highlight. Keep the central point and essential qualification; do not add promotional filler or unsupported claims.",
    ),
)

_BUILTIN_PRESET_IDS = frozenset(profile[0] for profile in _PRESET_PROFILES)


def video_styles() -> tuple[VideoStyle, ...]:
    return _VIDEO_STYLES


def get_video_style(style_id: str) -> VideoStyle:
    for style in _VIDEO_STYLES:
        if style.style_id == style_id:
            return style
    raise ValueError("unknown video_style_id")


def subtitle_styles() -> tuple[dict[str, str], ...]:
    return (
        {"style_id": "none", "display_name": "None", "description": "No burned-in subtitles."},
        {"style_id": "clean", "display_name": "Clean", "description": "Readable, restrained subtitles with clear contrast."},
        {"style_id": "bold", "display_name": "Bold", "description": "High-contrast, prominent subtitles for a short conversational clip."},
        {"style_id": "step", "display_name": "Step", "description": "Structured, readable subtitles for a practical explanation; spoken content is not rewritten."},
        {"style_id": "editorial", "display_name": "Editorial", "description": "Restrained quotation-friendly subtitles preserving the exact spoken words."},
        {"style_id": "narrative", "display_name": "Narrative", "description": "Readable subtitles paced for a story or interview exchange."},
    )


def default_publishing_presets(owner_id: str) -> tuple[PublishingPreset, ...]:
    return tuple(
        PublishingPreset(
            preset_id=preset_id,
            owner_id=owner_id.strip(),
            display_name=display_name,
            platform_id=PlatformId(platform_id),
            video_style=get_video_style(style_id),
            subtitle_style=subtitle_style,
            caption_style_prompt=prompt + _CAPTION_GUARDRAILS,
            max_caption_chars=max_caption_chars,
            is_builtin=True,
        )
        for preset_id, display_name, platform_id, style_id, subtitle_style, max_caption_chars, prompt in _PRESET_PROFILES
    )


def _require_custom_preset(preset: PublishingPreset) -> None:
    if preset.is_builtin or preset.preset_id in _BUILTIN_PRESET_IDS:
        raise ValueError("built-in publishing presets are immutable; save a custom copy instead")


class LocalPublishingPresetStore:
    def __init__(self) -> None:
        self._presets: dict[tuple[str, str], PublishingPreset] = {}
        self._save_order: dict[tuple[str, str], int] = {}
        self._next_save_order = 0

    def create(self, preset: PublishingPreset) -> PublishingPreset:
        _require_custom_preset(preset)
        key = (preset.owner_id.strip(), preset.preset_id)
        if key in self._presets:
            raise ValueError("publishing preset id already exists")
        self._raise_duplicate_name(preset)
        self._next_save_order += 1
        self._presets[key] = preset
        self._save_order[key] = self._next_save_order
        return preset

    def list(self, owner_id: str) -> tuple[PublishingPreset, ...]:
        owner = owner_id.strip()
        presets = ((key, preset) for key, preset in self._presets.items() if key[0] == owner)
        return tuple(preset for key, preset in sorted(presets, key=lambda item: self._save_order.get(item[0], 0)))

    def get(self, owner_id: str, preset_id: str) -> PublishingPreset:
        try:
            return self._presets[(owner_id.strip(), preset_id)]
        except KeyError as exc:
            raise KeyError("publishing preset not found") from exc

    def update(self, preset: PublishingPreset) -> PublishingPreset:
        _require_custom_preset(preset)
        key = (preset.owner_id.strip(), preset.preset_id)
        if key not in self._presets:
            raise KeyError("publishing preset not found")
        self._raise_duplicate_name(preset, ignore_preset_id=preset.preset_id)
        self._presets[key] = preset
        return preset

    def delete(self, owner_id: str, preset_id: str) -> None:
        key = (owner_id.strip(), preset_id)
        if key not in self._presets:
            raise KeyError("publishing preset not found")
        del self._presets[key]
        self._save_order.pop(key, None)

    def _raise_duplicate_name(self, preset: PublishingPreset, *, ignore_preset_id: str | None = None) -> None:
        owner = preset.owner_id.strip()
        name_key = _template_name_key(preset.display_name)
        for (existing_owner, existing_id), existing in self._presets.items():
            if existing_owner != owner or existing_id == ignore_preset_id:
                continue
            if _template_name_key(existing.display_name) == name_key:
                raise ValueError("publishing preset display_name already exists")


class FirebasePublishingPresetStore:
    """Firestore-shaped owner-private custom publishing preset persistence."""

    def __init__(
        self,
        client: Any,
        decoder: Callable[[dict[str, Any]], PublishingPreset] = decode_publishing_preset,
    ) -> None:
        self._firestore_client = client
        self._decoder = decoder

    def create(self, preset: PublishingPreset) -> PublishingPreset:
        _require_custom_preset(preset)
        self._ensure_no_duplicate_name(preset)
        document = self._document(preset.owner_id, preset.preset_id)
        if document.get().to_dict() is not None:
            raise ValueError("publishing preset id already exists")
        document.set(to_primitive(preset))
        return preset

    def list(self, owner_id: str) -> tuple[PublishingPreset, ...]:
        owner = owner_id.strip()
        query = self._firestore_client.collection("publishing_presets").where("owner_id", "==", owner)
        snapshots = sorted(query.stream(), key=_snapshot_updated_at)
        presets = []
        for snapshot in snapshots:
            data = snapshot.to_dict()
            if data is not None and data.get("owner_id") == owner:
                presets.append(self._decoder(data))
        return tuple(presets)

    def get(self, owner_id: str, preset_id: str) -> PublishingPreset:
        data = self._document(owner_id, preset_id).get().to_dict()
        if data is None or data.get("owner_id") != owner_id.strip() or data.get("preset_id") != preset_id:
            raise KeyError("publishing preset not found")
        return self._decoder(data)

    def update(self, preset: PublishingPreset) -> PublishingPreset:
        _require_custom_preset(preset)
        self.get(preset.owner_id, preset.preset_id)
        self._ensure_no_duplicate_name(preset, ignore_preset_id=preset.preset_id)
        self._document(preset.owner_id, preset.preset_id).set(to_primitive(preset))
        return preset

    def delete(self, owner_id: str, preset_id: str) -> None:
        self.get(owner_id, preset_id)
        self._document(owner_id, preset_id).delete()

    def _document(self, owner_id: str, preset_id: str) -> Any:
        return self._firestore_client.collection("publishing_presets").document(
            f"{_safe_path_segment(owner_id, 'owner')}__{_safe_generated_path_segment(preset_id)}"
        )

    def _ensure_no_duplicate_name(self, preset: PublishingPreset, *, ignore_preset_id: str | None = None) -> None:
        name_key = _template_name_key(preset.display_name)
        for existing in self.list(preset.owner_id):
            if existing.preset_id == ignore_preset_id:
                continue
            if _template_name_key(existing.display_name) == name_key:
                raise ValueError("publishing preset display_name already exists")
