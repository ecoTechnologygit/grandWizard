from __future__ import annotations

import os
import json
import subprocess
from array import array
from dataclasses import replace
from email.message import Message
from email.utils import collapse_rfc2231_value
import tempfile
import unittest
from random import Random
from threading import Barrier, Event
from unittest import mock
from pathlib import Path

from grand_wizard_backend.adapters import (
    CLIP_TIMING_TOLERANCE_MS,
    FirebaseAssetStore,
    FirebaseStorageMediaSourceLoader,
    FfmpegMediaProcessor,
    LocalAssetStore,
    OpenAIResponsesHighlightSelector,
    OpenAIResponsesTextGenerationService,
    OpenAIWhisperTranscriptionService,
    audio_batch_file_loader,
    _attachment_content_disposition,
    _best_audio_source_offset_ms as measure_audio_source_offset_ms,
)
from grand_wizard_backend.domain import (
    AudioBatch,
    ClipJob,
    ClipJobState,
    DeliveryManifest,
    FullTextOutputArtifact,
    HighlightTextOutputArtifact,
    JobStateEvent,
    HighlightId,
    HighlightRange,
    MediaAssetId,
    MediaSource,
    MediaSourceId,
    PlatformId,
    PlatformHighlightText,
    WORKFLOW_STATES,
    PlatformTextConfig,
    PublishingPreset,
    VideoStyle,
    TimestampRange,
    TranscriptSegment,
    TranscriptSegmentId,
    TranscriptWord,
)
from grand_wizard_backend.http_api import route
from grand_wizard_backend.pipeline import RuntimeConfigurationError, build_runtime_pipeline
from grand_wizard_backend.serialization import decode_clip_job, to_primitive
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
from grand_wizard_backend.video_styles import ass_text, cut_transcript, srt_text, subtitle_cues, tight_edit_ranges


OWNER_TOKEN = "configured-test-token"
AUTH_HEADERS = {"Authorization": f"Bearer {OWNER_TOKEN}"}
JOB_ID = MediaSourceId("raw-gameplay")


