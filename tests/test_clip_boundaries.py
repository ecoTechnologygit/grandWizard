from __future__ import annotations

import unittest

from grand_wizard_backend.domain import HighlightId, HighlightRange, TimestampRange, TranscriptSegment, TranscriptSegmentId, TranscriptWord
from grand_wizard_backend.video_styles import align_selection, cut_transcript


def segment(
    identifier: str,
    start: int,
    end: int,
    text: str,
    words: tuple[tuple[int, int, str], ...] = (),
) -> TranscriptSegment:
    return TranscriptSegment(
        TranscriptSegmentId(identifier), TimestampRange(start, end), text, 0.99,
        tuple(TranscriptWord(TimestampRange(word_start, word_end), word) for word_start, word_end, word in words),
    )


class ClipBoundaryTests(unittest.TestCase):
    def test_cut_inside_sentence_retains_setup_and_completion_without_neighboring_sentences(self) -> None:
        speech = segment("speech", 0, 3_300, "Before. This idea needs its full ending. After.", (
            (100, 300, "Before."), (800, 1_000, "This"), (1_100, 1_300, "idea"),
            (1_400, 1_700, "needs"), (1_800, 2_000, "its"), (2_100, 2_300, "full"),
            (2_400, 2_700, "ending."), (3_000, 3_200, "After."),
        ))
        # A start already on a real word boundary is still inside the thought.
        aligned = align_selection(TimestampRange(1_800, 2_450), (speech,), 3_300)
        self.assertEqual(aligned, TimestampRange(800, 2_700))
        highlight = HighlightRange(HighlightId("cut"), aligned, "Full idea", "Keep the whole thought", (speech.segment_id,))
        self.assertEqual(" ".join(cue.text for cue in cut_transcript(highlight, (speech,))), "This idea needs its full ending.")

    def test_sentence_continuation_across_adjacent_segments_retains_both_ends(self) -> None:
        transcript = (
            segment("before", 0, 1_200, "Earlier."),
            segment("setup", 1_200, 3_000, "When the pressure", (
                (1_250, 1_550, "When"), (1_600, 1_900, "the"), (2_100, 2_650, "pressure"),
            )),
            segment("middle", 3_000, 4_300, "rises too far", (
                (3_050, 3_350, "rises"), (3_400, 3_700, "too"), (3_800, 4_100, "far"),
            )),
            segment("ending", 4_300, 6_000, "release the valve. Another idea.", (
                (4_400, 4_600, "release"), (4_700, 4_900, "the"), (5_000, 5_300, "valve."),
                (5_500, 5_700, "Another"), (5_800, 5_950, "idea."),
            )),
        )
        aligned = align_selection(TimestampRange(3_500, 3_950), transcript, 6_000)
        self.assertEqual(aligned, TimestampRange(1_250, 5_300))
        self.assertEqual(align_selection(aligned, transcript, 6_000), aligned)

    def test_segment_punctuation_maps_to_punctuationless_word_timestamps(self) -> None:
        speech = segment("punctuation", 0, 2_100, "Ignore this. “We cannot skip the setup.” Move on.", (
            (100, 200, "Ignore"), (250, 350, "this"), (500, 600, "We"),
            (650, 750, "can"), (750, 850, "not"), (900, 1_100, "skip"),
            (1_150, 1_200, "the"), (1_250, 1_450, "setup"), (1_700, 1_800, "Move"), (1_850, 2_000, "on"),
        ))
        self.assertEqual(align_selection(TimestampRange(780, 1_170), (speech,), 2_100), TimestampRange(500, 1_450))

    def test_missing_word_timing_preserves_the_entire_involved_segment_and_negation(self) -> None:
        speech = segment("partial", 1_000, 6_000, "We should not ship this. After.", (
            (1_100, 1_400, "We"), (1_500, 1_900, "should"),
            (2_200, 2_500, "ship"), (2_600, 2_900, "this."), (4_000, 4_500, "After."),
        ))
        aligned = align_selection(TimestampRange(2_300, 2_400), (speech,), 7_000)
        self.assertEqual(aligned, TimestampRange(1_000, 6_000))
        highlight = HighlightRange(HighlightId("cut"), aligned, "Preserve negation", "Do not drop untimed speech", (speech.segment_id,))
        self.assertEqual(" ".join(cue.text for cue in cut_transcript(highlight, (speech,))), speech.text)

    def test_initials_abbreviations_and_ellipses_do_not_end_the_thought(self) -> None:
        speech = segment("ambiguous", 0, 4_000, "Ask Dr. J. Smith... before you decide. Next.", (
            (100, 300, "Ask"), (400, 600, "Dr."), (700, 800, "J."), (900, 1_300, "Smith..."),
            (1_500, 1_900, "before"), (2_000, 2_200, "you"), (2_300, 2_800, "decide."), (3_200, 3_500, "Next."),
        ))
        self.assertEqual(align_selection(TimestampRange(950, 1_200), (speech,), 4_000), TimestampRange(100, 2_800))

    def test_unpunctuated_material_does_not_chain_into_the_entire_source(self) -> None:
        transcript = (
            segment("first", 0, 1_000, "one opening thought"),
            segment("middle", 1_000, 2_000, "another possible thought"),
            segment("last", 2_000, 3_000, "some final words"),
        )
        aligned = align_selection(TimestampRange(1_200, 1_600), transcript, 3_000)
        self.assertEqual(aligned, TimestampRange(1_000, 2_000))
        self.assertEqual(align_selection(aligned, transcript, 3_000), aligned)

    def test_long_silence_does_not_graft_an_earlier_scene_onto_lowercase_speech(self) -> None:
        transcript = (
            segment("earlier", 0, 1_000, "when the old scene"),
            segment("later", 8_000, 9_000, "finally works."),
        )
        self.assertEqual(align_selection(TimestampRange(8_200, 8_500), transcript, 10_000), TimestampRange(8_000, 9_000))

    def test_unsorted_overlaps_expand_transitively_once_and_remain_source_bounded(self) -> None:
        transcript = (
            segment("trailing", 3_500, 6_200, "Trailing speech."),
            segment("opening", 0, 2_500, "Opening speech."),
            segment("overlap", 2_000, 4_000, "Overlapping speech."),
        )
        requested = TimestampRange(2_200, 3_700)
        aligned = align_selection(requested, transcript, 6_000)
        self.assertEqual(aligned, TimestampRange(0, 6_000))
        self.assertTrue(aligned.contains(requested))
        self.assertEqual(align_selection(aligned, transcript, 6_000), aligned)


if __name__ == "__main__":
    unittest.main()
