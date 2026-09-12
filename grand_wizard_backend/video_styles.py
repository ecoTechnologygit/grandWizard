from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from threading import local
from pathlib import Path
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL import ImageFont

from .domain import HighlightRange, PublishingPreset, TimestampRange, TranscriptSegment, TranscriptWord


FONT_DIRECTORY = Path(__file__).with_name("fonts")
_FONT_CACHE = local()
PORTRAIT_FIT_FILTER = (
    "scale=w='min(1080,trunc(1920*dar/2)*2)':h='min(1920,trunc(1080/dar/2)*2)',setsar=1,"
    "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x111318"
)


def edit_ranges(highlight: HighlightRange) -> tuple[TimestampRange, ...]:
    ranges = highlight.edit_ranges or (highlight.source_range,)
    previous_end = highlight.source_range.start_ms
    for interval in ranges:
        if not highlight.source_range.contains(interval) or interval.start_ms < previous_end:
            raise ValueError("edit ranges must be ordered, disjoint and contained in the highlight")
        previous_end = interval.end_ms
    return ranges


def _tokens(text: str) -> str:
    return "".join(character.casefold() for character in text if character.isalnum())


def has_complete_word_timings(segment: TranscriptSegment) -> bool:
    return bool(segment.words) and _tokens(segment.text) == _tokens(" ".join(word.text for word in segment.words))