class FirebaseProductionStorageTests(unittest.TestCase):
    def test_loader_downloads_owner_scoped_configured_bucket_source_to_temp(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            bucket.blobs["uploads/owner-browser/default/session/raw-gameplay.mp4"] = RecordingBlob(data=b"video-source")
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)

            loaded = loader.load_source(
                MediaSourceLoadRequest(
                    job_id=clip_job_id(),
                    owner_id="owner-browser",
                    source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw-gameplay.mp4"),
                )
            )

            self.assertEqual(Path(loaded.local_path).read_bytes(), b"video-source")
            self.assertTrue(str(loaded.local_path).startswith(temp_dir))
            metadata = json.loads(Path(f"{loaded.local_path}.source.json").read_text())
            self.assertEqual(metadata["identity"]["job_id"], clip_job_id().value)
            self.assertEqual(metadata["identity"]["owner_id"], "owner-browser")
            self.assertEqual(metadata["identity"]["bucket_name"], "grand-wizard-test.appspot.com")
            self.assertEqual(metadata["identity"]["blob_name"], "uploads/owner-browser/default/session/raw-gameplay.mp4")
            self.assertEqual(metadata["identity"]["generation"], "1")
            self.assertEqual(bucket.blobs["uploads/owner-browser/default/session/raw-gameplay.mp4"].downloads, 1)

    def test_generation_identity_ignores_metadata_only_freshness_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            source_blob = RecordingBlob(data=b"video-source", generation="source-generation-01")
            bucket.blobs["uploads/owner-browser/default/session/raw-gameplay.mp4"] = source_blob
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            request = MediaSourceLoadRequest(
                job_id=clip_job_id(),
                owner_id="owner-browser",
                source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw-gameplay.mp4"),
            )

            loaded = loader.load_source(request)
            metadata = json.loads(Path(f"{loaded.local_path}.source.json").read_text())
            self.assertEqual(metadata["identity"]["generation"], "source-generation-01")
            self.assertIsNone(metadata["identity"]["freshness"])

            source_blob.etag = "metadata-only-etag"
            source_blob.updated = "metadata-only-update"
            source_blob.metadata = {"checksum": "metadata-only-checksum"}

            reused = loader.load_source(request)

            self.assertEqual(reused.local_path, loaded.local_path)
            self.assertEqual(Path(reused.local_path).read_bytes(), b"video-source")
            self.assertEqual(source_blob.downloads, 1)


    def test_new_loader_reuses_valid_source_sidecar_without_download(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            source_blob = RecordingBlob(data=b"video-source", generation="source-generation-01")
            bucket.blobs["uploads/owner-browser/default/session/raw-gameplay.mp4"] = source_blob
            request = MediaSourceLoadRequest(
                job_id=clip_job_id(),
                owner_id="owner-browser",
                source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw-gameplay.mp4"),
            )
            first_loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            loaded = first_loader.load_source(request)
            source_blob.downloads = 0

            second_loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            reused = second_loader.load_source(request)

            self.assertEqual(reused.local_path, loaded.local_path)
            self.assertEqual(Path(reused.local_path).read_bytes(), b"video-source")
            self.assertEqual(source_blob.downloads, 0)

    def test_ffmpeg_extraction_and_render_reuse_one_verified_firebase_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            source_blob = RecordingBlob(data=b"video-source", generation="source-generation-01")
            bucket.blobs["uploads/owner-browser/default/session/raw-gameplay.mp4"] = source_blob
            runner = RecordingFfmpegRunner()
            processor = FfmpegMediaProcessor(
                LocalAssetStore(),
                FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=runner,
                probe_runner=RecordingClipProbe(duration_ms=4_000),
            )
            source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw-gameplay.mp4")

            processor.extract_audio(
                AudioExtractionRequest(job_id=clip_job_id(), owner_id="owner-browser", source=source, batch_duration_ms=30_000)
            )
            processor.render_clip(
                ClipRenderRequest(
                    job_id=clip_job_id(),
                    owner_id="owner-browser",
                    source=source,
                    highlight=HighlightRange(
                        highlight_id=HighlightId("highlight-01"),
                        source_range=TimestampRange(1_000, 5_000),
                        title="Hook",
                        reason="Strong standalone moment",
                        source_segment_ids=(TranscriptSegmentId("seg-01"),),
                    ),
                )
            )

            self.assertEqual(source_blob.downloads, 1)
            self.assertTrue(all("-nostdin" in command for command in runner.commands))
            self.assertTrue(all(("-hide_banner", "-loglevel", "error") == command[2:5] for command in runner.commands))
            audio_source_path = runner.commands[0][runner.commands[0].index("-i") + 1]
            clip_source_path = runner.commands[1][runner.commands[1].index("-i") + 1]
            self.assertEqual(audio_source_path, clip_source_path)
            self.assertEqual(Path(audio_source_path).read_bytes(), b"video-source")

    def test_render_clip_reuses_one_source_context_for_multiple_highlights(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"video-source")
            runner = RecordingFfmpegRunner()
            probe = RecordingClipProbe(duration_ms=4_000)
            loader = StaticMediaSourceLoader(str(source_path))
            processor = FfmpegMediaProcessor(
                LocalAssetStore(),
                loader,
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=runner,
                probe_runner=probe,
            )
            source = media_source("file://source.mp4")

            for highlight_id, start_ms in (("highlight-01", 1_000), ("highlight-02", 8_000)):
                processor.render_clip(
                    ClipRenderRequest(
                        job_id=clip_job_id(),
                        owner_id="owner-browser",
                        source=source,
                        highlight=HighlightRange(
                            highlight_id=HighlightId(highlight_id),
                            source_range=TimestampRange(start_ms, start_ms + 4_000),
                            title="Hook",
                            reason="Strong standalone moment",
                            source_segment_ids=(TranscriptSegmentId("seg-01"),),
                        ),
                    )
                )

            source_probe_commands = [
                command
                for command in probe.commands
                if any(part.startswith("-frames:") for part in command)
            ]
            self.assertEqual(loader.calls, 1)
            self.assertEqual(len(source_probe_commands), 2)
            self.assertEqual(len(runner.commands), 2)


    def test_loader_refreshes_same_size_stale_source_with_restored_mtime(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            source_blob = RecordingBlob(data=b"source", generation="source-generation-01")
            bucket.blobs["uploads/owner-browser/default/session/raw-gameplay.mp4"] = source_blob
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            request = MediaSourceLoadRequest(
                job_id=clip_job_id(),
                owner_id="owner-browser",
                source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw-gameplay.mp4"),
            )

            loaded = loader.load_source(request)
            materialized_path = Path(loaded.local_path)
            original_stat = materialized_path.stat()
            materialized_path.write_bytes(b"staled")
            os.utime(materialized_path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))

            refreshed = loader.load_source(request)

            self.assertEqual(refreshed.local_path, loaded.local_path)
            self.assertEqual(materialized_path.read_bytes(), b"source")
            self.assertEqual(source_blob.downloads, 2)

    def test_loader_refreshes_missing_empty_or_stale_materialized_source_before_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            source_blob = RecordingBlob(data=b"source", generation=None)
            bucket.blobs["uploads/owner-browser/default/session/raw-gameplay.mp4"] = source_blob
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            request = MediaSourceLoadRequest(
                job_id=clip_job_id(),
                owner_id="owner-browser",
                source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw-gameplay.mp4"),
            )

            loaded = loader.load_source(request)
            materialized_path = Path(loaded.local_path)
            metadata = json.loads(Path(f"{loaded.local_path}.source.json").read_text())
            self.assertIsNone(metadata["identity"]["generation"])
            self.assertIn("size=6", metadata["identity"]["freshness"])
            self.assertEqual(source_blob.downloads, 1)

            materialized_path.unlink()
            source_blob.data = b"fresh"
            self.assertEqual(Path(loader.load_source(request).local_path).read_bytes(), b"fresh")
            self.assertEqual(source_blob.downloads, 2)

            materialized_path.write_bytes(b"")
            self.assertEqual(Path(loader.load_source(request).local_path).read_bytes(), b"fresh")
            self.assertEqual(source_blob.downloads, 3)

            materialized_path.write_bytes(b"stale")
            os.utime(materialized_path, (1, 1))
            self.assertEqual(Path(loader.load_source(request).local_path).read_bytes(), b"fresh")
            self.assertEqual(source_blob.downloads, 4)

    def test_loader_refreshes_when_firebase_generation_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            source_blob = RecordingBlob(data=b"first-generation", generation="1")
            bucket.blobs["uploads/owner-browser/default/session/raw-gameplay.mp4"] = source_blob
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            request = MediaSourceLoadRequest(
                job_id=clip_job_id(),
                owner_id="owner-browser",
                source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw-gameplay.mp4"),
            )

            loaded = loader.load_source(request)
            self.assertEqual(Path(loaded.local_path).read_bytes(), b"first-generation")
            source_blob.data = b"second-generation"
            source_blob.generation = "2"

            refreshed = loader.load_source(request)

            self.assertEqual(Path(refreshed.local_path).read_bytes(), b"second-generation")
            self.assertEqual(source_blob.downloads, 2)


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
                "https://storage.googleapis.com/grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4",
                "gs://other-bucket/uploads/owner-browser/default/session/raw.mp4",
                "gs://grand-wizard-test.appspot.com/uploads/other-owner/session/raw.mp4",
                "gs://grand-wizard-test.appspot.com/uploads/owner-browser/rival-account/session/raw.mp4",
                "gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/../raw.mp4",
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
                probe_runner=RecordingClipProbe(duration_ms=5_000),
                clip_encoder_preset="ultrafast",
                clip_max_edge_px=1920,
            )
            source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw-gameplay.mp4", duration_ms=65_000)

            audio = processor.extract_audio(
                AudioExtractionRequest(job_id=clip_job_id(), owner_id="owner-browser", source=source, batch_duration_ms=30_000)
            )

            self.assertEqual([batch.source_range for batch in audio.batches], [TimestampRange(0, 30_000), TimestampRange(30_000, 60_000), TimestampRange(60_000, 65_000)])
            self.assertTrue(all(batch.uri == f"local://assets/{batch.asset_id.value}" for batch in audio.batches))
            self.assertTrue(all(asset_store.get_bytes(batch.asset_id).startswith(b"ffmpeg:") for batch in audio.batches))
            first_audio_args = runner.commands[0]
            self.assertTrue(str(first_audio_args[-1]).endswith(".m4a"))
            self.assertIn("aac", first_audio_args)
            self.assertIn("48k", first_audio_args)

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
            self.assertIsNotNone(clip.timing_verification)
            self.assertTrue(clip.timing_verification.verified)
            self.assertEqual(clip.timing_verification.tolerance_ms, CLIP_TIMING_TOLERANCE_MS)
            self.assertEqual(narrated.source_range, highlight.source_range)
            self.assertEqual(narrated.narration_asset_id, MediaAssetId("narration-01"))
            self.assertIn("-ss", runner.commands[0])
            render_args = runner.commands[3]
            self.assertLess(render_args.index("-i"), render_args.index("-filter_complex"))
            self.assertIn("libx264", render_args)
            self.assertIn("aac", render_args)
            self.assertEqual(render_args[render_args.index("-preset") + 1], "ultrafast")
            filter_graph = render_args[render_args.index("-filter_complex") + 1]
            self.assertIn("trim=start=10.000:duration=5.000", filter_graph)
            self.assertIn("atrim=start=10.000:duration=5.000", filter_graph)
            self.assertIn("scale=", filter_graph)
            self.assertIn("1920", filter_graph)
            self.assertIn("-copyts", render_args)

    def test_audio_extraction_runs_concurrently_and_keeps_source_order(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"source")
            runner = RecordingFfmpegRunner()
            all_started = Barrier(4, timeout=5)
            last_finished = Event()

            def extract_out_of_order(args):
                all_started.wait()
                start = args[args.index("-ss") + 1]
                if start == "0.000":
                    self.assertTrue(last_finished.wait(5), "batches were extracted sequentially")
                runner(args)
                if start == "2700.000":
                    last_finished.set()

            asset_store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                asset_store,
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=extract_out_of_order,
            )
            source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw-gameplay.mp4", duration_ms=3_600_000)

            audio = processor.extract_audio(AudioExtractionRequest(job_id=clip_job_id(), owner_id="owner-browser", source=source))

            self.assertEqual(
                [batch.source_range for batch in audio.batches],
                [
                    TimestampRange(0, 900_000),
                    TimestampRange(900_000, 1_800_000),
                    TimestampRange(1_800_000, 2_700_000),
                    TimestampRange(2_700_000, 3_600_000),
                ],
            )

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
                probe_runner=RecordingClipProbe(duration_ms=1_000),
            )
            long_job_id = ClipJobId("job-" + "long-" * 35)
            source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw-gameplay.mp4", duration_ms=1_000)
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
                    ClipRenderRequest(job_id=clip_job_id(), owner_id="owner-browser", source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4", duration_ms=65_000), highlight=highlight)
                )

    def test_render_fails_closed_when_probe_reports_keyframe_sized_snap(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"source")
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-01"),
                source_range=TimestampRange(2_350, 6_650),
                title="Bad snap",
                reason="Would start on an earlier keyframe",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )
            asset_store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                asset_store,
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=RecordingFfmpegRunner(),
                probe_runner=RecordingClipProbe(duration_ms=4_300, video_start_ms=-350.0),
            )

            with self.assertRaisesRegex(ValueError, "timing verification failed"):
                processor.render_clip(
                    ClipRenderRequest(
                        job_id=clip_job_id(),
                        owner_id="owner-browser",
                        source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4", duration_ms=8_000),
                        highlight=highlight,
                    )
                )
            with self.assertRaises(KeyError):
                asset_store.get_bytes(MediaAssetId("job-raw-gameplay-highlight-01-clip"))


    def test_render_allows_container_duration_span_when_boundaries_are_in_tolerance(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"source")
            asset_store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                asset_store,
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=RecordingFfmpegRunner(),
                probe_runner=RecordingClipProbe(
                    duration_ms=5_062,
                    video_start_ms=-31.0,
                    video_end_ms=5_031.0,
                    audio_start_ms=-31.0,
                    audio_end_ms=5_031.0,
                ),
            )
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-01"),
                source_range=TimestampRange(10_000, 15_000),
                title="Boundary rounded",
                reason="Encoded packets can straddle requested boundaries without drifting out of tolerance",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )

            clip = processor.render_clip(
                ClipRenderRequest(
                    job_id=clip_job_id(),
                    owner_id="owner-browser",
                    source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4", duration_ms=65_000),
                    highlight=highlight,
                )
            )

            timing = clip.timing_verification
            self.assertIsNotNone(timing)
            self.assertEqual(timing.duration_offset_ms, 62.0)
            self.assertLessEqual(abs(timing.video_start_offset_ms), CLIP_TIMING_TOLERANCE_MS)
            self.assertLessEqual(abs(timing.video_end_offset_ms), CLIP_TIMING_TOLERANCE_MS)
            self.assertLessEqual(abs(timing.audio_start_offset_ms), CLIP_TIMING_TOLERANCE_MS)
            self.assertLessEqual(abs(timing.audio_end_offset_ms), CLIP_TIMING_TOLERANCE_MS)
            self.assertTrue(asset_store.get_bytes(clip.asset_id).startswith(b"ffmpeg:"))


    def test_render_allows_reported_video_end_rounding_without_hiding_start_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"source")
            asset_store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                asset_store,
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=RecordingFfmpegRunner(),
                probe_runner=RecordingClipProbe(
                    duration_ms=5_079,
                    video_start_ms=0.0,
                    video_end_ms=5_079.0,
                    audio_start_ms=0.0,
                    audio_end_ms=5_006.166,
                ),
            )
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-01"),
                source_range=TimestampRange(10_000, 15_000),
                title="Frame rounded",
                reason="Encoded video frames can straddle the requested end boundary",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )

            clip = processor.render_clip(
                ClipRenderRequest(
                    job_id=clip_job_id(),
                    owner_id="owner-browser",
                    source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4", duration_ms=65_000),
                    highlight=highlight,
                )
            )

            timing = clip.timing_verification
            self.assertIsNotNone(timing)
            self.assertEqual(timing.video_end_offset_ms, 79.0)
            self.assertEqual(timing.max_audio_video_boundary_skew_ms, 73.0)
            self.assertTrue(asset_store.get_bytes(clip.asset_id).startswith(b"ffmpeg:"))

    def test_render_timing_verification_honors_output_edit_lists(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"source")
            probe = RecordingClipProbe(duration_ms=5_000)
            processor = FfmpegMediaProcessor(
                LocalAssetStore(),
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=RecordingFfmpegRunner(),
                probe_runner=probe,
            )
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-01"),
                source_range=TimestampRange(10_000, 15_000),
                title="AAC priming-safe",
                reason="Output edit lists describe codec delay that players honor",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )

            processor.render_clip(
                ClipRenderRequest(
                    job_id=clip_job_id(),
                    owner_id="owner-browser",
                    source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4", duration_ms=65_000),
                    highlight=highlight,
                )
            )

            self.assertFalse(any("-ignore_editlist" in command for command in probe.commands))

    def test_render_fails_closed_when_rendered_content_starts_on_keyframe_snap(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            ffmpeg_executable = _ffmpeg_executable()
            source_path = temp_path / "sparse-gop-source.mp4"
            _write_sparse_gop_fixture(ffmpeg_executable, source_path)
            asset_store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                asset_store,
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable=ffmpeg_executable,
                runner=KeyframeSnappingFfmpegRunner(ffmpeg_executable, snapped_start_ms=2_000),
            )
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-01"),
                source_range=TimestampRange(2_350, 6_650),
                title="Bad snap",
                reason="Would start on an earlier keyframe",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )

            with self.assertRaisesRegex(ValueError, "video start offset .*exceeds"):
                processor.render_clip(
                    ClipRenderRequest(
                        job_id=clip_job_id(),
                        owner_id="owner-browser",
                        source=media_source(f"file://{source_path}", duration_ms=8_000),
                        highlight=highlight,
                    )
                )
            with self.assertRaises(KeyError):
                asset_store.get_bytes(MediaAssetId("job-raw-gameplay-highlight-01-clip"))

    def test_render_fails_closed_when_expected_audio_stream_is_missing_from_output(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            ffmpeg_executable = _ffmpeg_executable()
            source_path = temp_path / "source-with-audio-and-video.mp4"
            _write_sparse_gop_fixture(ffmpeg_executable, source_path)
            asset_store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                asset_store,
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable=ffmpeg_executable,
                runner=DroppingAudioFfmpegRunner(ffmpeg_executable),
            )
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-01"),
                source_range=TimestampRange(2_350, 6_650),
                title="Dropped audio",
                reason="Output must keep retained source streams",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )

            with self.assertRaisesRegex(ValueError, "output missing expected audio stream"):
                processor.render_clip(
                    ClipRenderRequest(
                        job_id=clip_job_id(),
                        owner_id="owner-browser",
                        source=media_source(f"file://{source_path}", duration_ms=8_000),
                        highlight=highlight,
                    )
                )
            with self.assertRaises(KeyError):
                asset_store.get_bytes(MediaAssetId("job-raw-gameplay-highlight-01-clip"))

    def test_render_fails_closed_when_probe_payload_is_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            source_path.write_bytes(b"source")
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-01"),
                source_range=TimestampRange(1_000, 2_000),
                title="Malformed probe",
                reason="Probe data must fail closed",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )
            asset_store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                asset_store,
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=RecordingFfmpegRunner(),
                probe_runner=lambda _: "#format: frame checksums\n0, bad\n",
            )

            with self.assertRaisesRegex(ValueError, "timing probe malformed"):
                processor.render_clip(
                    ClipRenderRequest(
                        job_id=clip_job_id(),
                        owner_id="owner-browser",
                        source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4", duration_ms=8_000),
                        highlight=highlight,
                    )
                )
            with self.assertRaises(KeyError):
                asset_store.get_bytes(MediaAssetId("job-raw-gameplay-highlight-01-clip"))

    def test_render_clip_cuts_non_keyframe_real_media_and_preserves_source_time_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            ffmpeg_executable = _ffmpeg_executable()
            source_path = temp_path / "sparse-gop-source.mp4"
            _write_sparse_gop_fixture(ffmpeg_executable, source_path)
            asset_store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                asset_store,
                StaticMediaSourceLoader(str(source_path)),
                temp_dir=temp_dir,
                ffmpeg_executable=ffmpeg_executable,
            )
            highlight = HighlightRange(
                highlight_id=HighlightId("highlight-01"),
                source_range=TimestampRange(2_350, 6_650),
                title="Between keyframes",
                reason="Exercises accurate clipping away from GOP boundaries",
                source_segment_ids=(TranscriptSegmentId("seg-01"), TranscriptSegmentId("seg-02")),
            )
            clip = processor.render_clip(
                ClipRenderRequest(
                    job_id=clip_job_id(),
                    owner_id="owner-browser",
                    source=media_source(f"file://{source_path}", duration_ms=8_000),
                    highlight=highlight,
                )
            )

            self.assertEqual(clip.source_range, highlight.source_range)
            timing = clip.timing_verification
            self.assertIsNotNone(timing)
            self.assertTrue(timing.verified)
            self.assertEqual(timing.tolerance_ms, CLIP_TIMING_TOLERANCE_MS)
            self.assertLessEqual(abs(timing.duration_offset_ms), CLIP_TIMING_TOLERANCE_MS)
            self.assertLessEqual(abs(timing.video_start_offset_ms), CLIP_TIMING_TOLERANCE_MS)
            self.assertLessEqual(abs(timing.video_end_offset_ms), CLIP_TIMING_TOLERANCE_MS)
            self.assertLessEqual(abs(timing.audio_start_offset_ms), CLIP_TIMING_TOLERANCE_MS)
            self.assertLessEqual(abs(timing.audio_end_offset_ms), CLIP_TIMING_TOLERANCE_MS)
            self.assertLessEqual(timing.max_audio_video_boundary_skew_ms, CLIP_TIMING_TOLERANCE_MS)
            self.assertLessEqual(timing.stream_duration_mismatch_ms, CLIP_TIMING_TOLERANCE_MS)

            rendered_path = temp_path / "rendered-from-asset.mp4"
            rendered_path.write_bytes(asset_store.get_bytes(clip.asset_id))
            first_frame_luma = _first_decoded_luma(ffmpeg_executable, rendered_path, ignore_editlist=True)
            keyframe_luma = _first_decoded_luma(ffmpeg_executable, source_path, start_ms=2_000)
            requested_luma = _first_decoded_luma(ffmpeg_executable, source_path, start_ms=2_350)
            self.assertLess(abs(first_frame_luma - requested_luma), 8)
            self.assertGreater(abs(first_frame_luma - keyframe_luma), 25)

            source_audio = _decode_audio_samples(ffmpeg_executable, source_path, start_ms=2_000, duration_ms=1_200)
            clip_audio = _decode_audio_samples(
                ffmpeg_executable,
                rendered_path,
                start_ms=0,
                duration_ms=750,
                ignore_editlist=True,
            )
            measured_audio_start_ms = _best_audio_source_offset_ms(source_audio, clip_audio, base_source_ms=2_000)
            self.assertLessEqual(abs(measured_audio_start_ms - highlight.source_range.start_ms), CLIP_TIMING_TOLERANCE_MS)

            transcript = transcript_segment("seg-01", 2_300, 4_100)
            full_text_output = FullTextOutputArtifact(
                asset_id=MediaAssetId("full-text"),
                uri="local://jobs/job-raw-gameplay/full-text.json",
                transcript_text="The hook lands clearly.",
                summary="A concise source-time summary.",
                segment_count=1,
            )
            highlight_text = HighlightTextOutputArtifact(
                highlight_id=highlight.highlight_id,
                by_platform={
                    PlatformId("tiktok"): PlatformHighlightText(
                        platform_id=PlatformId("tiktok"),
                        headline="Hook",
                        caption="The original source-time hook lands clearly.",
                        tags=("#gw",),
                    )
                },
            )
            job = ClipJob(
                job_id=clip_job_id(),
                owner_id="owner-browser",
                source=media_source(f"file://{source_path}", duration_ms=8_000),
                state=ClipJobState.DELIVERED,
                state_history=tuple(JobStateEvent(state, index) for index, state in enumerate(WORKFLOW_STATES)),
                transcript_segments=(transcript,),
                highlights=(highlight,),
                rendered_clips=(clip,),
                full_text_output=full_text_output,
                highlight_text_outputs=(highlight_text,),
                delivery=DeliveryManifest(
                    clip_assets=(clip,),
                    full_text_output=full_text_output,
                    highlight_text_outputs=(highlight_text,),
                ),
            )
            payload = to_primitive(job)
            decoded = decode_clip_job(payload)
            self.assertEqual(decoded.highlights[0].source_range, highlight.source_range)
            self.assertEqual(decoded.highlights[0].source_segment_ids, highlight.source_segment_ids)
            self.assertEqual(decoded.transcript_segments[0].source_range, transcript.source_range)
            self.assertEqual(decoded.rendered_clips[0].source_range, highlight.source_range)
            self.assertEqual(decoded.delivery.clip_assets[0].source_range, highlight.source_range)
            self.assertEqual(decoded.delivery.highlight_text_outputs[0].by_platform[PlatformId("tiktok")].caption, highlight_text.by_platform[PlatformId("tiktok")].caption)
            self.assertEqual(decoded.delivery.clip_assets[0].timing_verification, timing)


