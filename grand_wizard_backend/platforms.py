from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator, Mapping

from .domain import PlatformId, PlatformTextConfig


@dataclass(frozen=True, slots=True)
class PlatformRegistry:
    """Configuration-only registry for platform-specific copy generation."""

    _configs: Mapping[PlatformId, PlatformTextConfig]

    @classmethod
    def from_configs(cls, configs: Iterable[PlatformTextConfig]) -> "PlatformRegistry":
        items = tuple(configs)
        if not items:
            raise ValueError("at least one platform config is required")
        return cls({config.platform_id: config for config in items})

    def get(self, platform_id: PlatformId) -> PlatformTextConfig:
        return self._configs[platform_id]

    def configs(self) -> tuple[PlatformTextConfig, ...]:
        return tuple(self._configs.values())

    def with_config(self, config: PlatformTextConfig) -> "PlatformRegistry":
        updated = dict(self._configs)
        updated[config.platform_id] = config
        return PlatformRegistry(updated)

    def __iter__(self) -> Iterator[PlatformTextConfig]:
        return iter(self._configs.values())


def default_platform_registry() -> PlatformRegistry:
    return PlatformRegistry.from_configs(
        (
            PlatformTextConfig(
                platform_id=PlatformId("tiktok"),
                display_name="TikTok",
                prompt_description="Write a short high-energy caption that foregrounds the hook and keeps the first line punchy.",
                max_caption_chars=220,
                headline_required=True,
                hashtag_style="3-5 concise discovery tags",
            ),
            PlatformTextConfig(
                platform_id=PlatformId("instagram_reels"),
                display_name="Instagram Reels",
                prompt_description="Write polished creator copy with a clear payoff, one call to action, and skimmable formatting.",
                max_caption_chars=400,
                headline_required=True,
                hashtag_style="5-8 mixed niche and broad tags",
            ),
            PlatformTextConfig(
                platform_id=PlatformId("youtube_shorts"),
                display_name="YouTube Shorts",
                prompt_description="Write searchable title-first copy with the core moment and plain-language context.",
                max_caption_chars=300,
                headline_required=True,
                hashtag_style="2-4 search-friendly tags",
            ),
        )
    )
