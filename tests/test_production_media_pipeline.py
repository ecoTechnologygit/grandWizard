from __future__ import annotations

import os
import json
import subprocess
from array import array
import tempfile
import unittest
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
    TimestampRange,
    TranscriptSegment,
    TranscriptSegmentId,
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
            metadata = json.loads(Path(f"{loaded.local_path}.source.json").read_text())
            self.assertEqual(metadata["identity"]["job_id"], clip_job_id().value)
            self.assertEqual(metadata["identity"]["owner_id"], "owner-browser")
            self.assertEqual(metadata["identity"]["bucket_name"], "grand-wizard-test.appspot.com")
            self.assertEqual(metadata["identity"]["blob_name"], "uploads/owner-browser/session/raw-gameplay.mp4")
            self.assertEqual(metadata["identity"]["generation"], "1")
            self.assertEqual(bucket.blobs["uploads/owner-browser/session/raw-gameplay.mp4"].downloads, 1)

    def test_generation_identity_ignores_metadata_only_freshness_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            source_blob = RecordingBlob(data=b"video-source", generation="source-generation-01")
            bucket.blobs["uploads/owner-browser/session/raw-gameplay.mp4"] = source_blob
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            request = MediaSourceLoadRequest(
                job_id=clip_job_id(),
                owner_id="owner-browser",
                source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw-gameplay.mp4"),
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

    def test_ffmpeg_extraction_and_render_reuse_one_verified_firebase_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            source_blob = RecordingBlob(data=b"video-source", generation="source-generation-01")
            bucket.blobs["uploads/owner-browser/session/raw-gameplay.mp4"] = source_blob
            runner = RecordingFfmpegRunner()
            processor = FfmpegMediaProcessor(
                LocalAssetStore(),
                FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir),
                temp_dir=temp_dir,
                ffmpeg_executable="ffmpeg-test",
                runner=runner,
                probe_runner=RecordingClipProbe(duration_ms=4_000),
            )
            source = media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw-gameplay.mp4")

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
            audio_source_path = runner.commands[0][runner.commands[0].index("-i") + 1]
            clip_source_path = runner.commands[1][runner.commands[1].index("-i") + 1]
            self.assertEqual(audio_source_path, clip_source_path)
            self.assertEqual(Path(audio_source_path).read_bytes(), b"video-source")

    def test_loader_refreshes_same_size_stale_source_with_restored_mtime(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bucket = RecordingBucket("grand-wizard-test.appspot.com")
            source_blob = RecordingBlob(data=b"source", generation="source-generation-01")
            bucket.blobs["uploads/owner-browser/session/raw-gameplay.mp4"] = source_blob
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            request = MediaSourceLoadRequest(
                job_id=clip_job_id(),
                owner_id="owner-browser",
                source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw-gameplay.mp4"),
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
            bucket.blobs["uploads/owner-browser/session/raw-gameplay.mp4"] = source_blob
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            request = MediaSourceLoadRequest(
                job_id=clip_job_id(),
                owner_id="owner-browser",
                source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw-gameplay.mp4"),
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
            bucket.blobs["uploads/owner-browser/session/raw-gameplay.mp4"] = source_blob
            loader = FirebaseStorageMediaSourceLoader(bucket, "grand-wizard-test.appspot.com", temp_dir)
            request = MediaSourceLoadRequest(
                job_id=clip_job_id(),
                owner_id="owner-browser",
                source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw-gameplay.mp4"),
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
                probe_runner=RecordingClipProbe(duration_ms=5_000),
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
            self.assertIsNotNone(clip.timing_verification)
            self.assertTrue(clip.timing_verification.verified)
            self.assertEqual(clip.timing_verification.tolerance_ms, CLIP_TIMING_TOLERANCE_MS)
            self.assertEqual(narrated.source_range, highlight.source_range)
            self.assertEqual(narrated.narration_asset_id, MediaAssetId("narration-01"))
            self.assertIn("-ss", runner.commands[0])
            render_args = runner.commands[3]
            self.assertLess(render_args.index("-i"), render_args.index("-ss"))
            self.assertIn("libx264", render_args)
            self.assertIn("aac", render_args)
            self.assertNotIn("copy", render_args)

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
                        source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw.mp4", duration_ms=8_000),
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
                    source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw.mp4", duration_ms=65_000),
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
                        source=media_source("gs://grand-wizard-test.appspot.com/uploads/owner-browser/session/raw.mp4", duration_ms=8_000),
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
        self.assertEqual(result.full_text_output.download_url, result.full_text_output.uri)
        artifact_payload = json.loads(asset_store.get_bytes(result.full_text_output.asset_id))
        self.assertEqual(artifact_payload["summary"], "A concise summary.")
        self.assertEqual(artifact_payload["transcript_text"], "The hook lands clearly.")
        self.assertEqual(artifact_payload["segments"][0]["start_ms"], 1_000)
        self.assertEqual(artifact_payload["highlights"][0]["id"], "highlight-01")
        self.assertEqual(artifact_payload["platform_copy"]["highlight-01"]["tiktok"]["caption"], "Short caption")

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


    def test_text_generator_derives_browser_download_url_for_firebase_sidecar_and_tolerates_unavailable_urls(self) -> None:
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


class NonBrowserDownloadAssetStore(LocalAssetStore):
    def download_url(self, uri: str) -> str:
        return "gs://private-bucket/grand-wizard/job-raw-gameplay-full-text"


class FailingDownloadUrlAssetStore(LocalAssetStore):
    def download_url(self, uri: str) -> str:
        raise RuntimeError("token service unavailable")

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
