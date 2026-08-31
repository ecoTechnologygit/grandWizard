from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from grand_wizard_backend.adapters import (
    FirebaseAssetStore,
    FirebaseStorageMediaSourceLoader,
    FfmpegMediaProcessor,
    LocalAssetStore,
    OpenAIResponsesHighlightSelector,
    OpenAIResponsesTextGenerationService,
    OpenAIWhisperTranscriptionService,
    audio_batch_file_loader,
)
from grand_wizard_backend.domain import (
    AudioBatch,
    HighlightId,
    HighlightRange,
    MediaAssetId,
    MediaSource,
    MediaSourceId,
    PlatformId,
    PlatformTextConfig,
    TimestampRange,
    TranscriptSegment,
    TranscriptSegmentId,
)
from grand_wizard_backend.http_api import route
from grand_wizard_backend.pipeline import RuntimeConfigurationError, build_runtime_pipeline
from grand_wizard_backend.ports import (
    AttachNarrationRequest,
    AudioExtractionRequest,
    ClipRenderRequest,
    HighlightSelectionRequest,
    MediaSourceLoadRequest,
    NarrationResult,
    TextGenerationRequest,
    TranscriptionRequest,
)
from grand_wizard_backend.settings import RuntimeSettings


OWNER_TOKEN = "configured-test-token"
AUTH_HEADERS = {"Authorization": f"Bearer {OWNER_TOKEN}"}
JOB_ID = MediaSourceId("raw-gameplay")