_SENTENCE_ABBREVIATIONS = frozenset(("mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "eg", "ie"))
_SENTENCE_CLOSERS = "\"'”’»)]}"
_CONTINUATION_WORDS = frozenset(("and", "or", "but", "because", "if", "when", "while", "the", "a", "an", "to", "of", "with"))


@dataclass(frozen=True, slots=True)
class _SentenceFragment:
    source_range: TimestampRange
    text: str
    complete: bool


def _ambiguous_period(token: str) -> bool:
    stem = token.rstrip(_SENTENCE_CLOSERS).removesuffix(".")
    normalized = _tokens(stem)
    return (
        stem.endswith(".")
        or len(normalized) == 1
        or normalized in _SENTENCE_ABBREVIATIONS
        or re.search(r"(?:[A-Za-z]\.)+[A-Za-z]+$", stem) is not None
    )


def _sentence_end(token: str, following: str = "") -> bool:
    token = token.rstrip(_SENTENCE_CLOSERS)
    if token.endswith(("!", "?")):
        return True
    if not token.endswith(".") or _ambiguous_period(token):
        return False
    # Lowercase continuations and abbreviations are not reliable full stops.
    initial = next((character for character in following if character.isalnum()), "")
    return not initial.islower()


def _sentence_fragments(segment: TranscriptSegment) -> tuple[_SentenceFragment, ...]:
    pieces = tuple(re.finditer(r"\S+", segment.text))
    words = segment.words
    if (
        not has_complete_word_timings(segment)
        or any(not _tokens(word.text) or not segment.source_range.contains(word.source_range) for word in words)
        or any(
            left.source_range.start_ms > right.source_range.start_ms or left.source_range.end_ms > right.source_range.end_ms
            for left, right in zip(words, words[1:])
        )
    ):
        return (_SentenceFragment(segment.source_range, segment.text, _sentence_end(pieces[-1].group())),)

    # Normalized character coverage transfers segment punctuation onto genuine
    # word boundaries, including providers whose word text has no punctuation.
    word_ends: dict[int, int] = {}
    offset = 0
    for index, word in enumerate(words):
        offset += len(_tokens(word.text))
        word_ends[offset] = index
    fragments: list[_SentenceFragment] = []
    offset = first_word = text_start = 0
    for index, piece in enumerate(pieces):
        offset += len(_tokens(piece.group()))
        following = pieces[index + 1].group() if index + 1 < len(pieces) else ""
        if offset in word_ends and _sentence_end(piece.group(), following):
            last_word = word_ends[offset]
            if last_word < first_word:
                continue
            fragments.append(_SentenceFragment(
                TimestampRange(words[first_word].source_range.start_ms, words[last_word].source_range.end_ms),
                segment.text[text_start:piece.end()].strip(),
                True,
            ))
            first_word, text_start = last_word + 1, piece.end()
    if first_word < len(words):
        fragments.append(_SentenceFragment(
            TimestampRange(words[first_word].source_range.start_ms, words[-1].source_range.end_ms),
            segment.text[text_start:].strip(),
            False,
        ))
    return tuple(fragments)


def _sentence_continues(previous: _SentenceFragment, following: _SentenceFragment) -> bool:
    gap = following.source_range.start_ms - previous.source_range.end_ms
    if not 0 <= gap <= 650:
        return False
    ending = previous.text.rstrip().rstrip(_SENTENCE_CLOSERS)
    initial = next((character for character in following.text if character.isalnum()), "")
    last_token = ending.split()[-1]
    return (
        initial.islower()
        or ending.endswith((",", ";", ":"))
        or _tokens(last_token) in _CONTINUATION_WORDS
        or (last_token.endswith(".") and not last_token.endswith("..") and _ambiguous_period(last_token))
    )


def align_selection(
    requested: TimestampRange,
    segments: tuple[TranscriptSegment, ...],
    source_end_ms: int,
) -> TimestampRange:
    """Expand to supported sentence boundaries using only observed source times.

    Close, textual continuations may span ASR segments, but only a confirmed
    sentence ending closes that chain. Entirely unpunctuated chains stay local
    to their segments; semantic completeness is left to the editorial review.
    """
    boundaries: list[TimestampRange] = []
    pending: list[_SentenceFragment] = []
    for segment in sorted(segments, key=lambda item: item.source_range.start_ms):
        for fragment in _sentence_fragments(segment):
            if pending and not _sentence_continues(pending[-1], fragment):
                boundaries.extend(item.source_range for item in pending)
                pending.clear()
            pending.append(fragment)
            if fragment.complete:
                boundaries.append(TimestampRange(pending[0].source_range.start_ms, fragment.source_range.end_ms))
                pending.clear()
    boundaries.extend(item.source_range for item in pending)
    boundaries.sort(key=lambda interval: interval.start_ms)

    # Opposite sweeps find the transitive overlap closure, regardless of ASR
    # segment order. Re-aligning the returned range therefore cannot grow it.
    start, end = requested.start_ms, requested.end_ms
    for boundary in reversed(boundaries):
        if boundary.start_ms < start < boundary.end_ms:
            start = boundary.start_ms
    for boundary in boundaries:
        if boundary.start_ms < end < boundary.end_ms:
            end = boundary.end_ms
    return TimestampRange(max(0, start), min(source_end_ms, end))


def tight_edit_ranges(source_range: TimestampRange, segments: tuple[TranscriptSegment, ...]) -> tuple[TimestampRange, ...]:
    """Remove only long word-free gaps with complete, real transcription timing."""
    relevant = tuple(segment for segment in segments if segment.source_range.start_ms < source_range.end_ms and source_range.start_ms < segment.source_range.end_ms)
    if not relevant or any(not has_complete_word_timings(segment) for segment in relevant):
        return ()
    words = sorted((word for segment in relevant for word in segment.words if source_range.contains(word.source_range)), key=lambda word: word.source_range.start_ms)
    if len(words) < 2:
        return ()
    cuts: list[TimestampRange] = []
    start = source_range.start_ms
    speech_end = words[0].source_range.end_ms
    for word in words[1:]:
        if word.source_range.start_ms - speech_end >= 1_200:
            # Keep breathing room on both sides; preserve all speech and its order.
            cuts.append(TimestampRange(start, speech_end + 180))
            start = word.source_range.start_ms - 180
        speech_end = max(speech_end, word.source_range.end_ms)
    cuts.append(TimestampRange(start, source_range.end_ms))
    return tuple(cuts) if len(cuts) > 1 else ()


@dataclass(frozen=True, slots=True)
class SubtitleCue:
    start_ms: int
    end_ms: int
    text: str
    words: tuple[TranscriptWord, ...] = ()


def cut_transcript(highlight: HighlightRange, segments: tuple[TranscriptSegment, ...]) -> tuple[SubtitleCue, ...]:
    """Transcript on the edited clock. Partial untimed segments are rejected."""
    cues: list[SubtitleCue] = []
    offset = 0
    for interval in edit_ranges(highlight):
        for segment in segments:
            if segment.source_range.start_ms >= interval.end_ms or segment.source_range.end_ms <= interval.start_ms:
                continue
            if has_complete_word_timings(segment):
                if any(
                    word.source_range.start_ms < interval.end_ms and interval.start_ms < word.source_range.end_ms
                    and not interval.contains(word.source_range)
                    for word in segment.words
                ):
                    raise ValueError("edit boundary cuts through a transcribed word")
                words = tuple(
                    TranscriptWord(TimestampRange(offset + word.source_range.start_ms - interval.start_ms, offset + word.source_range.end_ms - interval.start_ms), word.text)
                    for word in segment.words if interval.contains(word.source_range)
                )
                if words:
                    cues.append(SubtitleCue(words[0].source_range.start_ms, words[-1].source_range.end_ms, " ".join(word.text.strip() for word in words), words))
            elif interval.contains(segment.source_range):
                words = tuple(
                    TranscriptWord(TimestampRange(offset + word.source_range.start_ms - interval.start_ms, offset + word.source_range.end_ms - interval.start_ms), word.text)
                    for word in segment.words if segment.source_range.contains(word.source_range)
                )
                cues.append(SubtitleCue(offset + segment.source_range.start_ms - interval.start_ms, offset + segment.source_range.end_ms - interval.start_ms, segment.text, words))
            else:
                raise ValueError("partial transcript segment needs real word timestamps before rendering or caption generation")
        offset += interval.duration_ms
    return tuple(sorted(cues, key=lambda cue: (cue.start_ms, cue.end_ms)))


def subtitle_cues(highlight: HighlightRange, segments: tuple[TranscriptSegment, ...], style: str) -> tuple[SubtitleCue, ...]:
    result: list[SubtitleCue] = []
    # Word chunks use real phrase boundaries and times, not karaoke-only one-word flashes.
    max_chars = 44 if style == "bold" else 54
    for cue in cut_transcript(highlight, segments):
        if not cue.words:
            result.append(cue)
            continue
        if _tokens(cue.text) != _tokens(" ".join(word.text for word in cue.words)):
            result.extend(_partially_timed_cues(cue, max_chars))
            continue
        phrase: list[TranscriptWord] = []
        for word in cue.words:
            if phrase and (
                len(" ".join(item.text for item in (*phrase, word))) > max_chars
                or word.source_range.end_ms - phrase[0].source_range.start_ms > 4_000
                or word.source_range.start_ms - phrase[-1].source_range.end_ms > 650
            ):
                result.append(_word_cue(phrase))
                phrase = []
            phrase.append(word)
            if word.text.rstrip().endswith((".", "?", "!", ";", ":")):
                result.append(_word_cue(phrase))
                phrase = []
        if phrase:
            result.append(_word_cue(phrase))
    return tuple(result)


def _word_cue(words: list[TranscriptWord]) -> SubtitleCue:
    return SubtitleCue(words[0].source_range.start_ms, words[-1].source_range.end_ms, " ".join(word.text.strip() for word in words), tuple(words))


def _partially_timed_cues(cue: SubtitleCue, max_chars: int) -> tuple[SubtitleCue, ...]:
    """Keep every spoken word; split only at unambiguous, observed word starts."""
    pieces = cue.text.split()
    tokens = tuple(_tokens(piece) for piece in pieces)
    timed_tokens = tuple(_tokens(word.text) for word in cue.words)
    search_spaces = ("\0" + "\0".join(tokens) + "\0", "\0" + "\0".join(timed_tokens) + "\0")
    lengths = [0]
    for piece in pieces:
        lengths.append(lengths[-1] + len(piece) + 1)

    safe_starts: list[bool] = []
    previous_end = cue.start_ms
    for word in cue.words:
        safe_starts.append(word.source_range.start_ms >= previous_end)
        previous_end = max(previous_end, word.source_range.end_ms)

    anchors: dict[int, TranscriptWord] = {}
    boundaries = [(0, cue.start_ms)]
    for block in SequenceMatcher(a=tokens, b=timed_tokens, autojunk=False).get_matching_blocks():
        if not block.size:
            continue
        needle = "\0" + "\0".join(tokens[block.a:block.a + block.size]) + "\0"
        if any(space.find(needle, space.find(needle) + 1) != -1 for space in search_spaces):
            # Repeated phrases cannot safely identify which occurrence was timed.
            continue
        for offset in range(block.size):
            index, timed_index = block.a + offset, block.b + offset
            word = cue.words[timed_index]
            anchors[index] = word
            if index and safe_starts[timed_index] and boundaries[-1][1] < word.source_range.start_ms < cue.end_ms:
                boundaries.append((index, word.source_range.start_ms))
    boundaries.append((len(pieces), cue.end_ms))

    result: list[SubtitleCue] = []
    cursor = 0
    while cursor < len(boundaries) - 1:
        start_index, start_ms = boundaries[cursor]
        stop = cursor + 1
        while stop + 1 < len(boundaries):
            next_index, next_ms = boundaries[stop + 1]
            if lengths[next_index] - lengths[start_index] - 1 > max_chars or next_ms - start_ms > 4_000:
                break
            stop += 1
        end_index, end_ms = boundaries[stop]
        text = " ".join(pieces[start_index:end_index])
        words = tuple(anchors[index] for index in range(start_index, end_index) if index in anchors)
        # Incomplete phrases remain verbatim, with no invented keyword timing.
        if _tokens(text) != _tokens(" ".join(word.text for word in words)):
            words = ()
        result.append(SubtitleCue(start_ms, end_ms, text, words))
        cursor = stop
    return tuple(result)


def _clock(milliseconds: int, *, ass: bool = False) -> str:
    hours, rest = divmod(milliseconds, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, fraction = divmod(rest, 1_000)
    return f"{hours}:{minutes:02}:{seconds:02}.{fraction // 10:02}" if ass else f"{hours:02}:{minutes:02}:{seconds:02},{fraction:03}"


def srt_text(cues: tuple[SubtitleCue, ...]) -> str:
    return "\n".join(f"{index}\n{_clock(cue.start_ms)} --> {_clock(cue.end_ms)}\n{cue.text}\n" for index, cue in enumerate(cues, 1))


def _ass_escape(text: str) -> str:
    return text.replace("\\", "＼").replace("{", "｛").replace("}", "｝").replace("\n", " ").replace("\r", " ")


def _line_break(words: list[str], font: ImageFont.FreeTypeFont) -> int | None:
    if font.getlength(" ".join(words)) <= 700 or len(words) < 2:
        return None
    return min(
        range(1, len(words)),
        key=lambda index: max(font.getlength(" ".join(words[:index])), font.getlength(" ".join(words[index:]))),
    )


def _subtitle_font(size: int, bold: bool, italic: bool) -> ImageFont.FreeTypeFont:
    from PIL import ImageFont

    # FreeType faces must not be shared by concurrent render workers.
    if not hasattr(_FONT_CACHE, "fonts"):
        _FONT_CACHE.fonts = {}
    key = (size, bold, italic)
    if key not in _FONT_CACHE.fonts:
        name = "NotoSans-Italic.ttf" if italic else ("NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf")
        _FONT_CACHE.fonts[key] = ImageFont.truetype(str(FONT_DIRECTORY / name), size)
    return _FONT_CACHE.fonts[key]


def _phrase_ass(cue: SubtitleCue, *, emphasis_index: int | None = None, font_size: int = 52, bold: bool = False, italic: bool = False, max_width: int = 790) -> str:
    words = [word.text.strip() for word in cue.words] if cue.words else cue.text.split()
    font = _subtitle_font(font_size, bold, italic)
    break_index = _line_break(words, font)
    lines = (" ".join(words[:break_index]), " ".join(words[break_index:])) if break_index else (" ".join(words),)
    widest = max(font.getlength(line) for line in lines)
    fitted_size = min(font_size, int(font_size * max_width / max(1, widest)))
    if fitted_size < 38:
        raise ValueError("subtitle phrase is too long for two readable lines; real word timings are required to split it")
    output = []
    for index, text in enumerate(words):
        if index:
            output.append("\\N" if index == break_index else " ")
        text = _ass_escape(text)
        if index == emphasis_index:
            text = "{\\c&H64E8FF&\\b1}" + text + "{\\c&HFFFFFF&\\b1}"
        output.append(text)
    return f"{{\\fs{fitted_size}}}" + "".join(output)


def ass_text(cues: tuple[SubtitleCue, ...], preset: PublishingPreset, title: str, *, portrait: bool = True) -> str:
    style = preset.subtitle_style
    font_size, bold, italic, border_style, outline, shadow = {
        "clean": (52, 0, 0, 3, 3, 0),
        "bold": (62, -1, 0, 1, 4, 2),
        "step": (50, 0, 0, 3, 3, 0),
        "editorial": (52, 0, -1, 1, 2, 2),
        "narrative": (50, 0, 0, 1, 3, 2),
    }[style]
    canvas_width, canvas_height = (1080, 1920) if portrait else (1920, 1080)
    bottom_margin, top_margin = (420, 240) if portrait else (100, 90)
    # Shared conservative safe zone avoids right-hand actions and bottom captions.
    # With 1080x1920 output, speech sits above y=1500 and below upper titles.
    header = (
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {canvas_width}\nPlayResY: {canvas_height}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Speech,Noto Sans,{font_size},&H00FFFFFF,&H00FFFFFF,&H30101010,&H80000000,{bold},{italic},0,0,100,100,0,0,{border_style},{outline},{shadow},2,90,180,{bottom_margin},1\n"
        f"Style: Heading,Noto Sans,48,&H00FFFFFF,&H00FFFFFF,&H00101010,&H90000000,-1,0,0,0,100,100,0,0,3,3,0,8,90,180,{top_margin},1\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    def phrase(cue: SubtitleCue, *, emphasis_index: int | None = None) -> str:
        return _phrase_ass(cue, emphasis_index=emphasis_index, font_size=font_size, bold=bool(bold), italic=bool(italic), max_width=790 if portrait else 1630)
    def event(start: int, end: int, text: str, name: str = "Speech") -> None:
        if end > start:
            events.append(f"Dialogue: 0,{_clock(start, ass=True)},{_clock(end, ass=True)},{name},,0,0,0,,{text}\n")
    for cue in cues:
        # Missing word timing permits readable segment captions, never fabricated emphasis.
        if style == "bold" and cue.words:
            candidates = [index for index, word in enumerate(cue.words) if len(re.sub(r"\W", "", word.text)) >= 5]
            keyword = max(candidates, key=lambda index: len(cue.words[index].text), default=None)
            if keyword is not None:
                word_range = cue.words[keyword].source_range
                event(cue.start_ms, word_range.start_ms, phrase(cue))
                event(word_range.start_ms, word_range.end_ms, phrase(cue, emphasis_index=keyword))
                event(word_range.end_ms, cue.end_ms, phrase(cue))
                continue
        event(cue.start_ms, cue.end_ms, phrase(cue))
    if preset.video_style.style_id in {"mini-lesson", "searchable-answer"} and 0 < len(title.strip()) <= 70 and cues:
        # The selector must provide an accurate descriptive title, not a generated quotation/step list.
        heading = SubtitleCue(0, min(4_000, cues[-1].end_ms), title)
        event(heading.start_ms, heading.end_ms, _phrase_ass(heading, font_size=48, bold=True, max_width=790 if portrait else 1630), "Heading")
    return header + "".join(events)


def _filter_path(path: Path) -> str:
    # libavfilter quoting occurs inside the filter graph, independently of argv quoting.
    return str(path.resolve()).replace("\\", "\\\\").replace(":", "\\:").replace("'", "'\\''").replace(",", "\\,").replace("[", "\\[").replace("]", "\\]")


def subtitle_filter(path: Path) -> str:
    if any(not (FONT_DIRECTORY / name).is_file() for name in ("NotoSans-Regular.ttf", "NotoSans-Bold.ttf", "NotoSans-Italic.ttf")):
        raise ValueError("bundled Noto Sans subtitle fonts are missing")
    return f"ass=filename='{_filter_path(path)}':fontsdir='{_filter_path(FONT_DIRECTORY)}'"


def portrait_filter(source_path: Path, ranges: tuple[TimestampRange, ...], layout: str, *, reserve_subtitles: bool = True) -> str:
    fit = (
        "scale=w='min(1080,trunc(1000*dar/2)*2)':h='min(1000,trunc(1080/dar/2)*2)',setsar=1,"
        "pad=1080:1920:(ow-iw)/2:340+(1000-ih)/2:color=0x111318"
        if reserve_subtitles else PORTRAIT_FIT_FILTER
    )
    if layout != "speaker":
        return fit
    crop = _reliable_single_face_crop(source_path, ranges)
    if crop is None:
        return fit
    width, height, left = crop
    return f"crop={width}:{height}:{left}:0,scale=1080:1920,setsar=1"


def _reliable_single_face_crop(source_path: Path, ranges: tuple[TimestampRange, ...]) -> tuple[int, int, int] | None:
    """Conservative sampled face framing, not active-speaker detection.

    Reassess every half-second of retained footage. Any ambiguity, scene/layout
    change, slide-like lines, small inset face or unsafe subject bounds keeps the
    complete source. A fixed crop enclosing every detection avoids jitter and
    never pretends a face detector understands which person is speaking.
    """
    import cv2

    capture = cv2.VideoCapture(str(source_path))
    try:
        if not capture.isOpened():
            return None
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        sar_num = capture.get(cv2.CAP_PROP_SAR_NUM)
        sar_den = capture.get(cv2.CAP_PROP_SAR_DEN)
        if sar_num > 0 and sar_den > 0 and abs(sar_num / sar_den - 1) > 0.001:
            return None
        if width < 2 or height < 2 or width / height <= 9 / 16:
            return None
        crop_width = int(height * 9 / 16) // 2 * 2
        crop_height = height // 2 * 2
        detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        if detector.empty():
            raise ValueError("OpenCV face detection model is missing")
        left_bounds: list[float] = []
        right_bounds: list[float] = []
        for interval in ranges:
            sample_times = (*range(interval.start_ms, interval.end_ms, 500), max(interval.start_ms, interval.end_ms - 50))
            for timestamp in sample_times:
                capture.set(cv2.CAP_PROP_POS_MSEC, timestamp)
                success, frame = capture.read()
                if not success:
                    return None
                frame_height, frame_width = frame.shape[:2]
                if (frame_width, frame_height) != (width, height):
                    return None
                scale = min(1.0, 640 / width)
                small = cv2.resize(frame, (round(width * scale), round(height * scale)))
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                faces, _, weights = detector.detectMultiScale3(gray, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30), outputRejectLevels=True)
                if len(faces) != 1 or float(weights[0]) < 5:
                    return None
                x, y, face_width, face_height = (float(value) / scale for value in faces[0])
                # Inset webcam windows and distant people are not safe portrait crops.
                # Keep this compatible with the shoulder envelope below: for
                # 16:9 footage a square face must fit within ~20% of frame height.
                if face_height < height * 0.18 or face_width * face_height < width * height * 0.015:
                    return None
                edges = cv2.Canny(gray, 80, 180)
                lines = cv2.HoughLinesP(edges, 1, 3.14159265 / 180, 60, minLineLength=int(small.shape[1] * 0.35), maxLineGap=8)
                if lines is not None and len(lines) >= 3:
                    return None
                # Reserve shoulders and gesturing room, not just the detected face.
                left_bounds.append(x - face_width * 0.9)
                right_bounds.append(x + face_width * 1.9)
        if not left_bounds:
            return None
        left_edge, right_edge = min(left_bounds), max(right_bounds)
        if right_edge - left_edge > crop_width or left_edge < 0 or right_edge > width:
            return None
        left = max(0, min(width - crop_width, round((left_edge + right_edge - crop_width) / 2))) // 2 * 2
        if left > left_edge or left + crop_width < right_edge:
            return None
        return crop_width, crop_height, left
    finally:
        capture.release()