class AudioBoundaryCorrelationTests(unittest.TestCase):
    def test_alignment_preserves_gain_offset_and_both_sample_phases(self) -> None:
        random = Random(412)
        source = [0] * 400 + [random.randrange(-12_000, 12_000) for _ in range(8_000)]
        for sample_rate, offset, length in ((8_000, 1_240, 4_000), (1_000, 557, 3_999)):
            with self.subTest(sample_rate=sample_rate):
                output = [int(value * 0.7) + 500 for value in source[offset:offset + length]]
                measured = measure_audio_source_offset_ms(
                    source, output, base_source_ms=2_000,
                    sample_rate_hz=sample_rate, requested_start_ms=2_000,
                )
                self.assertEqual(measured, 2_000 + offset * 1_000 / sample_rate)

    def test_repeated_audio_prefers_the_requested_cut_when_scores_tie(self) -> None:
        source = [100, -200, 300, -400] * 2_000
        self.assertEqual(measure_audio_source_offset_ms(
            source, source[:4_000], base_source_ms=1_000,
            sample_rate_hz=8_000, requested_start_ms=1_123,
        ), 1_123)

    def test_empty_and_silent_probes_fail_closed(self) -> None:
        for source, output, message in (
            ([], [1, -1], "samples were empty"),
            ([1, 2, 3, 4], [32_767] * 4, "output window was silent"),
            ([32_767] * 5_000, [1, 2, 3, 4], "source window was silent"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    measure_audio_source_offset_ms(
                        source, output, base_source_ms=0,
                        sample_rate_hz=8_000, requested_start_ms=0,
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
            client = RecordingTranscriptionOpenAIClient(words=[{"word": "Segment", "start": 1.0, "end": 2.5}])
            transcriber = OpenAIWhisperTranscriptionService(client, audio_batch_file_loader, model="whisper-test")

            result = transcriber.transcribe(TranscriptionRequest(job_id=clip_job_id(), audio_batches=batches))

            self.assertEqual(result.segments[0].source_range, TimestampRange(1_000, 2_500))
            self.assertEqual(result.segments[1].source_range, TimestampRange(31_000, 32_500))
            self.assertEqual(result.segments[0].words, (TranscriptWord(TimestampRange(1_000, 2_500), "Segment"),))
            self.assertEqual(result.segments[1].words, (TranscriptWord(TimestampRange(31_000, 32_500), "Segment"),))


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


class PublishingPresetMediaTests(unittest.TestCase):
    @staticmethod
    def preset(preset_id: str = "fast", platform: str = "tiktok", pacing: str = "tight") -> PublishingPreset:
        return PublishingPreset(
            preset_id=preset_id, owner_id="owner-browser", display_name=preset_id,
            platform_id=PlatformId(platform),
            video_style=VideoStyle("fast-insight", "Fast Insight", "A complete concise idea", 1_000, 90_000, "fit", pacing),
            subtitle_style="bold", caption_style_prompt="Use only the selected speech.", max_caption_chars=80,
        )

    @staticmethod
    def speech() -> TranscriptSegment:
        return TranscriptSegment(
            TranscriptSegmentId("speech"), TimestampRange(1_000, 6_500),
            "Keep context. Explain clearly. Finish.", 0.99,
            (
                TranscriptWord(TimestampRange(1_000, 1_400), "Keep"),
                TranscriptWord(TimestampRange(1_400, 1_800), "context."),
                TranscriptWord(TimestampRange(3_300, 3_600), "Explain"),
                TranscriptWord(TimestampRange(3_600, 4_200), "clearly."),
                TranscriptWord(TimestampRange(5_800, 6_300), "Finish."),
            ),
        )

    def test_tight_edits_keep_every_word_and_remap_subtitles_without_fabricating_times(self) -> None:
        segment = self.speech()
        edits = tight_edit_ranges(segment.source_range, (segment,))
        self.assertEqual(edits, (TimestampRange(1_000, 1_980), TimestampRange(3_120, 4_380), TimestampRange(5_620, 6_500)))
        highlight = HighlightRange(HighlightId("fast-cut"), segment.source_range, "Keep context", "Complete explanation", (segment.segment_id,), "fast", edits)
        cues = subtitle_cues(highlight, (segment,), "bold")
        self.assertEqual([(cue.start_ms, cue.end_ms, cue.text) for cue in cues], [
            (0, 800, "Keep context."), (1_160, 2_060, "Explain clearly."), (2_420, 2_920, "Finish."),
        ])
        self.assertIn("00:00:01,160 --> 00:00:02,060", srt_text(cues))
        # Emphasis keeps the whole phrase visible and changes only during the real word.
        ass = ass_text(cues, self.preset(), highlight.title)
        emphasized = [row for row in ass.splitlines() if "\\c&H64E8FF&" in row]
        self.assertTrue(any("0:00:00.40,0:00:00.80" in row and "Keep " in row and "context." in row for row in emphasized))
        incomplete = replace(segment, words=segment.words[:-1])
        self.assertEqual(tight_edit_ranges(segment.source_range, (incomplete,)), ())
        partial = replace(highlight, source_range=TimestampRange(1_200, 4_000), edit_ranges=())
        with self.assertRaisesRegex(ValueError, "real word timestamps"):
            cut_transcript(partial, (replace(segment, words=()),))
        with self.assertRaisesRegex(ValueError, "cuts through a transcribed word"):
            cut_transcript(partial, (segment,))

    def test_partial_word_timings_preserve_negation_in_readable_anchored_phrases(self) -> None:
        segment = TranscriptSegment(
            TranscriptSegmentId("partial-words"), TimestampRange(0, 4_500),
            "Keep important context because a short clip should not change what the original speaker meant.",
            0.99,
            tuple(TranscriptWord(TimestampRange(start, end), text) for start, end, text in (
                (0, 250, "Keep"), (250, 650, "important"), (650, 1_100, "context"),
                (1_100, 1_450, "because"), (1_450, 1_500, "a"), (1_500, 1_750, "short"),
                (1_750, 2_000, "clip"), (2_000, 2_300, "should"),
                # The provider transcribed "not", but returned no usable word timing.
                (2_500, 2_800, "change"), (2_800, 3_000, "what"), (3_000, 3_200, "the"),
                (3_200, 3_500, "original"), (3_500, 3_900, "speaker"), (3_900, 4_500, "meant."),
            )),
        )
        highlight = HighlightRange(HighlightId("partial-words"), segment.source_range, "Preserve meaning", "Complete thought", (segment.segment_id,))
        cues = subtitle_cues(highlight, (segment,), "bold")
        self.assertEqual(" ".join(cue.text for cue in cues), segment.text)
        self.assertIn("should not change", srt_text(cues))
        genuine_boundaries = {segment.source_range.start_ms, segment.source_range.end_ms, *(word.source_range.start_ms for word in segment.words)}
        self.assertTrue(all(cue.start_ms in genuine_boundaries and cue.end_ms in genuine_boundaries for cue in cues))
        ass = ass_text(cues, self.preset(), highlight.title)
        for row in ass.splitlines():
            if row.startswith("Dialogue:") and "not" in row:
                self.assertNotIn("\\c&H64E8FF&", row)

    def test_preset_selector_preserves_context_without_generic_lookback(self) -> None:
        segment = self.speech()
        prior = TranscriptSegment(TranscriptSegmentId("prior"), TimestampRange(0, 800), "Unrelated setup.", 0.99)
        selection = {"highlights": [{
            "id": "cut", "start_ms": 1_100, "end_ms": 6_500, "title": "Keep context",
            "reason": "A complete explanation",
        }]}
        review = {"reviews": {"candidate_1": {
            "keep": True, "self_contained": True, "complete_payoff": True,
            "clear_opening": True, "useful_or_engaging": True,
            "reason": "The context instruction and its explanation both finish.",
            "main_point": "Preserve context and finish the explanation.",
            "payoff_cue_ids": [1], "support_cue_ids": [2, 3],
        }}}
        client = RecordingResponsesClient(selection, review)
        request = HighlightSelectionRequest(
            job_id=clip_job_id(), source=media_source("file://unused", duration_ms=8_000),
            transcript_segments=(prior, segment), publishing_preset=self.preset(),
        )
        highlight = OpenAIResponsesHighlightSelector(client, "gpt-test").select(request).highlights[0]
        self.assertEqual(highlight.source_range, segment.source_range)
        self.assertEqual(highlight.source_segment_ids, (segment.segment_id,))
        self.assertEqual(sum(interval.duration_ms for interval in highlight.edit_ranges), 3_120)
        reviewed_cut = json.loads(client.requests[1]["input"])["candidates"]["candidate_1"]
        self.assertEqual(reviewed_cut["edit_ranges"], [
            {"start_ms": 1_000, "end_ms": 1_980}, {"start_ms": 3_120, "end_ms": 4_380}, {"start_ms": 5_620, "end_ms": 6_500},
        ])
        self.assertEqual([cue["text"] for cue in reviewed_cut["audible_transcript"]], ["Keep context.", "Explain clearly.", "Finish."])
        natural_preset = self.preset(pacing="natural")
        natural_preset = replace(natural_preset, video_style=replace(natural_preset.video_style, max_duration_ms=5_000))
        review["reviews"]["candidate_1"]["support_cue_ids"] = [1]
        natural = OpenAIResponsesHighlightSelector(RecordingResponsesClient(selection, review), "gpt-test").select(
            replace(request, publishing_preset=natural_preset)
        ).highlights[0]
        self.assertEqual(natural.source_range, segment.source_range)
        self.assertEqual(natural.edit_ranges, ())

    def test_preset_selector_derives_opaque_references_from_overlapping_speech(self) -> None:
        segments = (
            transcript_segment("unrelated-before", 0, 1_000),
            transcript_segment("seg-17-03", 1_000, 2_000),
            transcript_segment("seg-92-01", 2_000, 3_000),
            transcript_segment("unrelated-after", 3_000, 4_000),
        )
        request = HighlightSelectionRequest(
            job_id=clip_job_id(), source=media_source("file://unused", duration_ms=5_000),
            transcript_segments=segments, publishing_preset=self.preset(pacing="natural"),
        )
        selection = {"id": "cut", "start_ms": 1_000, "end_ms": 3_000, "title": "Complete idea", "reason": "Keep the selected speech"}
        client = RecordingResponsesClient({"highlights": [selection]}, {"reviews": {"candidate_1": {
            "keep": True, "self_contained": True, "complete_payoff": True,
            "clear_opening": True, "useful_or_engaging": True,
            "reason": "The selected speech establishes and resolves its point.",
            "main_point": "The hook is delivered clearly.",
            "payoff_cue_ids": [1], "support_cue_ids": [1],
        }}})
        result = OpenAIResponsesHighlightSelector(client, "gpt-test").select(request)
        self.assertEqual(result.highlights[0].source_range, TimestampRange(1_000, 3_000))
        self.assertEqual(result.highlights[0].source_segment_ids, (segments[1].segment_id, segments[2].segment_id))
        silent_selection = dict(selection, start_ms=4_000, end_ms=5_000)
        with self.assertRaises(ValueError):
            OpenAIResponsesHighlightSelector(RecordingResponsesClient({"highlights": [silent_selection]}), "gpt-test").select(request)

    def test_invalid_word_times_are_not_replaced_with_batch_or_invented_word_ranges(self) -> None:
        client = RecordingTranscriptionOpenAIClient(
            [{"start": 1, "end": 3, "text": "Real missing", "avg_logprob": -0.05}],
            words=[
                {"word": "Real", "start": 1, "end": 1.7},
                {"word": "missing", "start": float("nan"), "end": 3},
                {"word": "escaped", "start": 90, "end": 91},
            ],
        )
        batch = AudioBatch(MediaAssetId("batch"), TimestampRange(30_000, 60_000), "file://unused", 16_000)
        result = OpenAIWhisperTranscriptionService(client, lambda _: b"audio").transcribe(TranscriptionRequest(clip_job_id(), (batch,)))
        self.assertEqual(result.segments[0].words, (TranscriptWord(TimestampRange(31_000, 31_700), "Real"),))

    def test_preset_captions_and_summary_overlap_without_cross_clip_leakage(self) -> None:
        segment = self.speech()
        first = HighlightRange(HighlightId("ig-cut"), TimestampRange(1_000, 1_800), "Unknown outside context", "Do not leak me", (segment.segment_id,), "ig")
        second = HighlightRange(HighlightId("tt-cut"), TimestampRange(3_300, 4_200), "Unknown outside context", "Do not leak me", (segment.segment_id,), "tt")
        presets = (self.preset("ig", "instagram_reels"), self.preset("tt"))

        class CaptionClient:
            def __init__(self):
                self.responses = self
                self.requests = []
                self.wrong_platform = False
                self.all_started = Barrier(3, timeout=5)

            def create(self, **kwargs):
                self.all_started.wait()
                payload = json.loads(kwargs["input"])
                self.requests.append(payload)
                if "preset_id" not in payload:
                    return {"output_text": json.dumps({"summary": "Keep context and explain clearly."})}
                captions = {"ig": "Keep context.", "tt": "Explain clearly."}
                return {"output_text": json.dumps({
                    "platform_id": "x" if self.wrong_platform else payload["platform_id"],
                    "headline": "", "caption": captions[payload["preset_id"]], "tags": [],
                })}

        client = CaptionClient()
        store = LocalAssetStore()
        request = TextGenerationRequest(
            job_id=clip_job_id(), source=media_source("file://unused"), transcript_segments=(segment,),
            highlights=(first, second), publishing_presets=presets,
        )
        result = OpenAIResponsesTextGenerationService(client, store, "gpt-test").generate(request)
        self.assertEqual([set(output.by_platform) for output in result.highlight_text_outputs], [{PlatformId("instagram_reels")}, {PlatformId("tiktok")}])
        prompts = {payload["preset_id"]: payload for payload in client.requests if "preset_id" in payload}
        self.assertEqual([cue["text"] for cue in prompts["ig"]["transcript"]], ["Keep context."])
        self.assertEqual([cue["text"] for cue in prompts["tt"]["transcript"]], ["Explain clearly."])
        self.assertNotIn("Finish.", json.dumps(prompts))
        self.assertNotIn("Do not leak me", json.dumps(prompts))
        self.assertEqual(result.full_text_output.transcript_text, segment.text)
        self.assertTrue(all(not output.by_caption_template for output in result.highlight_text_outputs))
        client.wrong_platform = True
        with self.assertRaisesRegex(ValueError, "wrong platform"):
            OpenAIResponsesTextGenerationService(client, store, "gpt-test").generate(request)

    def test_real_multicut_portrait_render_verifies_edited_duration_and_srt(self) -> None:
        ffmpeg = _ffmpeg_executable()
        segment = self.speech()
        highlight = HighlightRange(
            HighlightId("fast-cut"), segment.source_range, "Keep context", "Complete explanation",
            (segment.segment_id,), "fast", tight_edit_ranges(segment.source_range, (segment,)),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            _write_sparse_gop_fixture(ffmpeg, source_path)
            store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                store, StaticMediaSourceLoader(str(source_path)), temp_dir=temp_dir,
                ffmpeg_executable=ffmpeg, clip_encoder_preset="ultrafast",
            )
            clip = processor.render_clip(ClipRenderRequest(
                job_id=clip_job_id(), owner_id="owner-browser", source=media_source(source_path.as_uri(), 8_000),
                highlight=highlight, publishing_preset=self.preset(), transcript_segments=(segment,),
            ))
            self.assertEqual((clip.video_codec, clip.audio_codec), ("h264", "aac"))
            self.assertEqual(clip.edit_ranges, highlight.edit_ranges)
            self.assertAlmostEqual(clip.timing_verification.measured_duration_ms, 3_120, delta=100)
            self.assertIsNone(clip.timing_verification.video_start_offset_ms)
            self.assertEqual(clip.timing_verification.verification_method, "edited_timeline_and_audio")
            self.assertIn(b"00:00:02,420 --> 00:00:02,920", store.get_bytes(MediaAssetId(f"{clip.asset_id.value}.srt")))
            output_path = Path(temp_dir) / "output.mp4"
            output_path.write_bytes(store.get_bytes(clip.asset_id))
            decoded = subprocess.run(
                (ffmpeg, "-v", "error", "-i", str(output_path), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"),
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ).stdout
            self.assertEqual(len(decoded), 1080 * 1920)

    def test_confident_single_face_can_fill_portrait_without_losing_subject_bounds(self) -> None:
        ffmpeg = _ffmpeg_executable()
        preset = self.preset()
        preset = replace(preset, subtitle_style="none", video_style=replace(preset.video_style, layout="speaker"))
        highlight = HighlightRange(
            HighlightId("portrait"), TimestampRange(0, 1_000), "Speaker",
            "One safely framed speaker", (TranscriptSegmentId("speech"),), preset.preset_id,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.mp4"
            subprocess.run(
                (ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=1280x720:r=30:d=1",
                 "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(source_path)),
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            detector = mock.Mock()
            detector.empty.return_value = False
            detector.detectMultiScale3.return_value = ([(286, 40, 68, 68)], [], [8.0])
            store = LocalAssetStore()
            processor = FfmpegMediaProcessor(
                store, StaticMediaSourceLoader(str(source_path)), temp_dir=temp_dir,
                ffmpeg_executable=ffmpeg, clip_encoder_preset="ultrafast",
            )
            with mock.patch("cv2.CascadeClassifier", return_value=detector):
                clip = processor.render_clip(ClipRenderRequest(
                    job_id=clip_job_id(), owner_id="owner-browser", source=media_source(source_path.as_uri(), 1_000),
                    highlight=highlight, publishing_preset=preset,
                ))
            output_path = Path(temp_dir) / "portrait.mp4"
            output_path.write_bytes(store.get_bytes(clip.asset_id))
            pixels = subprocess.run(
                (ffmpeg, "-v", "error", "-i", str(output_path), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"),
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ).stdout
            # A safe speaker crop fills the portrait. An always-fit regression
            # instead puts the dark letterbox background above the source image.
            self.assertGreater(pixels[300 * 1080 + 540], 50)


class OpenAIResponsesValidationTests(unittest.TestCase):
    def test_bare_review_approval_cannot_authorize_a_cut_without_payoff_evidence(self) -> None:
        background = TranscriptSegment(
            TranscriptSegmentId("background"), TimestampRange(0, 5_000),
            "Customers abandoned checkout because the delivery date appeared after payment.", 0.99,
        )
        client = RecordingResponsesClient(
            {"highlights": [{
                "id": "setup-only", "start_ms": 0, "end_ms": 5_000,
                "title": "How to reduce abandoned checkouts", "reason": "The problem is clear.",
            }]},
            {"reviews": {"candidate_1": {
                "keep": True, "self_contained": True, "complete_payoff": True,
                "clear_opening": True, "useful_or_engaging": True,
                "reason": "The clip explains an important checkout problem.",
            }}},
        )
        with self.assertRaises(ValueError):
            OpenAIResponsesHighlightSelector(client, "gpt-test").select(HighlightSelectionRequest(
                job_id=clip_job_id(), source=media_source("file://unused", duration_ms=5_000),
                transcript_segments=(background,),
            ))

    def test_payoff_and_follow_through_must_both_be_inside_the_final_cut(self) -> None:
        segments = (
            TranscriptSegment(TranscriptSegmentId("setup"), TimestampRange(0, 5_000),
                              "Customers abandoned checkout because delivery dates appeared after payment.", 0.99),
            TranscriptSegment(TranscriptSegmentId("answer"), TimestampRange(5_000, 8_000),
                              "Show the delivery date before payment.", 0.99),
            TranscriptSegment(TranscriptSegmentId("explanation"), TimestampRange(8_000, 13_000),
                              "Customers can then decide whether the timing works before investing effort in checkout.", 0.99),
        )
        review = {"reviews": {"candidate_1": {
            "main_point": "How to reduce abandonment caused by delivery-date uncertainty.",
            "payoff_cue_ids": [2], "support_cue_ids": [3],
            "keep": True, "self_contained": True, "complete_payoff": True,
            "clear_opening": True, "useful_or_engaging": True, "reason": "The fix and its mechanism are explained.",
        }}}
        # A reviewer may borrow its evidence from the full source. Neither a
        # setup-only cut nor an answer without its explanation can use it.
        for end_ms, expected_ids in ((5_000, []), (8_000, []), (13_000, ["scene"])):
            with self.subTest(end_ms=end_ms):
                client = RecordingResponsesClient(
                    {"highlights": [{"id": "scene", "start_ms": 0, "end_ms": end_ms,
                                     "title": "Reduce checkout abandonment", "reason": "An important checkout lesson."}]},
                    review,
                )
                result = OpenAIResponsesHighlightSelector(client, "gpt-test").select(HighlightSelectionRequest(
                    job_id=clip_job_id(), source=media_source("file://unused", duration_ms=13_000),
                    transcript_segments=segments,
                ))
                self.assertEqual([highlight.highlight_id.value for highlight in result.highlights], expected_ids)

    def test_review_evidence_must_resolve_inside_the_final_cut(self) -> None:
        segment = TranscriptSegment(
            TranscriptSegmentId("gearing"), TimestampRange(0, 5_000),
            "The planetary gear reduces speed. It does not reverse the shaft.", 0.99,
        )
        for payoff, support, accepted in (([], [1], False), ([1], [2], False), ([1], [1], True)):
            with self.subTest(payoff=payoff, support=support):
                client = RecordingResponsesClient(
                    {"highlights": [{"id": "gearing", "start_ms": 0, "end_ms": 5_000,
                                     "title": "Slower output without reversal", "reason": "A gearing result."}]},
                    {"reviews": {"candidate_1": {
                        "main_point": "The gear slows output without reversing the shaft.",
                        "payoff_cue_ids": payoff, "support_cue_ids": support,
                        "keep": True, "self_contained": True, "complete_payoff": True,
                        "clear_opening": True, "useful_or_engaging": True, "reason": "The output behavior is stated.",
                    }}},
                )
                result = OpenAIResponsesHighlightSelector(client, "gpt-test").select(HighlightSelectionRequest(
                    job_id=clip_job_id(), source=media_source("file://unused", duration_ms=5_000),
                    transcript_segments=(segment,),
                ))
                self.assertEqual([highlight.highlight_id.value for highlight in result.highlights], ["gearing"] if accepted else [])

    def test_review_accepts_grounded_evidence_without_requiring_asr_quote_formatting(self) -> None:
        words = ("AI", "isn't", "one", "trade", "Nvidia", "gets", "paid", "while", "others", "prove", "economics")
        segment = TranscriptSegment(
            TranscriptSegmentId("analysis"), TimestampRange(0, 5_500),
            "AI isn't one trade: Nvidia gets paid while others prove economics.", 0.99,
            tuple(TranscriptWord(TimestampRange(index * 500, (index + 1) * 500), word) for index, word in enumerate(words)),
        )
        client = RecordingResponsesClient(
            {"highlights": [{"id": "analysis", "start_ms": 0, "end_ms": 5_500,
                             "title": "Different AI economics", "reason": "A concrete business comparison."}]},
            {"reviews": {"candidate_1": {
                "main_point": "AI companies have different business economics.",
                "payoff_cue_ids": [1], "support_cue_ids": [1],
                "keep": True, "self_contained": True, "complete_payoff": True,
                "clear_opening": True, "useful_or_engaging": True,
                "reason": "The clip contrasts Nvidia's revenue with the returns other companies still need to demonstrate.",
            }}},
        )
        result = OpenAIResponsesHighlightSelector(client, "gpt-test").select(HighlightSelectionRequest(
            job_id=clip_job_id(), source=media_source("file://unused", duration_ms=5_500),
            transcript_segments=(segment,),
        ))
        self.assertEqual([highlight.highlight_id.value for highlight in result.highlights], ["analysis"])

    def test_highlight_selector_derives_references_and_rejects_invalid_ranges(self) -> None:
        source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4", duration_ms=20_000)
        segment = transcript_segment("seg-01", 1_000, 4_000)
        selector = OpenAIResponsesHighlightSelector(
            RecordingResponsesClient(
                {"highlights": [{"id": "highlight-01", "start_ms": 1_000, "end_ms": 4_000, "title": "Hook", "reason": "Good"}]},
                {"reviews": {"candidate_1": {
                    "keep": True, "self_contained": True, "complete_payoff": True,
                    "clear_opening": True, "useful_or_engaging": True,
                    "reason": "The hook is understandable and resolves in the audible speech.",
                    "main_point": "The hook is delivered clearly.",
                    "payoff_cue_ids": [1], "support_cue_ids": [1],
                }}},
            ),
            model="gpt-test",
        )

        result = selector.select(HighlightSelectionRequest(job_id=clip_job_id(), source=source, transcript_segments=(segment,)))

        self.assertEqual(result.highlights[0].source_range, TimestampRange(1_000, 4_000))
        self.assertEqual(result.highlights[0].source_segment_ids, (TranscriptSegmentId("seg-01"),))

        invalid_payloads = (
            {"highlights": [{"id": "highlight-01", "start_ms": 1_000, "end_ms": 25_000, "title": "Hook", "reason": "Bad"}]},
            {"highlights": [{"id": "highlight-01", "start_ms": 4_000, "end_ms": 5_000, "title": "Hook", "reason": "Bad"}]},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    OpenAIResponsesHighlightSelector(RecordingResponsesClient(payload), model="gpt-test").select(
                        HighlightSelectionRequest(job_id=clip_job_id(), source=source, transcript_segments=(segment,))
                    )

    def test_highlight_context_gate_rejects_keep_true_without_audible_setup(self) -> None:
        source = media_source("file://unused", duration_ms=180_000)
        setup = TranscriptSegment(TranscriptSegmentId("seg-setup"), TimestampRange(10_000, 15_000), "The host asks what changed in the match.", 0.95)
        question = TranscriptSegment(TranscriptSegmentId("seg-question"), TimestampRange(15_500, 20_000), "Why did that move matter right then?", 0.95)
        hook = TranscriptSegment(TranscriptSegmentId("seg-hook"), TimestampRange(20_000, 32_000), "Because that is where the whole round flipped.", 0.95)
        client = RecordingResponsesClient(
            {"highlights": [{
                "id": "highlight-01", "start_ms": 22_000, "end_ms": 30_000,
                "title": "Why the move mattered", "reason": "The round changes here.",
            }]},
            {"reviews": {"candidate_1": {
                "keep": True, "self_contained": False, "complete_payoff": True,
                "clear_opening": True, "useful_or_engaging": True,
                "reason": "The answer omits the question and never identifies the move.",
                "main_point": "Why the move changed the round.",
                "payoff_cue_ids": [1], "support_cue_ids": [1],
            }}},
        )
        result = OpenAIResponsesHighlightSelector(client, "gpt-test").select(
            HighlightSelectionRequest(job_id=clip_job_id(), source=source, transcript_segments=(setup, question, hook))
        )
        self.assertEqual(result.highlights, ())
        audit = json.loads(client.requests[1]["input"])
        self.assertEqual([cue["text"] for cue in audit["candidates"]["candidate_1"]["audible_transcript"]], [hook.text])
        self.assertEqual([segment["text"] for segment in audit["full_source_context"]["segments"]], [setup.text, question.text, hook.text])

    def test_approved_fuller_cut_wins_overlap_after_sentence_alignment(self) -> None:
        segments = (
            TranscriptSegment(TranscriptSegmentId("question"), TimestampRange(0, 2_000), "How do you keep the roots alive?", 0.99),
            TranscriptSegment(TranscriptSegmentId("answer"), TimestampRange(2_000, 8_000), "Keep the roots alive by watering deeply once the soil dries.", 0.99),
            TranscriptSegment(TranscriptSegmentId("aside"), TimestampRange(8_000, 10_000), "Anyway, I had lunch early today.", 0.99),
        )
        client = RecordingResponsesClient(
            {"highlights": [
                {"id": "fragment", "start_ms": 3_000, "end_ms": 6_000, "title": "Water deeply", "reason": "A specific watering instruction."},
                {"id": "fuller", "start_ms": 0, "end_ms": 5_000, "title": "Keep roots alive", "reason": "The question explains the watering advice."},
                {"id": "padded", "start_ms": 0, "end_ms": 10_000, "title": "Watering and lunch", "reason": "The advice continues into a lunch aside."},
            ]},
            {"reviews": {
                "candidate_1": {
                    "keep": True, "self_contained": True, "complete_payoff": True,
                    "clear_opening": True, "useful_or_engaging": True, "reason": "A complete watering instruction.",
                    "main_point": "How to keep roots alive.",
                    "payoff_cue_ids": [1], "support_cue_ids": [1],
                },
                "candidate_2": {
                    "keep": True, "self_contained": True, "complete_payoff": True,
                    "clear_opening": True, "useful_or_engaging": True, "reason": "The question and actionable answer are audible.",
                    "main_point": "How to keep roots alive.",
                    "payoff_cue_ids": [2], "support_cue_ids": [2],
                },
                "candidate_3": {
                    "keep": False, "self_contained": True, "complete_payoff": True,
                    "clear_opening": True, "useful_or_engaging": False, "reason": "The unrelated lunch aside dilutes the complete watering advice.",
                    "main_point": "How to keep roots alive.",
                    "payoff_cue_ids": [2], "support_cue_ids": [2],
                },
            }},
        )
        request = HighlightSelectionRequest(
            job_id=clip_job_id(), source=media_source("file://unused", duration_ms=12_000), transcript_segments=segments,
        )
        result = OpenAIResponsesHighlightSelector(client, "gpt-test").select(request)
        self.assertEqual([highlight.highlight_id.value for highlight in result.highlights], ["fuller"])
        self.assertEqual(result.highlights[0].source_range, TimestampRange(0, 8_000))
        self.assertEqual(result.highlights[0].source_segment_ids, (segments[0].segment_id, segments[1].segment_id))

    def test_empty_selection_and_empty_transcript_yield_no_clips(self) -> None:
        client = RecordingResponsesClient({"highlights": []})
        selector = OpenAIResponsesHighlightSelector(client, "gpt-test")
        request = HighlightSelectionRequest(
            job_id=clip_job_id(), source=media_source("file://unused"),
            transcript_segments=(transcript_segment("no-payoff", 0, 2_000),),
        )
        self.assertEqual(selector.select(request).highlights, ())
        self.assertEqual(selector.select(replace(request, transcript_segments=())).highlights, ())
        self.assertEqual(len(client.requests), 1)

    def test_review_cannot_change_candidate_identity_timing_or_gate_types(self) -> None:
        request = HighlightSelectionRequest(
            job_id=clip_job_id(), source=media_source("file://unused"),
            transcript_segments=(transcript_segment("seg-92-01", 1_000, 4_000),),
        )
        selection = {"highlights": [{
            "id": "model-chosen-id", "start_ms": 1_500, "end_ms": 3_000,
            "title": "A complete thought", "reason": "An understandable point.",
        }]}
        assessment = {
            "keep": True, "self_contained": True, "complete_payoff": True,
            "clear_opening": True, "useful_or_engaging": True,
            "reason": "The audible point is complete.",
            "main_point": "The hook is delivered clearly.",
            "payoff_cue_ids": [1], "support_cue_ids": [1],
        }
        invalid_reviews = (
            {"reviews": {"model-chosen-id": assessment}},
            {"reviews": {}},
            {"reviews": {"candidate_1": dict(assessment, end_ms=8_000)}},
            {"reviews": {"candidate_1": dict(assessment, self_contained="false")}},
            {"reviews": {"candidate_1": dict(assessment, payoff_cue_ids=[True])}},
        )
        for review in invalid_reviews:
            with self.subTest(review=review), self.assertRaises(ValueError):
                OpenAIResponsesHighlightSelector(RecordingResponsesClient(selection, review), "gpt-test").select(request)

    def test_text_generator_validates_platform_copy_before_storing_artifact(self) -> None:
        source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4")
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
        self.assertEqual(result.full_text_output.download_url, result.full_text_output.uri)
        artifact_payload = json.loads(asset_store.get_bytes(result.full_text_output.asset_id))
        self.assertEqual(artifact_payload["summary"], "A concise summary.")
        self.assertEqual(artifact_payload["transcript_text"], "The hook lands clearly.")
        self.assertEqual(artifact_payload["segments"][0]["start_ms"], 1_000)
        self.assertEqual(artifact_payload["highlights"][0]["id"], "highlight-01")
        self.assertEqual(artifact_payload["platform_copy"]["highlight-01"]["tiktok"]["caption"], "Short caption")


    def test_text_generator_prompts_only_selected_highlight_segments(self) -> None:
        source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/long.mp4", duration_ms=600_000)
        filler = TranscriptSegment(TranscriptSegmentId("seg-filler"), TimestampRange(0, 300_000), "Long unrelated setup.", 0.9)
        selected = TranscriptSegment(TranscriptSegmentId("seg-hook"), TimestampRange(300_000, 305_000), "Clip this exact hook.", 0.9)
        highlight = HighlightRange(
            highlight_id=HighlightId("highlight-01"),
            source_range=TimestampRange(300_000, 305_000),
            title="Hook",
            reason="Selected by highlight step",
            source_segment_ids=(TranscriptSegmentId("seg-hook"),),
        )
        config = PlatformTextConfig(
            platform_id=PlatformId("tiktok"),
            display_name="TikTok",
            prompt_description="Short hook",
            max_caption_chars=80,
            headline_required=False,
            hashtag_style="2 tags",
        )
        client = RecordingResponsesClient(
            {
                "full_transcript_summary": "A concise summary.",
                "highlights": [
                    {
                        "id": "highlight-01",
                        "platforms": {"tiktok": {"headline": "", "caption": "Clip this exact hook.", "tags": ["#gw"]}},
                    }
                ],
            }
        )
        generator = OpenAIResponsesTextGenerationService(client, LocalAssetStore(), model="gpt-test")

        result = generator.generate(
            TextGenerationRequest(
                job_id=clip_job_id(),
                source=source,
                transcript_segments=(filler, selected),
                highlights=(highlight,),
                platform_configs=(config,),
            )
        )

        prompt_payload = json.loads(client.requests[0]["input"])
        self.assertEqual([segment["id"] for segment in prompt_payload["segments"]], ["seg-hook"])
        self.assertNotIn("Long unrelated setup.", client.requests[0]["input"])
        self.assertEqual(result.full_text_output.segment_count, 2)
        invalid_payloads = (
            {"full_transcript_summary": "Bad", "highlights": [{"id": "highlight-01", "platforms": {"instagram": {"headline": "x", "caption": "x", "tags": []}}}]},
            {"full_transcript_summary": "Bad", "highlights": [{"id": "highlight-01", "platforms": {"tiktok": {"headline": "Hook", "caption": "this caption is far too long for the configured short platform limit and must be rejected", "tags": []}}}]},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    OpenAIResponsesTextGenerationService(RecordingResponsesClient(payload), LocalAssetStore(), model="gpt-test").generate(
                        TextGenerationRequest(
                            job_id=clip_job_id(),
                            source=source,
                            transcript_segments=(selected,),
                            highlights=(highlight,),
                            platform_configs=(config,),
                        )
                    )


    def test_text_generator_derives_browser_download_url_for_firebase_sidecar_and_tolerates_unavailable_urls(self) -> None:
        source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4")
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
        response_payload = {
            "full_transcript_summary": "A concise summary.",
            "highlights": [
                {
                    "id": "highlight-01",
                    "platforms": {"tiktok": {"headline": "Hook", "caption": "Short caption", "tags": ["#gw"]}},
                }
            ],
        }
        request = TextGenerationRequest(
            job_id=clip_job_id(),
            source=source,
            transcript_segments=(segment,),
            highlights=(highlight,),
            platform_configs=(config,),
        )
        firebase_store = FirebaseAssetStore(RecordingBucket("grand-wizard-test.appspot.com"))
        firebase_result = OpenAIResponsesTextGenerationService(
            RecordingResponsesClient(response_payload),
            firebase_store,
            model="gpt-test",
        ).generate(request)

        self.assertTrue(firebase_result.full_text_output.download_url.startswith("https://firebasestorage.googleapis.com/"))
        self.assertIn("grand-wizard%2Fjob-raw-gameplay-full-text", firebase_result.full_text_output.download_url)
        firebase_payload = json.loads(firebase_store.get_bytes(firebase_result.full_text_output.asset_id))
        self.assertEqual(firebase_payload["platform_copy"]["highlight-01"]["tiktok"]["caption"], "Short caption")

        for store in (NonBrowserDownloadAssetStore(), FailingDownloadUrlAssetStore()):
            with self.subTest(store=store.__class__.__name__):
                result = OpenAIResponsesTextGenerationService(
                    RecordingResponsesClient(response_payload),
                    store,
                    model="gpt-test",
                ).generate(request)

                self.assertIsNone(result.full_text_output.download_url)
                self.assertTrue(result.full_text_output.uri.startswith("local://assets/"))
                self.assertIn(b"Short caption", store.get_bytes(result.full_text_output.asset_id))

class ProductionConfigurationFailureTests(unittest.TestCase):
    def test_missing_openai_key_fails_closed_without_token_leakage(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "GRAND_WIZARD_ADMIN_EMAIL": "admin@example.com",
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
            body=json.dumps({"owner_id": "owner-browser", "account_id": "default", "source_uri": "gs://grand-wizard-test.appspot.com/uploads/owner-browser/default/session/raw.mp4", "filename": "raw.mp4", "duration_ms": 1_000, "content_type": "video/mp4"}),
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
    def __init__(self, data: bytes = b"", *, generation: str | None = "1") -> None:
        self.data = data
        self.downloads = 0
        self.name = ""
        self.metadata = {}
        self.content_type = ""
        self.generation = generation
        self.crc32c = "recording-crc32c"

    @property
    def size(self) -> int:
        return len(self.data)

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


class FirebaseAssetStoreTests(unittest.TestCase):
    def test_attachment_filename_cannot_inject_headers_or_paths(self) -> None:
        value = _attachment_content_disposition("../café\r\nX-Injected: yes.mp4")
        self.assertTrue(value.isascii())
        self.assertNotIn("\r", value)
        self.assertNotIn("\n", value)
        headers = Message()
        headers["Content-Disposition"] = value
        self.assertEqual(headers.get_content_disposition(), "attachment")
        filenames = [
            collapse_rfc2231_value(filename)
            for key, filename in headers.get_params(header="Content-Disposition")
            if key == "filename"
        ]
        self.assertEqual(filenames, ["caf_-X-Injected-yes.mp4", "café-X-Injected-yes.mp4"])

    def test_get_bytes_reuses_local_file_written_by_put_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            asset_store = FirebaseAssetStore(bucket)
            source_path = Path(temp_dir) / "batch.wav"
            source_path.write_bytes(b"local-audio-batch")
            asset_id = MediaAssetId("job-raw-gameplay-audio-00")

            asset_store.put_file(asset_id, "audio/wav", str(source_path))
            uploaded_blob = bucket.blobs["grand-wizard/job-raw-gameplay-audio-00"]
            uploaded_blob.data = b"stale-remote-copy"

            self.assertEqual(asset_store.get_bytes(asset_id), b"local-audio-batch")
            self.assertEqual(uploaded_blob.downloads, 0)


class NonBrowserDownloadAssetStore(LocalAssetStore):
    def download_url(self, uri: str) -> str:
        return "gs://private-bucket/grand-wizard/job-raw-gameplay-full-text"


class FailingDownloadUrlAssetStore(LocalAssetStore):
    def download_url(self, uri: str) -> str:
        raise RuntimeError("token service unavailable")

class StaticMediaSourceLoader:
    def __init__(self, local_path: str) -> None:
        self.local_path = local_path
        self.calls = 0

    def load_source(self, request: MediaSourceLoadRequest):
        from grand_wizard_backend.ports import LoadedMediaSource

        self.calls += 1
        return LoadedMediaSource(source=request.source, local_path=self.local_path)


class RecordingFfmpegRunner:
    def __init__(self) -> None:
        self.commands: list[tuple[str, ...]] = []

    def __call__(self, args: tuple[str, ...]) -> None:
        self.commands.append(args)
        Path(args[-1]).write_bytes(f"ffmpeg:{' '.join(args)}".encode())



class KeyframeSnappingFfmpegRunner:
    def __init__(self, ffmpeg_executable: str, *, snapped_start_ms: int) -> None:
        self.ffmpeg_executable = ffmpeg_executable
        self.snapped_start_ms = snapped_start_ms
        self.commands: list[tuple[str, ...]] = []

    def __call__(self, args: tuple[str, ...]) -> None:
        self.commands.append(args)
        source_path = args[args.index("-i") + 1]
        duration = args[args.index("-t") + 1]
        output_path = args[-1]
        subprocess.run(
            (
                self.ffmpeg_executable,
                "-y",
                "-v",
                "error",
                "-ss",
                f"{self.snapped_start_ms / 1000:.3f}",
                "-i",
                source_path,
                "-t",
                duration,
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
                output_path,
            ),
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )


class DroppingAudioFfmpegRunner:
    def __init__(self, ffmpeg_executable: str) -> None:
        self.ffmpeg_executable = ffmpeg_executable
        self.commands: list[tuple[str, ...]] = []

    def __call__(self, args: tuple[str, ...]) -> None:
        self.commands.append(args)
        source_path = args[args.index("-i") + 1]
        start = args[args.index("-ss") + 1]
        duration = args[args.index("-t") + 1]
        output_path = args[-1]
        subprocess.run(
            (
                self.ffmpeg_executable,
                "-y",
                "-v",
                "error",
                "-i",
                source_path,
                "-ss",
                start,
                "-t",
                duration,
                "-map",
                "0:v:0",
                "-an",
                "-vf",
                "setpts=PTS-STARTPTS",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "veryfast",
                "-crf",
                "18",
                "-movflags",
                "+faststart",
                output_path,
            ),
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

class RecordingClipProbe:
    def __init__(
        self,
        *,
        duration_ms: int,
        video_start_ms: float = 0.0,
        video_end_ms: float | None = None,
        audio_start_ms: float = 0.0,
        audio_end_ms: float | None = None,
    ) -> None:
        self.commands: list[tuple[str, ...]] = []
        self.duration_ms = duration_ms
        self.video_start_ms = video_start_ms
        self.video_end_ms = video_end_ms if video_end_ms is not None else duration_ms
        self.audio_start_ms = audio_start_ms
        self.audio_end_ms = audio_end_ms if audio_end_ms is not None else duration_ms

    def __call__(self, args: tuple[str, ...]) -> str:
        self.commands.append(args)
        stream_specifier = args[args.index("-map") + 1]
        if stream_specifier == "0:v:0":
            return _framehash_text(self.video_start_ms, self.video_end_ms)
        if stream_specifier == "0:a:0":
            return _framehash_text(self.audio_start_ms, self.audio_end_ms)
        raise AssertionError(f"unexpected stream probe {stream_specifier}")


def _framehash_text(start_ms: float, end_ms: float) -> str:
    start_pts = round(start_ms)
    duration = round(end_ms - start_ms)
    return (
        "#format: frame checksums\n"
        "#version: 2\n"
        "#hash: SHA256\n"
        "#tb 0: 1/1000\n"
        "#stream#, dts,        pts, duration,     size, hash\n"
        f"0,          {start_pts},          {start_pts},     {duration},     1, abc\n"
    )


def _ffmpeg_executable() -> str:
    import imageio_ffmpeg

    return str(imageio_ffmpeg.get_ffmpeg_exe())


def _write_sparse_gop_fixture(ffmpeg_executable: str, output_path: Path) -> None:
    video_filter = "nullsrc=size=64x64:rate=30:duration=8,geq=lum='mod(N*3,256)':cb='128':cr='128',format=yuv420p"
    audio_filter = "anoisesrc=d=8:sample_rate=48000:amplitude=0.4:color=white:seed=12345"
    subprocess.run(
        (
            ffmpeg_executable,
            "-y",
            "-f",
            "lavfi",
            "-i",
            video_filter,
            "-f",
            "lavfi",
            "-i",
            audio_filter,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-g",
            "60",
            "-keyint_min",
            "60",
            "-sc_threshold",
            "0",
            "-bf",
            "0",
            "-preset",
            "veryfast",
            "-crf",
            "12",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "1",
            "-movflags",
            "+faststart",
            str(output_path),
        ),
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _first_decoded_luma(
    ffmpeg_executable: str,
    media_path: Path,
    *,
    start_ms: int | None = None,
    ignore_editlist: bool = False,
) -> float:
    args = [ffmpeg_executable, "-v", "error"]
    if ignore_editlist:
        args.extend(("-ignore_editlist", "1"))
    if start_ms is not None:
        args.extend(("-ss", f"{start_ms / 1000:.3f}"))
    args.extend(("-i", str(media_path), "-map", "0:v:0", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"))
    result = subprocess.run(tuple(args), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if not result.stdout:
        raise AssertionError("decoded frame was empty")
    return sum(result.stdout) / len(result.stdout)


def _decode_audio_samples(
    ffmpeg_executable: str,
    media_path: Path,
    *,
    start_ms: int,
    duration_ms: int,
    ignore_editlist: bool = False,
    sample_rate_hz: int = 8_000,
) -> list[int]:
    args = [ffmpeg_executable, "-v", "error"]
    if ignore_editlist:
        args.extend(("-ignore_editlist", "1"))
    args.extend(
        (
            "-ss",
            f"{start_ms / 1000:.3f}",
            "-t",
            f"{duration_ms / 1000:.3f}",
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
            str(sample_rate_hz),
            "-",
        )
    )
    result = subprocess.run(tuple(args), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    samples = array("h")
    samples.frombytes(result.stdout)
    if os.sys.byteorder != "little":
        samples.byteswap()
    return list(samples)


def _best_audio_source_offset_ms(
    source_samples: list[int],
    clip_samples: list[int],
    *,
    base_source_ms: int,
    sample_rate_hz: int = 8_000,
) -> float:
    window_size = min(2_400, len(source_samples), len(clip_samples))
    if window_size <= 0:
        raise AssertionError("audio marker samples were empty")
    stride = 4
    downsample = 2
    clip_window = clip_samples[:window_size:downsample]
    clip_mean = sum(clip_window) / len(clip_window)
    centered_clip = [sample - clip_mean for sample in clip_window]
    best_score: float | None = None
    best_offset = 0
    for offset in range(0, len(source_samples) - window_size, stride):
        source_window = source_samples[offset : offset + window_size : downsample]
        source_mean = sum(source_window) / len(source_window)
        score = sum((source_window[index] - source_mean) * centered_clip[index] for index in range(len(centered_clip)))
        if best_score is None or score > best_score:
            best_score = score
            best_offset = offset
    return base_source_ms + best_offset * 1000 / sample_rate_hz


class RecordingTranscriptionOpenAIClient:
    def __init__(self, segments: list[dict] | None = None, *, words: list[dict] | None = None) -> None:
        self.requests: list[dict] = []
        self.segments = segments if segments is not None else [{"start": 1.0, "end": 2.5, "text": " Segment ", "avg_logprob": -0.05}]
        self.words = words or []
        self.audio = RecordingAudio(self)


class RecordingAudio:
    def __init__(self, client: RecordingTranscriptionOpenAIClient) -> None:
        self.transcriptions = RecordingTranscriptions(client)


class RecordingTranscriptions:
    def __init__(self, client: RecordingTranscriptionOpenAIClient) -> None:
        self.client = client

    def create(self, **kwargs):
        self.client.requests.append(kwargs)
        return {"segments": self.client.segments, "words": self.client.words}


class RecordingResponsesClient:
    def __init__(self, payload: dict, *following_payloads: dict) -> None:
        self.payload = payload
        self.payloads = iter((payload, *following_payloads)) if following_payloads else None
        self.requests: list[dict] = []
        self.responses = self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return {"output_text": json.dumps(next(self.payloads) if self.payloads is not None else self.payload)}


if __name__ == "__main__":
    unittest.main()