class FirebaseProductionStorageTests(unittest.TestCase):
    def test_loader_downloads_owner_scoped_configured_bucket_source_to_temp(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            bucket.blobs["uploads/owner-browser/session/raw-gameplay.mp4"] = RecordingBlob(data=b"video-source")
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)

            loaded = loader.load_source(
                MediaSourceLoadRequest(
                    job_id=clip_job_id(),
                    owner_id="owner-browser",
                    source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw-gameplay.mp4"),
                )
            )

            self.assertEqual(Path(loaded.local_path).read_bytes(), b"video-source")
            self.assertTrue(str(loaded.local_path).startswith(temp_dir))
            self.assertEqual(bucket.blobs["uploads/owner-browser/session/raw-gameplay.mp4"].downloads, 1)


    def test_firebase_assets_include_signed_download_urls(self) -> None:
        bucket = RecordingBucket("grand-wizard-test.appspot.com")
        store = FirebaseAssetStore(bucket)

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "clip.mp4"
            path.write_bytes(b"clip")
            uri = store.put_file(MediaAssetId("clip-01"), "video/mp4", str(path))

        self.assertEqual(uri, "gs://grand-wizard-test.appspot.com/grand-wizard/clip-01")
        self.assertTrue(store.download_url(uri).startswith("https://firebasestorage.googleapis.com/v0/b/grand-wizard-test.appspot.com/o/grand-wizard%2Fclip-01?alt=media&token="))

    def test_loader_rejects_unsupported_wrong_bucket_and_non_owner_sources(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            bad_uris = (
                "https://storage.googleapis.com/grand-wizard-test.appspot.com/uploads/owner-browser/session/raw.mp4",
                "gs://other-bucket/uploads/owner-browser/session/raw.mp4",
                "gs://grand-wizard-test.appspot.com/uploads/other-owner/session/raw.mp4",
                "gs://grand-wizard-test.appspot.com/uploads/owner-browser/../raw.mp4",
            )

            for uri in bad_uris:
                with self.subTest(uri=uri):
                    with self.assertRaises(ValueError):
                        loader.load_source(
                            MediaSourceLoadRequest(job_id=clip_job_id(), owner_id="owner-browser", source=media_source(uri))
                        )


class FfmpegMediaProcessorTests(unittest.TestCase):
    def test_extract_audio_batches_cut_render_and_mux_with_timestamp_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"source")
            runner = RecordingFfmpegRunner()
            asset_store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                asset_store,
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=runner,
            )
            source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw-gameplay.mp4", duration_ms=65_000)

            audio = processor.extract_audio(
                AudioExtractionRequest(job_id=clip_job_id(), owner_id="owner-browser", source=source, batch_duration_ms=30_000)
            )

            self.assertEqual([batch.source_range for batch in audio.batches], [TimestampRange(0, 30_000), TimestampRange(30_000, 60_000), TimestampRange(60_000, 65_000)])
            self.assertTrue(all(batch.uri == f"local://assets/{batch.asset_id.value}" for batch in audio.batches))
            self.assertTrue(all(asset_store.get_bytes(batch.asset_id).startswith(b"ffmpeg:") for batch in audio.batches))
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-01"),
                source_range=TimestampRange(10_000, 15_000),
                title="Hook",
                reason="Strong standalone moment",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )
            clip = processor.render_clip(
                ClipRenderRequest(job_id=clip_job_id(), owner_id="owner-browser", source=source, highlight=highlight)
            )
            narration_path = Path(temp_dir) / "narration.mp3"
            narration_path.write_bytes(b"speech")
            narrated = processor.attach_narration(
                AttachNarrationRequest(
                    job_id=clip_job_id(),
                    clip=clip,
                    narration=NarrationResult(
                        asset_id=MediaAssetId("narration-01"),
                        uri=f"file://{narration_path}",
                        source_range=highlight.source_range,
                        script="Narrate the hook",
                        local_uri=f"file://{narration_path}",
                    ),
                )
            )
            self.assertEqual(clip.source_range, highlight.source_range)
            self.assertEqual(clip.video_codec, "source")
            self.assertEqual(clip.audio_codec, "source")
            self.assertEqual(narrated.source_range, highlight.source_range)
            self.assertEqual(narrated.narration_asset_id, MediaAssetId("narration-01"))
            self.assertIn("-ss", runner.commands[0])
            self.assertIn("10.000", runner.commands[3])
            self.assertIn("copy", runner.commands[3])

    def test_temp_media_filenames_stay_safe_for_long_job_ids(self) -> None:
        from grand_wizard_backend.domain import ClipJobId

        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"source")
            runner = RecordingFfmpegRunner()
            asset_store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                asset_store,
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=runner,
            )
            long_job_id = ClipJobId("job-" + "long-" * 35)
            source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw-gameplay.mp4", duration_ms=1_000)
            audio = processor.extract_audio(
                AudioExtractionRequest(job_id=long_job_id, owner_id="owner-browser", source=source, batch_duration_ms=1_000)
            )
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-very-long-name"),
                source_range=TimestampRange(0, 1_000),
                title="Hook",
                reason="Strong standalone moment",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )
            clip = processor.render_clip(
                ClipRenderRequest(job_id=long_job_id, owner_id="owner-browser", source=source, highlight=highlight)
            )
            narration_path = Path(temp_dir) / "narration.mp3"
            narration_path.write_bytes(b"speech")
            processor.attach_narration(
                AttachNarrationRequest(
                    job_id=long_job_id,
                    clip=clip,
                    narration=NarrationResult(
                        asset_id=MediaAssetId("narration-01"),
                        uri=f"file://{narration_path}",
                        source_range=highlight.source_range,
                        script="Narrate the hook",
                        local_uri=f"file://{narration_path}",
                    ),
                )
            )

            output_names = [Path(command[-1]).name for command in runner.commands]
            self.assertTrue(output_names)
            self.assertTrue(all(len(name) < 120 for name in output_names))
            self.assertTrue(all(batch.uri == f"local://assets/{batch.asset_id.value}" for batch in audio.batches))
            self.assertTrue(all(asset_store.get_bytes(batch.asset_id).startswith(b"ffmpeg:") for batch in audio.batches))

    def test_render_rejects_highlight_outside_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"source")
            processor = FfmpegMediaProcessor(
                LocalAssetStore(),
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=RecordingFfmpegRunner(),
            )
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-01"),
                source_range=TimestampRange(70_000, 75_000),
                title="Bad",
                reason="Outside source",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )

            with self.assertRaises(ValueError):
                processor.render_clip(
                    ClipRenderRequest(job_id=clip_job_id(), owner_id="owner-browser", source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw.mp4", duration_ms=65_000), highlight=highlight)
                )


class OpenAITranscriptionBoundaryTests(unittest.TestCase):
    def test_whisper_payload_and_batch_offset_math_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            audio_one = Path(temp_dir) / "one.wav"
            audio_two = Path(temp_dir) / "two.wav"
            audio_one.write_bytes(b"one")
            audio_two.write_bytes(b"two")
            batches = (
                AudioBatch(MediaAssetId("batch-00"), TimestampRange(0, 30_000), f"file://{audio_one}", 16_000),
                AudioBatch(MediaAssetId("batch-01"), TimestampRange(30_000, 60_000), f"file://{audio_two}", 16_000),
            )
            client = RecordingTranscriptionOpenAIClient()
            transcriber = OpenAIWhisperTranscriptionService(client, audio_batch_file_loader, model="whisper-test")

            result = transcriber.transcribe(TranscriptionRequest(job_id=clip_job_id(), audio_batches=batches))

            self.assertEqual(client.requests[0]["model"], "whisper-test")
            self.assertEqual(client.requests[0]["timestamp_granularities"], ["segment"])
            self.assertEqual(result.segments[0].source_range, TimestampRange(1_000, 2_500))
            self.assertEqual(result.segments[1].source_range, TimestampRange(31_000, 32_500))


    def test_whisper_clamps_small_end_boundary_drift(self) -> None:
        batch = AudioBatch(MediaAssetId("batch-01"), TimestampRange(30_000, 60_000), "file://unused.wav", 16_000)
        client = RecordingTranscriptionOpenAIClient([{"start": 29.8, "end": 31.8, "text": " End drift ", "avg_logprob": -0.05}])
        transcriber = OpenAIWhisperTranscriptionService(client, audio_loader=lambda _: b"wav")

        result = transcriber.transcribe(TranscriptionRequest(job_id=clip_job_id(), audio_batches=(batch,)))

        self.assertEqual(result.segments[0].source_range, TimestampRange(59_800, 60_000))
        self.assertEqual(result.segments[0].text, "End drift")

    def test_whisper_clamps_small_start_boundary_drift(self) -> None:
        batch = AudioBatch(MediaAssetId("batch-01"), TimestampRange(30_000, 60_000), "file://unused.wav", 16_000)
        client = RecordingTranscriptionOpenAIClient([{"start": -1.8, "end": 1.0, "text": " Start drift ", "avg_logprob": -0.05}])
        transcriber = OpenAIWhisperTranscriptionService(client, audio_loader=lambda _: b"wav")

        result = transcriber.transcribe(TranscriptionRequest(job_id=clip_job_id(), audio_batches=(batch,)))

        self.assertEqual(result.segments[0].source_range, TimestampRange(30_000, 31_000))
        self.assertEqual(result.segments[0].text, "Start drift")

    def test_whisper_never_fails_job_for_escaped_segment_timestamps(self) -> None:
        batch = AudioBatch(MediaAssetId("batch-01"), TimestampRange(30_000, 60_000), "file://unused.wav", 16_000)
        escaped_segments = (
            ([{"start": -3.5, "end": 1.0, "text": " Escaped start ", "avg_logprob": -0.05}], TimestampRange(30_000, 31_000)),
            ([{"start": 25.0, "end": 31.0, "text": " Escaped end ", "avg_logprob": -0.05}], TimestampRange(55_000, 60_000)),
            ([{"start": -0.05, "end": -0.01, "text": " No overlap ", "avg_logprob": -0.05}], batch.source_range),
        )

        for segments, expected_range in escaped_segments:
            with self.subTest(segments=segments):
                client = RecordingTranscriptionOpenAIClient(segments)
                transcriber = OpenAIWhisperTranscriptionService(client, audio_loader=lambda _: b"wav")

                result = transcriber.transcribe(TranscriptionRequest(job_id=clip_job_id(), audio_batches=(batch,)))

                self.assertEqual(result.segments[0].source_range, expected_range)

    def test_whisper_accepts_source_absolute_batch_timestamps(self) -> None:
        batch = AudioBatch(MediaAssetId("batch-22"), TimestampRange(660_000, 690_000), "file://unused.wav", 16_000)
        client = RecordingTranscriptionOpenAIClient([{"start": 661.2, "end": 668.4, "text": " Absolute clock ", "avg_logprob": -0.05}])
        transcriber = OpenAIWhisperTranscriptionService(client, audio_loader=lambda _: b"wav")

        result = transcriber.transcribe(TranscriptionRequest(job_id=clip_job_id(), audio_batches=(batch,)))

        self.assertEqual(result.segments[0].source_range, TimestampRange(661_200, 668_400))

    def test_whisper_skips_blank_transcript_segments(self) -> None:
        batch = AudioBatch(MediaAssetId("batch-01"), TimestampRange(0, 30_000), "file://unused.wav", 16_000)
        client = RecordingTranscriptionOpenAIClient(
            [
                {"start": 0.0, "end": 0.5, "text": "   ", "avg_logprob": -0.05},
                {"start": 1.0, "end": 2.5, "text": " Hook lands ", "avg_logprob": -0.05},
                {"start": 3.0, "end": 3.5, "text": None, "avg_logprob": -0.05},
            ]
        )
        transcriber = OpenAIWhisperTranscriptionService(client, audio_loader=lambda _: b"wav")

        result = transcriber.transcribe(TranscriptionRequest(job_id=clip_job_id(), audio_batches=(batch,)))

        self.assertEqual(len(result.segments), 1)
        self.assertEqual(result.segments[0].text, "Hook lands")
        self.assertEqual(result.segments[0].source_range, TimestampRange(1_000, 2_500))

class OpenAIResponsesValidationTests(unittest.TestCase):
    def test_highlight_selector_validates_ranges_and_segment_ids(self) -> None:
        source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw.mp4", duration_ms=20_000)
        segment = transcript_segment("seg-01", 1_000, 4_000)
        selector = OpenAIResponsesHighlightSelector(
            RecordingResponsesClient({"highlights": [{"id": "highlight-01", "start_ms": 1_000, "end_ms": 4_000, "title": "Hook", "reason": "Good", "segment_ids": ["seg-01"]}]}),
            model="gpt-test",
        )

        result = selector.select(HighlightSelectionRequest(job_id=clip_job_id(), source=source, transcript_segments=(segment,)))

        self.assertEqual(result.highlights[0].source_range, TimestampRange(1_000, 4_000))
        self.assertEqual(result.highlights[0].source_segment_ids, (TranscriptSegmentId("seg-01"),))

        invalid_payloads = (
            {"highlights": [{"id": "highlight-01", "start_ms": 1_000, "end_ms": 25_000, "title": "Hook", "reason": "Bad", "segment_ids": ["seg-01"]}]},
            {"highlights": [{"id": "highlight-01", "start_ms": 1_000, "end_ms": 4_000, "title": "Hook", "reason": "Bad", "segment_ids": ["missing"]}]},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    OpenAIResponsesHighlightSelector(RecordingResponsesClient(payload), model="gpt-test").select(
                        HighlightSelectionRequest(job_id=clip_job_id(), source=source, transcript_segments=(segment,))
                    )

    def test_text_generator_validates_platform_copy_before_storing_artifact(self) -> None:
        source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw.mp4")
        segment = transcript_segment("seg-01", 1_000, 4_000)
        highlight = HighlightRange(
            highlight_id=HighlightId("highlight-01"),
            source_range=TimestampRange(1_000, 4_000),
            title="Hook",
            reason="Good",
            source_segment_ids=(TranscriptSegmentId("seg-01"),),
        )
        config = PlatformTextConfig(
            platform_id=PlatformId("tiktok"),
            display_name="TikTok",
            prompt_description="Short hook",
            max_caption_chars=20,
            headline_required=True,
            hashtag_style="2 tags",
        )
        asset_store = LocalAssetStore()
        generator = OpenAIResponsesTextGenerationService(
            RecordingResponsesClient(
                {
                    "full_transcript_summary": "A concise summary.",
                    "highlights": [
                        {
                            "id": "highlight-01",
                            "platforms": {"tiktok": {"headline": "Hook", "caption": "Short caption", "tags": ["#gw"]}},
                        }
                    ],
                }
            ),
            asset_store,
            model="gpt-test",
        )

        result = generator.generate(
            TextGenerationRequest(
                job_id=clip_job_id(),
                source=source,
                transcript_segments=(segment,),
                highlights=(highlight,),
                platform_configs=(config,),
            )
        )

        self.assertEqual(result.full_text_output.summary, "A concise summary.")
        self.assertIn(b"Short caption", asset_store.get_bytes(result.full_text_output.asset_id))

        invalid_payloads = (
            {"full_transcript_summary": "Bad", "highlights": [{"id": "highlight-01", "platforms": {"instagram": {"headline": "x", "caption": "x", "tags": []}}}]},
            {"full_transcript_summary": "Bad", "highlights": [{"id": "highlight-01", "platforms": {"tiktok": {"headline": "Hook", "caption": "this caption is far too long", "tags": []}}}]},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    OpenAIResponsesTextGenerationService(RecordingResponsesClient(payload), LocalAssetStore(), model="gpt-test").generate(
                        TextGenerationRequest(
                            job_id=clip_job_id(),
                            source=source,
                            transcript_segments=(segment,),
                            highlights=(highlight,),
                            platform_configs=(config,),
                        )
                    )


class ProductionConfigurationFailureTests(unittest.TestCase):
    def test_missing_openai_key_fails_closed_without_token_leakage(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
                "FIREBASE_STORAGE_BUCKET": "grand-wizard-test.appspot.com",
            }
        )

        with self.assertRaises(RuntimeConfigurationError):
            build_runtime_pipeline(settings, firestore_client=object(), storage_bucket=RecordingBucket("grand-wizard-test.appspot.com"))

        response = route(
            "POST",
            "/jobs",
            headers=AUTH_HEADERS,
            settings=settings,
            body=json.dumps({"owner_id": "owner-browser", "source_uri": "gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw.mp4", "filename": "raw.mp4", "duration_ms": 1_000, "content_type": "video/mp4"}),
        )
        body = response.body.decode()
        self.assertEqual(response.status.value, 503)
        self.assertIn("OPENAI_API_KEY must be configured", body)
        self.assertNotIn(OWNER_TOKEN, body)
        self.assertNotIn("test-openai-key", body)


def clip_job_id():
    from grand_wizard_backend.domain import ClipJobId

    return ClipJobId("job-raw-gameplay")


def media_source(uri: str, duration_ms: int = 30_000) -> MediaSource:
    return MediaSource(
        source_id=JOB_ID,
        original_uri=uri,
        filename="raw-gameplay.mp4",
        duration_ms=duration_ms,
        content_type="video/mp4",
    )


def transcript_segment(segment_id: str, start_ms: int, end_ms: int) -> TranscriptSegment:
    return TranscriptSegment(
        segment_id=TranscriptSegmentId(segment_id),
        source_range=TimestampRange(start_ms, end_ms),
        text="The hook lands clearly.",
        confidence=0.9,
    )


class RecordingBucket:
    def __init__(self, name: str) -> None:
        self.name = name
        self.blobs: dict[str, RecordingBlob] = {}

    def blob(self, name: str):
        blob = self.blobs.get(name)
        if blob is None:
            blob = RecordingBlob()
            blob.name = name
            self.blobs[name] = blob
        return blob


class RecordingBlob:
    def __init__(self, data: bytes = b"") -> None:
        self.data = data
        self.downloads = 0
        self.name = ""
        self.metadata = {}
        self.content_type = ""

    def generate_signed_url(self, *, version: str, expiration, method: str) -> str:
        if version != "v4" or method != "GET":
            raise AssertionError("download URLs must be signed read URLs")
        return "https://signed.example/grand-wizard/clip-01"

    def download_to_filename(self, filename: str) -> None:
        self.downloads += 1
        with open(filename, "wb") as file_obj:
            file_obj.write(self.data)

    def upload_from_file(self, file_obj, content_type: str, rewind: bool) -> None:
        if rewind:
            file_obj.seek(0)
        self.content_type = content_type
        self.data = file_obj.read()


class StaticMediaSourceLoader:
    def __init__(self, local_path: str) -> None:
        self.local_path = local_path

    def load_source(self, request: MediaSourceLoadRequest):
        from grand_wizard_backend.ports import LoadedMediaSource

        return LoadedMediaSource(source=request.source, local_path=self.local_path)


class RecordingFfmpegRunner:
    def __init__(self) -> None:
        self.commands: list[tuple[str, ...]] = []

    def __call__(self, args: tuple[str, ...]) -> None:
        self.commands.append(args)
        Path(args[-1]).write_bytes(f"ffmpeg:{' '.join(args)}".encode())


class RecordingTranscriptionOpenAIClient:
    def __init__(self, segments: list[dict] | None = None) -> None:
        self.requests: list[dict] = []
        self.segments = segments if segments is not None else [{"start": 1.0, "end": 2.5, "text": " Segment ", "avg_logprob": -0.05}]
        self.audio = RecordingAudio(self)


class RecordingAudio:
    def __init__(self, client: RecordingTranscriptionOpenAIClient) -> None:
        self.transcriptions = RecordingTranscriptions(client)


class RecordingTranscriptions:
    def __init__(self, client: RecordingTranscriptionOpenAIClient) -> None:
        self.client = client

    def create(self, **kwargs):
        self.client.requests.append(kwargs)
        return {"segments": self.client.segments}


class RecordingResponsesClient:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.requests: list[dict] = []
        self.responses = self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return {"output_text": json.dumps(self.payload)}


if __name__ == "__main__":
    unittest.main()
