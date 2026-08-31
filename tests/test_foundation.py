from __future__ import annotations

import json
import importlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Lock, Thread
import sys
import unittest
from unittest.mock import patch
import types

from grand_wizard_backend.adapters import (
    FirebaseAssetStore,
    FirebaseJobStateStore,
    LocalAssetStore,
    LocalCaptionTemplateStore,
    OpenAITtsNarrationService,
    OpenAIWhisperTranscriptionService,
)
from grand_wizard_backend.domain import (
    AudioBatch,
    ClipJob,
    ClipJobId,
    ClipJobState,
    DeliveryManifest,
    FullTextOutputArtifact,
    HighlightTextOutputArtifact,
    HighlightId,
    HighlightRange,
    MediaSource,
    MediaSourceId,
    MediaAssetId,
    PlatformId,
    PlatformTextConfig,
    PlatformHighlightText,
    RenderedClipAsset,
    TimestampRange,
    TranscriptSegment,
    TranscriptSegmentId,
    WORKFLOW_STATES,
)
from grand_wizard_backend.pipeline import ClipPipeline, PipelineComponents, build_local_pipeline, sample_video_request
from grand_wizard_backend.platforms import PlatformRegistry
from grand_wizard_backend.ports import (
    AudioExtractionRequest,
    AudioExtractionResult,
    ClipRenderRequest,
    HighlightSelectionRequest,
    HighlightSelectionResult,
    NarrationRequest,
    TextGenerationRequest,
    TextGenerationResult,
    TranscriptionRequest,
    TranscriptionResult,
)
from grand_wizard_backend.http_api import route
from grand_wizard_backend.server import make_handler
from grand_wizard_backend.serialization import decode_clip_job, to_primitive
from grand_wizard_backend.settings import RuntimeSettings


class RuntimeSettingsTests(unittest.TestCase):
    def test_defaults_with_no_env_keep_local_development_runnable(self) -> None:
        settings = RuntimeSettings.from_env({})

        self.assertEqual(settings.grand_wizard_env, "local")
        self.assertEqual(settings.host, "127.0.0.1")
        self.assertEqual(settings.port, 8080)
        self.assertEqual(settings.owner_id, "owner-browser")
        self.assertFalse(settings.owner_auth_configured)
        self.assertFalse(settings.firebase_configured)
        self.assertFalse(settings.openai_configured)
        self.assertEqual(settings.openai_transcription_model, "whisper-1")
        self.assertEqual(settings.openai_text_model, "gpt-4.1-mini")
        self.assertEqual(settings.openai_tts_model, "tts-1")
        self.assertEqual(settings.openai_tts_voice, "alloy")

    def test_cli_server_overrides_take_precedence_over_env_defaults(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_HOST": "env-host",
                "GRAND_WIZARD_PORT": "7000",
            }
        ).with_server_overrides(host="cli-host", port=7001)

        self.assertEqual(settings.host, "cli-host")
        self.assertEqual(settings.port, 7001)

    def test_explicit_env_parsing_supports_all_runtime_variables(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_HOST": "0.0.0.0",
                "GRAND_WIZARD_PORT": "9090",
                "GRAND_WIZARD_OWNER_TOKEN": "configured-test-token",
                "GRAND_WIZARD_OWNER_ID": "configured-owner",
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
                "FIREBASE_STORAGE_BUCKET": "grand-wizard-test.appspot.com",
                "OPENAI_API_KEY": "configured-openai-key",
                "OPENAI_TRANSCRIPTION_MODEL": "gpt-4o-mini-transcribe",
                "OPENAI_TEXT_MODEL": "gpt-4.1",
                "GRAND_WIZARD_TEMP_DIR": "/tmp/grand-wizard-tests",
                "OPENAI_TTS_MODEL": "gpt-4o-mini-tts",
                "OPENAI_TTS_VOICE": "ash",
            }
        )

        self.assertEqual(settings.grand_wizard_env, "production")
        self.assertEqual(settings.host, "0.0.0.0")
        self.assertEqual(settings.port, 9090)
        self.assertTrue(settings.owner_auth_configured)
        self.assertEqual(settings.owner_id, "configured-owner")
        self.assertTrue(settings.firebase_configured)
        self.assertTrue(settings.openai_configured)
        self.assertEqual(settings.firebase_project_id, "grand-wizard-test")
        self.assertEqual(settings.firebase_storage_bucket, "grand-wizard-test.appspot.com")
        self.assertEqual(settings.openai_transcription_model, "gpt-4o-mini-transcribe")
        self.assertEqual(settings.openai_text_model, "gpt-4.1")
        self.assertEqual(settings.openai_tts_model, "gpt-4o-mini-tts")
        self.assertEqual(settings.openai_tts_voice, "ash")
        self.assertEqual(settings.runtime_temp_dir, "/tmp/grand-wizard-tests")

    def test_grand_wizard_firebase_env_aliases_work_on_firebase_functions(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_FIREBASE_PROJECT_ID": "grand-wizard-ai-clipper",
                "GRAND_WIZARD_FIREBASE_STORAGE_BUCKET": "grand-wizard-ai-clipper.firebasestorage.app",
            }
        )

        self.assertTrue(settings.firebase_configured)
        self.assertEqual(settings.firebase_project_id, "grand-wizard-ai-clipper")
        self.assertEqual(settings.firebase_storage_bucket, "grand-wizard-ai-clipper.firebasestorage.app")

    def test_firebase_safe_aliases_take_precedence_over_reserved_names(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_FIREBASE_PROJECT_ID": "grand-wizard-alias",
                "GRAND_WIZARD_FIREBASE_STORAGE_BUCKET": "grand-wizard-alias.appspot.com",
                "FIREBASE_PROJECT_ID": "reserved-project",
                "FIREBASE_STORAGE_BUCKET": "reserved-bucket.appspot.com",
            }
        )

        self.assertEqual(settings.firebase_project_id, "grand-wizard-alias")
        self.assertEqual(settings.firebase_storage_bucket, "grand-wizard-alias.appspot.com")

    def test_health_and_safe_config_payloads_do_not_include_secrets(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_OWNER_TOKEN": "configured-test-token",
                "OPENAI_API_KEY": "configured-openai-key",
            }
        )

        payload_text = json.dumps(
            {
                "health": settings.health_payload(),
                "config": settings.safe_config_payload(),
                "serialized": to_primitive(settings),
                "repr": repr(settings),
            },
            sort_keys=True,
        )
        self.assertNotIn("configured-test-token", payload_text)
        self.assertNotIn("configured-openai-key", payload_text)
        self.assertIn('"owner_auth_configured": true', payload_text)
        self.assertIn('"api_key_configured": true', payload_text)


class FoundationSmokeTests(unittest.TestCase):
    def test_local_pipeline_runs_full_private_clipper_workflow(self) -> None:
        pipeline = build_local_pipeline()

        job = pipeline.run(sample_video_request())

        self.assertEqual(job.state, ClipJobState.DELIVERED)
        self.assertEqual([event.state for event in job.state_history], list(WORKFLOW_STATES))
        self.assertEqual(pipeline.job_store.get(job.job_id), job)
        self.assertEqual(job.source.filename, "sample-footage.mp4")

        self.assertGreaterEqual(len(job.audio_batches), 2)
        self.assertEqual(job.audio_batches[0].source_range.start_ms, 0)
        self.assertEqual(job.audio_batches[-1].source_range.end_ms, job.source.duration_ms)
        for earlier, later in zip(job.audio_batches, job.audio_batches[1:]):
            self.assertEqual(earlier.source_range.end_ms, later.source_range.start_ms)

        self.assertEqual(len(job.transcript_segments), len(job.audio_batches))
        for batch, segment in zip(job.audio_batches, job.transcript_segments):
            self.assertEqual(batch.source_range, segment.source_range)
            self.assertTrue(job.source.range.contains(segment.source_range))

        self.assertEqual(len(job.highlights), 1)
        highlight = job.highlights[0]
        self.assertTrue(job.source.range.contains(highlight.source_range))
        self.assertEqual(highlight.source_segment_ids, (job.transcript_segments[1].segment_id,))

        self.assertEqual(len(job.rendered_clips), 1)
        clip = job.rendered_clips[0]
        self.assertEqual(clip.highlight_id, highlight.highlight_id)
        self.assertEqual(clip.source_range, highlight.source_range)
        self.assertIsNone(clip.narration_asset_id)
        self.assertNotIn("-narrated", clip.filename)
        self.assertEqual(clip.audio_codec, "source")

        self.assertIsNotNone(job.full_text_output)
        self.assertIn("Milestone moment", job.full_text_output.transcript_text)
        self.assertEqual(job.full_text_output.segment_count, len(job.transcript_segments))
        self.assertEqual(len(job.highlight_text_outputs), 1)
        platform_text = job.highlight_text_outputs[0].by_platform
        self.assertEqual({platform.value for platform in platform_text}, {"tiktok", "instagram_reels", "youtube_shorts"})
        for platform_id, output in platform_text.items():
            self.assertEqual(output.platform_id, platform_id)
            self.assertTrue(output.caption)
            self.assertTrue(output.tags)

        self.assertIsNotNone(job.delivery)
        self.assertEqual(job.delivery.clip_assets, job.rendered_clips)
        self.assertEqual(job.delivery.full_text_output, job.full_text_output)
        self.assertEqual(job.delivery.highlight_text_outputs, job.highlight_text_outputs)

    def test_platforms_extend_by_config_without_pipeline_contract_changes(self) -> None:
        registry = PlatformRegistry.from_configs(
            (
                PlatformTextConfig(
                    platform_id=PlatformId("threads"),
                    display_name="Threads",
                    prompt_description="Write conversational text for a private owner reviewing a clip before posting.",
                    max_caption_chars=180,
                    headline_required=False,
                    hashtag_style="2 calm tags",
                ),
            )
        )
        job = build_local_pipeline(platform_registry=registry).run(sample_video_request())

        output = job.highlight_text_outputs[0].by_platform
        self.assertEqual(tuple(output.keys()), (PlatformId("threads"),))
        self.assertEqual(output[PlatformId("threads")].headline, "")
        self.assertLessEqual(len(output[PlatformId("threads")].caption), 180)

    def test_clip_asset_stage_renders_highlights_concurrently(self) -> None:
        from threading import Barrier
        from grand_wizard_backend.domain import (
            ClipJob,
            ClipJobId,
            MediaSource,
            MediaSourceId,
            RenderedClipAsset,
            TranscriptSegment,
        )
        from grand_wizard_backend.pipeline import ClipPipeline, PipelineComponents
        from grand_wizard_backend.ports import (
            ClipRenderRequest,
            DeliveryManifest,
            FullTextOutputArtifact,
            HighlightSelectionRequest,
            HighlightSelectionResult,
            TextGenerationRequest,
            TextGenerationResult,
            TranscriptionResult,
        )

        class BarrierMediaProcessor:
            def __init__(self) -> None:
                self.render_barrier = Barrier(3, timeout=1)
                self.attach_calls = 0
                self.render_calls = 0

            def extract_audio(self, request):
                raise AssertionError("extract_audio is not used by this test")

            def render_clip(self, request: ClipRenderRequest) -> RenderedClipAsset:
                self.render_calls += 1
                self.render_barrier.wait()
                return RenderedClipAsset(
                    asset_id=MediaAssetId(f"{request.highlight.highlight_id.value}-clip"),
                    highlight_id=request.highlight.highlight_id,
                    source_range=request.highlight.source_range,
                    uri="local://clip",
                    filename=f"{request.highlight.highlight_id.value}.mp4",
                    content_type="video/mp4",
                    byte_size=1,
                    video_codec="source",
                    audio_codec="source",
                )

            def attach_narration(self, request):
                self.attach_calls += 1
                raise AssertionError("narration mux is not part of default clip rendering")
        media_processor = BarrierMediaProcessor()
        pipeline = ClipPipeline(
            PipelineComponents(
                job_store=LocalAssetStore(),  # unused by the private method under test
                caption_template_store=LocalCaptionTemplateStore(),
                asset_store=LocalAssetStore(),
                media_processor=media_processor,
                transcriber=object(),
                highlight_selector=object(),
                text_generator=object(),
                delivery=object(),
                platform_registry=PlatformRegistry.from_configs((PlatformTextConfig(PlatformId("tiktok"), "TikTok", "Write short copy.", 120, True, "1 tag"),)),
            )
        )
        source = MediaSource(MediaSourceId("source"), "file://source.mp4", "source.mp4", 30_000, "video/mp4")
        highlights = tuple(
            HighlightRange(
                highlight_id=HighlightId(f"highlight-{index}"),
                source_range=TimestampRange(index * 1_000, index * 1_000 + 500),
                title=f"Highlight {index}",
                reason="Test parallel render",
                source_segment_ids=(TranscriptSegmentId("seg-01"),),
            )
            for index in range(3)
        )
        job = ClipJob(ClipJobId("job-parallel"), owner_id="owner", source=source).transition(ClipJobState.VIDEO_INGESTED)
        job = job.transition(
            ClipJobState.AUDIO_EXTRACTED,
            audio_batches=(AudioBatch(MediaAssetId("batch"), TimestampRange(0, 30_000), "local://audio", 16_000),),
        )
        job = job.transition(
            ClipJobState.TRANSCRIBED,
            transcript_segments=(TranscriptSegment(TranscriptSegmentId("seg-01"), TimestampRange(0, 30_000), "text", 1.0),),
        )
        job = job.transition(ClipJobState.HIGHLIGHTS_SELECTED, highlights=highlights)

        result = pipeline._render_original_clips(job)

        self.assertEqual(result.state, ClipJobState.CLIPS_RENDERED)
        self.assertEqual(len(result.rendered_clips), 3)
        self.assertEqual(
            tuple(clip.highlight_id.value for clip in result.rendered_clips),
            ("highlight-0", "highlight-1", "highlight-2"),
        )
        self.assertTrue(all(clip.narration_asset_id is None for clip in result.rendered_clips))
        self.assertTrue(all(clip.audio_codec == "source" for clip in result.rendered_clips))
        self.assertEqual(media_processor.attach_calls, 0)

        clips_rendered = result
        self.assertEqual(media_processor.render_calls, 3)

        class MemoryJobStore:
            def __init__(self, stored_job: ClipJob) -> None:
                self.job = stored_job

            def get(self, job_id: ClipJobId) -> ClipJob:
                if job_id != self.job.job_id:
                    raise AssertionError(f"unexpected job id {job_id}")
                return self.job

            def save(self, saved_job: ClipJob) -> None:
                self.job = saved_job

        job_store = MemoryJobStore(clips_rendered)
        pipeline_with_store = ClipPipeline(
            PipelineComponents(
                job_store=job_store,
                caption_template_store=LocalCaptionTemplateStore(),
                asset_store=LocalAssetStore(),
                media_processor=media_processor,
                transcriber=object(),
                highlight_selector=object(),
                text_generator=object(),
                delivery=object(),
                platform_registry=PlatformRegistry.from_configs((PlatformTextConfig(PlatformId("tiktok"), "TikTok", "Write short copy.", 120, True, "1 tag"),)),
            )
        )
        advanced = pipeline_with_store.advance(clips_rendered.job_id)
        self.assertEqual(advanced.state, ClipJobState.NARRATION_ATTACHED)
        self.assertEqual(advanced.rendered_clips, clips_rendered.rendered_clips)
        self.assertEqual(media_processor.render_calls, 3)
        self.assertEqual([event.state for event in advanced.state_history].count(ClipJobState.CLIPS_RENDERED), 1)

    def test_pipeline_saves_each_checkpoint_before_next_expensive_stage(self) -> None:
        recorder = CheckpointRecorder()
        asset_store = LocalAssetStore()
        store = RecordingCheckpointJobStore(recorder)
        services = RecordingCheckpointServices(asset_store, recorder, highlight_count=2)
        pipeline = checkpoint_pipeline(store, asset_store, services)

        job = pipeline.run(sample_video_request())

        self.assertEqual(job.state, ClipJobState.DELIVERED)
        self.assertEqual(store.saved_jobs[-1], job)
        events = recorder.events
        self.assertLess(events.index("save:audio_extracted"), events.index("call:transcribe"))
        self.assertLess(events.index("save:transcribed"), events.index("call:select_highlights"))
        self.assertLess(events.index("save:highlights_selected"), events.index("call:render_clip:highlight-01"))
        self.assertLess(events.index("save:highlights_selected"), events.index("call:render_clip:highlight-02"))
        self.assertLess(events.index("call:render_clip:highlight-01"), events.index("save:clips_rendered"))
        self.assertLess(events.index("call:render_clip:highlight-02"), events.index("save:clips_rendered"))
        self.assertLess(events.index("save:clips_rendered"), events.index("save:narration_attached"))
        self.assertLess(events.index("save:clips_rendered"), events.index("call:generate_text"))
        self.assertLess(events.index("save:text_outputs_generated"), events.index("call:deliver"))
        self.assertLess(events.index("call:deliver"), events.index("save:delivered"))

        saved = store.last_saved_by_state()
        audio_job = saved[ClipJobState.AUDIO_EXTRACTED]
        self.assertGreaterEqual(len(audio_job.audio_batches), 1)
        self.assertTrue(all(batch.uri.startswith("local://assets/") for batch in audio_job.audio_batches))
        for batch in audio_job.audio_batches:
            self.assertTrue(asset_store.get_bytes(batch.asset_id))
        self.assertEqual(saved[ClipJobState.TRANSCRIBED].transcript_segments, services.transcript_segments)
        self.assertEqual(saved[ClipJobState.HIGHLIGHTS_SELECTED].highlights, services.highlights)
        self.assertEqual(
            tuple(clip.highlight_id for clip in saved[ClipJobState.CLIPS_RENDERED].rendered_clips),
            tuple(highlight.highlight_id for highlight in services.highlights),
        )
        self.assertEqual(len(saved[ClipJobState.CLIPS_RENDERED].rendered_clips), 2)
        text_job = saved[ClipJobState.TEXT_OUTPUTS_GENERATED]
        self.assertIsNotNone(text_job.full_text_output)
        self.assertEqual(text_job.highlight_text_outputs, services.highlight_text_outputs)
        delivered_job = saved[ClipJobState.DELIVERED]
        self.assertIsNotNone(delivered_job.delivery)
        self.assertEqual(delivered_job.delivery, services.delivery_manifest)

    def test_retry_from_saved_checkpoints_skips_completed_processors(self) -> None:
        recorder = CheckpointRecorder()
        asset_store = LocalAssetStore()
        store = RecordingCheckpointJobStore(recorder)
        services = RecordingCheckpointServices(asset_store, recorder)
        pipeline = checkpoint_pipeline(store, asset_store, services)
        job = pipeline.create(sample_video_request())
        while job.state is not ClipJobState.CLIPS_RENDERED:
            job = pipeline.advance(job.job_id, platform_ids=(PlatformId("tiktok"),))
        persisted_clips = job.rendered_clips
        self.assertTrue(persisted_clips)
        self.assertEqual(services.call_counts["render_clip"], 1)

        retry_recorder = CheckpointRecorder()
        retry_services = RecordingCheckpointServices(asset_store, retry_recorder)
        retry_pipeline = checkpoint_pipeline(store, asset_store, retry_services)
        while job.state is not ClipJobState.DELIVERED:
            job = retry_pipeline.advance(job.job_id, platform_ids=(PlatformId("tiktok"),))

        self.assertEqual(job.rendered_clips, persisted_clips)
        self.assertEqual(job.delivery.clip_assets, persisted_clips)
        self.assertEqual(retry_services.call_counts["extract_audio"], 0)
        self.assertEqual(retry_services.call_counts["transcribe"], 0)
        self.assertEqual(retry_services.call_counts["select_highlights"], 0)
        self.assertEqual(retry_services.call_counts["render_clip"], 0)
        self.assertEqual(retry_services.call_counts["generate_text"], 1)
        self.assertEqual(retry_services.call_counts["deliver"], 1)

    def test_stage_failures_resume_from_last_successful_checkpoint(self) -> None:
        expectations = {
            "audio extraction": {"extract_audio": 2, "transcribe": 1, "select_highlights": 1, "render_clip": 1, "generate_text": 1, "deliver": 1},
            "transcription": {"extract_audio": 1, "transcribe": 2, "select_highlights": 1, "render_clip": 1, "generate_text": 1, "deliver": 1},
            "highlight selection": {"extract_audio": 1, "transcribe": 1, "select_highlights": 2, "render_clip": 1, "generate_text": 1, "deliver": 1},
            "clip rendering": {"extract_audio": 1, "transcribe": 1, "select_highlights": 1, "render_clip": 2, "generate_text": 1, "deliver": 1},
            "text generation": {"extract_audio": 1, "transcribe": 1, "select_highlights": 1, "render_clip": 1, "generate_text": 2, "deliver": 1},
            "delivery": {"extract_audio": 1, "transcribe": 1, "select_highlights": 1, "render_clip": 1, "generate_text": 1, "deliver": 2},
        }
        checkpoint_before_failure = {
            "audio extraction": ClipJobState.VIDEO_INGESTED,
            "transcription": ClipJobState.AUDIO_EXTRACTED,
            "highlight selection": ClipJobState.TRANSCRIBED,
            "clip rendering": ClipJobState.HIGHLIGHTS_SELECTED,
            "text generation": ClipJobState.NARRATION_ATTACHED,
            "delivery": ClipJobState.TEXT_OUTPUTS_GENERATED,
        }

        for failing_stage, expected_counts in expectations.items():
            with self.subTest(stage=failing_stage):
                recorder = CheckpointRecorder()
                asset_store = LocalAssetStore()
                store = RecordingCheckpointJobStore(recorder)
                services = RecordingCheckpointServices(asset_store, recorder, fail_once_at=failing_stage)
                pipeline = checkpoint_pipeline(store, asset_store, services)
                job = pipeline.create(sample_video_request())

                with self.assertRaisesRegex(RuntimeError, f"{failing_stage} failed once"):
                    while job.state is not ClipJobState.DELIVERED:
                        job = pipeline.advance(job.job_id, platform_ids=(PlatformId("tiktok"),))

                failed_job = store.get(job.job_id)
                self.assertEqual(failed_job.state, ClipJobState.FAILED)
                self.assertEqual(failed_job.failure_reason, f"{failing_stage} failed once")
                self.assertEqual(
                    next(event.state for event in reversed(failed_job.state_history[:-1]) if event.state in WORKFLOW_STATES),
                    checkpoint_before_failure[failing_stage],
                )

                retry_pipeline = checkpoint_pipeline(store, asset_store, services)
                job = retry_pipeline.advance(job.job_id, platform_ids=(PlatformId("tiktok"),))
                while job.state is not ClipJobState.DELIVERED:
                    job = retry_pipeline.advance(job.job_id, platform_ids=(PlatformId("tiktok"),))

                self.assertEqual(job.state, ClipJobState.DELIVERED)
                self.assertEqual(job.failure_reason, f"{failing_stage} failed once")
                self.assertEqual(dict(services.call_counts), expected_counts)
                if failing_stage == "delivery":
                    self.assertEqual(services.call_counts["generate_text"], 1)

    def test_serialized_checkpoints_reload_with_durable_assets(self) -> None:
        recorder = CheckpointRecorder()
        asset_store = LocalAssetStore()
        client = RecordingFirestoreClient()
        store = FirebaseJobStateStore(client, decode_clip_job)
        services = RecordingCheckpointServices(asset_store, recorder)
        pipeline = checkpoint_pipeline(store, asset_store, services)
        job = pipeline.create(sample_video_request())
        while job.state is not ClipJobState.AUDIO_EXTRACTED:
            job = pipeline.advance(job.job_id, platform_ids=(PlatformId("tiktok"),))

        persisted_payload = client.documents[job.job_id.value]
        self.assertEqual(persisted_payload["state"], ClipJobState.AUDIO_EXTRACTED.value)
        self.assertTrue(persisted_payload["audio_batches"])
        self.assertTrue(all(item["uri"].startswith("local://assets/") for item in persisted_payload["audio_batches"]))
        reloaded = store.get(job.job_id)
        self.assertEqual(reloaded.audio_batches, job.audio_batches)
        for batch in reloaded.audio_batches:
            self.assertEqual(asset_store.get_bytes(batch.asset_id), f"audio:{batch.asset_id.value}".encode())

        fresh_recorder = CheckpointRecorder()
        fresh_services = RecordingCheckpointServices(asset_store, fresh_recorder)
        fresh_pipeline = checkpoint_pipeline(store, asset_store, fresh_services)
        while reloaded.state is not ClipJobState.DELIVERED:
            reloaded = fresh_pipeline.advance(reloaded.job_id, platform_ids=(PlatformId("tiktok"),))

        self.assertEqual(reloaded.state, ClipJobState.DELIVERED)
        self.assertEqual(reloaded.delivery.clip_assets, reloaded.rendered_clips)
        for clip in reloaded.rendered_clips:
            self.assertEqual(asset_store.get_bytes(clip.asset_id), f"clip:{clip.asset_id.value}".encode())
        legacy_payload = dict(client.documents[reloaded.job_id.value])
        legacy_payload.pop("failure_reason", None)
        decoded = decode_clip_job(legacy_payload)
        self.assertEqual(decoded.state, ClipJobState.DELIVERED)
        self.assertEqual(decoded.delivery.clip_assets, reloaded.delivery.clip_assets)


    def test_domain_rejects_invalid_timestamp_ranges_and_state_skips(self) -> None:
        with self.assertRaises(ValueError):
            TimestampRange(100, 100)

        pipeline = build_local_pipeline()
        job = pipeline._new_job(sample_video_request())
        with self.assertRaises(ValueError):
            job.transition(ClipJobState.TRANSCRIBED)


    def test_http_backend_serves_health_and_sample_job_without_credentials(self) -> None:
        settings = RuntimeSettings.from_env({})
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(settings=settings))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            connection.request("GET", "/health")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read()), settings.health_payload())

            connection.request("POST", "/jobs/sample")
            response = connection.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, 201)
            self.assertEqual(payload["state"], ClipJobState.DELIVERED.value)
            self.assertEqual(payload["state_history"][-1]["state"], ClipJobState.DELIVERED.value)
        finally:
            server.shutdown()
            server.server_close()

    def test_shared_http_router_supports_firebase_function_paths_and_cors(self) -> None:
        settings = RuntimeSettings.from_env({})
        health = route("GET", "/api/health", settings=settings)
        self.assertEqual(health.status.value, 200)
        self.assertEqual(json.loads(health.body), settings.health_payload())
        self.assertEqual(health.headers["Access-Control-Allow-Origin"], "*")

        preflight = route("OPTIONS", "/api/jobs/sample", settings=settings)
        self.assertEqual(preflight.status.value, 204)
        self.assertEqual(preflight.headers["Access-Control-Allow-Methods"], "DELETE,GET,POST,PUT,OPTIONS")

    def test_sample_job_requires_owner_auth_when_token_configured(self) -> None:
        settings = RuntimeSettings.from_env({"GRAND_WIZARD_OWNER_TOKEN": "configured-test-token"})

        response = route("POST", "/jobs/sample", settings=settings)

        self.assertEqual(response.status.value, 401)
        body = response.body.decode()
        self.assertIn("owner authentication required", body)
        self.assertNotIn("configured-test-token", body)

    def test_sample_job_accepts_bearer_and_owner_token_header(self) -> None:
        settings = RuntimeSettings.from_env({"GRAND_WIZARD_OWNER_TOKEN": "configured-test-token"})

        bearer = route(
            "POST",
            "/jobs/sample",
            headers={"Authorization": "Bearer configured-test-token"},
            settings=settings,
        )
        header = route(
            "POST",
            "/jobs/sample",
            headers={"X-Grand-Wizard-Owner-Token": "configured-test-token"},
            settings=settings,
        )

        self.assertEqual(bearer.status.value, 201)
        self.assertEqual(header.status.value, 201)
        self.assertEqual(json.loads(bearer.body)["state"], ClipJobState.DELIVERED.value)
        self.assertEqual(json.loads(header.body)["state"], ClipJobState.DELIVERED.value)

    def test_local_server_auth_behavior_matches_shared_router(self) -> None:
        settings = RuntimeSettings.from_env({"GRAND_WIZARD_OWNER_TOKEN": "configured-test-token"})
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(settings=settings))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            connection.request("POST", "/jobs/sample")
            server_response = connection.getresponse()
            server_payload = server_response.read()

            router_response = route("POST", "/jobs/sample", settings=settings)

            self.assertEqual(server_response.status, router_response.status.value)
            self.assertEqual(server_payload, router_response.body)
        finally:
            server.shutdown()
            server.server_close()


class FirebaseEntrypointTests(unittest.TestCase):
    def test_firebase_function_entrypoint_loads_and_uses_shared_router_auth(self) -> None:
        initialized = []
        function_options = {}

        class FakeResponse:
            def __init__(self, body: bytes, status: int, headers: dict[str, str]) -> None:
                self.body = body
                self.status = status
                self.headers = headers

        firebase_admin = types.ModuleType("firebase_admin")
        firebase_admin.initialize_app = lambda: initialized.append(True)
        firebase_admin.firestore = types.SimpleNamespace(client=lambda: object())
        firebase_admin.storage = types.SimpleNamespace(bucket=lambda bucket_name: object())

        firebase_functions = types.ModuleType("firebase_functions")
        firebase_functions.options = types.SimpleNamespace(
            MemoryOption=types.SimpleNamespace(MB_512="512MiB", GB_1="1GiB", GB_2="2GiB")
        )
        firebase_functions.https_fn = types.SimpleNamespace(
            Request=object,
            Response=FakeResponse,
            on_request=lambda **kwargs: function_options.update(kwargs) or (lambda handler: handler),
        )

        previous_main = sys.modules.pop("main", None)
        module_names = ("firebase_admin", "firebase_functions")
        previous_modules = {name: sys.modules.get(name) for name in module_names}
        try:
            sys.modules["firebase_admin"] = firebase_admin
            sys.modules["firebase_functions"] = firebase_functions
            with patch.dict("os.environ", {"GRAND_WIZARD_OWNER_TOKEN": "configured-test-token"}, clear=True):
                main_module = importlib.import_module("main")

                self.assertEqual(function_options["timeout_sec"], 1800)
                self.assertEqual(function_options["memory"], "2GiB")
                self.assertEqual(function_options["max_instances"], 1)
                self.assertEqual(function_options["concurrency"], 4)
                rejected = main_module.api(types.SimpleNamespace(method="POST", path="/jobs/sample", headers={}))
                accepted = main_module.api(
                    types.SimpleNamespace(
                        method="POST",
                        path="/jobs/sample",
                        headers={"Authorization": "Bearer configured-test-token"},
                    )
                )

            self.assertTrue(initialized)
            self.assertEqual(rejected.status, 401)
            self.assertEqual(accepted.status, 201)
            self.assertEqual(json.loads(accepted.body)["state"], ClipJobState.DELIVERED.value)
        finally:
            sys.modules.pop("main", None)
            if previous_main is not None:
                sys.modules["main"] = previous_main
            for name, module in previous_modules.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module

    def test_firebase_function_entrypoint_preserves_query_strings_for_owner_scoped_routes(self) -> None:
        initialized = []
        function_options = {}

        class FakeResponse:
            def __init__(self, body: bytes, status: int, headers: dict[str, str]) -> None:
                self.body = body
                self.status = status
                self.headers = headers

        class FakeRequest:
            def __init__(
                self,
                method: str,
                path: str,
                *,
                query_string: bytes = b"",
                headers: dict[str, str] | None = None,
                body: bytes = b"",
            ) -> None:
                self.method = method
                self.path = path
                self.query_string = query_string
                self.headers = headers or {}
                self.data = body

        firebase_admin = types.ModuleType("firebase_admin")
        firebase_admin.initialize_app = lambda: initialized.append(True)
        firebase_admin.firestore = types.SimpleNamespace(client=lambda: object())
        firebase_admin.storage = types.SimpleNamespace(bucket=lambda bucket_name: object())

        firebase_functions = types.ModuleType("firebase_functions")
        firebase_functions.options = types.SimpleNamespace(
            MemoryOption=types.SimpleNamespace(MB_512="512MiB", GB_1="1GiB", GB_2="2GiB")
        )
        firebase_functions.https_fn = types.SimpleNamespace(
            Request=object,
            Response=FakeResponse,
            on_request=lambda **kwargs: function_options.update(kwargs) or (lambda handler: handler),
        )

        previous_main = sys.modules.pop("main", None)
        module_names = ("firebase_admin", "firebase_functions")
        previous_modules = {name: sys.modules.get(name) for name in module_names}
        try:
            sys.modules["firebase_admin"] = firebase_admin
            sys.modules["firebase_functions"] = firebase_functions
            env = {"GRAND_WIZARD_OWNER_TOKEN": "configured-test-token", "GRAND_WIZARD_OWNER_ID": "owner-browser"}
            with patch.dict("os.environ", env, clear=True):
                main_module = importlib.import_module("main")
                pipeline = build_local_pipeline()
                main_module.runtime_pipeline_factory = lambda settings, **kwargs: lambda: pipeline
                auth_headers = {"Authorization": "Bearer configured-test-token"}
                create_body = json.dumps(
                    {
                        "owner_id": "owner-browser",
                        "source_uri": "local://uploads/owner-browser/cloud-query.mp4",
                        "filename": "cloud-query.mp4",
                        "duration_ms": 90_000,
                        "content_type": "video/mp4",
                    }
                ).encode("utf-8")

                created = main_module.api(FakeRequest("POST", "/jobs", headers=auth_headers, body=create_body))
                self.assertEqual(created.status, 201)
                job_id = json.loads(created.body)["job_id"]
                job = pipeline.job_store.get(ClipJobId(job_id))
                while job.state is not ClipJobState.DELIVERED:
                    job = pipeline.advance(ClipJobId(job_id), platform_ids=(PlatformId("tiktok"),))

                library = main_module.api(
                    FakeRequest("GET", "/jobs", query_string=b"owner_id=owner-browser", headers=auth_headers)
                )
                result = main_module.api(
                    FakeRequest(
                        "GET",
                        f"/jobs/{job_id}/result",
                        query_string=b"owner_id=owner-browser",
                        headers=auth_headers,
                    )
                )
                state_spoofed = main_module.api(
                    FakeRequest("GET", f"/jobs/{job_id}", query_string=b"owner_id=other-owner", headers=auth_headers)
                )
                delivery_spoofed = main_module.api(
                    FakeRequest(
                        "GET",
                        f"/jobs/{job_id}/delivery",
                        query_string=b"owner_id=other-owner",
                        headers=auth_headers,
                    )
                )
                advance_spoofed = main_module.api(
                    FakeRequest(
                        "POST",
                        f"/jobs/{job_id}/advance",
                        query_string=b"owner_id=other-owner",
                        headers=auth_headers,
                        body=json.dumps({"platform_ids": ["tiktok"], "platform_config_selection": "default"}).encode("utf-8"),
                    )
                )

            self.assertTrue(initialized)
            self.assertEqual(library.status, 200)
            library_payload = json.loads(library.body)
            self.assertEqual([item["job_id"] for item in library_payload["jobs"]], [job_id])
            self.assertEqual(library_payload["jobs"][0]["filename"], "cloud-query.mp4")
            self.assertEqual(result.status, 200)
            result_payload = json.loads(result.body)
            self.assertEqual(result_payload["job"]["job_id"], job_id)
            self.assertEqual(result_payload["delivery"], result_payload["job"]["delivery"])
            self.assertEqual(result_payload["source_video"]["download_url"], "local://uploads/owner-browser/cloud-query.mp4")
            for response in (state_spoofed, delivery_spoofed, advance_spoofed):
                self.assertEqual(response.status, 404)
                self.assertEqual(json.loads(response.body), {"error": "not found"})
                self.assertNotIn("cloud-query.mp4", response.body.decode())
        finally:
            sys.modules.pop("main", None)
            if previous_main is not None:
                sys.modules["main"] = previous_main
            for name, module in previous_modules.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module


class FirebaseBoundaryTests(unittest.TestCase):
    def test_firestore_boundary_saves_serialized_job_and_decodes_loaded_snapshot(self) -> None:
        client = RecordingFirestoreClient()
        pipeline = build_local_pipeline()
        job = pipeline._new_job(sample_video_request())
        store = FirebaseJobStateStore(client, decode_job=lambda data: data)  # type: ignore[arg-type,return-value]

        store.save(job)
        loaded = store.get(job.job_id)

        self.assertEqual(loaded["job_id"], job.job_id.value)
        self.assertEqual(loaded["state"], ClipJobState.CREATED.value)
        self.assertEqual(client.documents[job.job_id.value]["source"]["source_id"], job.source.source_id.value)

    def test_storage_boundary_uploads_bytes_and_returns_gs_uri(self) -> None:
        bucket = RecordingBucket("grand-wizard-test")
        store = FirebaseAssetStore(bucket, prefix="owner-assets")

        uri = store.put_bytes(asset_id=job_asset_id(), content_type="text/plain", data=b"metadata")

        self.assertEqual(uri, "gs://grand-wizard-test/owner-assets/test-asset")
        self.assertEqual(bucket.blobs["owner-assets/test-asset"].content_type, "text/plain")
        self.assertEqual(bucket.blobs["owner-assets/test-asset"].data, b"metadata")


class OpenAIBoundaryTests(unittest.TestCase):
    def test_whisper_boundary_maps_openai_segments_to_source_timestamps(self) -> None:
        batch = AudioBatch(
            asset_id=MediaAssetId("batch-01"),
            source_range=TimestampRange(30_000, 60_000),
            uri="gs://bucket/batch-01.wav",
            sample_rate_hz=48_000,
        )
        client = RecordingOpenAIClient()
        transcriber = OpenAIWhisperTranscriptionService(client, audio_loader=lambda _: b"wav")

        result = transcriber.transcribe(TranscriptionRequest(job_id=build_local_pipeline()._new_job(sample_video_request()).job_id, audio_batches=(batch,)))

        self.assertEqual(client.transcription_request["model"], "whisper-1")
        self.assertEqual(result.segments[0].text, "Hook lands")
        self.assertEqual(result.segments[0].source_range, TimestampRange(31_000, 32_500))

    def test_tts_boundary_stores_openai_speech_as_narration_asset(self) -> None:
        asset_store = LocalAssetStore()
        client = RecordingOpenAIClient()
        job = build_local_pipeline()._new_job(sample_video_request())
        highlight = HighlightRange(
            highlight_id=HighlightId("highlight-tts"),
            source_range=TimestampRange(1_000, 3_000),
            title="TTS moment",
            reason="Narration test",
            source_segment_ids=(TranscriptSegmentId("seg-tts"),),
        )
        narrator = OpenAITtsNarrationService(client, asset_store)

        result = narrator.synthesize(NarrationRequest(job_id=job.job_id, highlight=highlight, script="Read this"))

        self.assertEqual(client.speech_request["input"], "Read this")
        self.assertEqual(result.asset_id.value, f"{job.job_id.value}-highlight-tts-tts")
        self.assertEqual(asset_store.get_bytes(result.asset_id), b"speech")


def checkpoint_pipeline(job_store, asset_store: LocalAssetStore, services: "RecordingCheckpointServices") -> ClipPipeline:
    return ClipPipeline(
        PipelineComponents(
            job_store=job_store,
            caption_template_store=LocalCaptionTemplateStore(),
            asset_store=asset_store,
            media_processor=services,
            transcriber=services,
            highlight_selector=services,
            text_generator=services,
            delivery=services,
            platform_registry=PlatformRegistry.from_configs(
                (PlatformTextConfig(PlatformId("tiktok"), "TikTok", "Write short copy.", 120, True, "1 tag"),)
            ),
        )
    )


class CheckpointRecorder:
    def __init__(self) -> None:
        self.events: list[str] = []


class RecordingCheckpointJobStore:
    def __init__(self, recorder: CheckpointRecorder) -> None:
        self._recorder = recorder
        self._jobs: dict[ClipJobId, ClipJob] = {}
        self.saved_jobs: list[ClipJob] = []

    def save(self, job: ClipJob) -> None:
        self._recorder.events.append(f"save:{job.state.value}")
        self._jobs[job.job_id] = job
        self.saved_jobs.append(job)

    def get(self, job_id: ClipJobId) -> ClipJob:
        return self._jobs[job_id]

    def list_delivered(self, owner_id: str) -> tuple[ClipJob, ...]:
        return tuple(job for job in self._jobs.values() if job.owner_id == owner_id and job.state is ClipJobState.DELIVERED)

    def last_saved_by_state(self) -> dict[ClipJobState, ClipJob]:
        return {job.state: job for job in self.saved_jobs}


class RecordingCheckpointServices:
    def __init__(
        self,
        asset_store: LocalAssetStore,
        recorder: CheckpointRecorder,
        *,
        fail_once_at: str | None = None,
        highlight_count: int = 1,
    ) -> None:
        self._asset_store = asset_store
        self._recorder = recorder
        self._fail_once_at = fail_once_at
        self._failed = False
        self._highlight_count = highlight_count
        self._rendered_clips_lock = Lock()
        self.call_counts = {
            "extract_audio": 0,
            "transcribe": 0,
            "select_highlights": 0,
            "render_clip": 0,
            "generate_text": 0,
            "deliver": 0,
        }
        self.transcript_segments: tuple[TranscriptSegment, ...] = ()
        self.highlights: tuple[HighlightRange, ...] = ()
        self.rendered_clips: tuple[RenderedClipAsset, ...] = ()
        self.full_text_output: FullTextOutputArtifact | None = None
        self.highlight_text_outputs: tuple[HighlightTextOutputArtifact, ...] = ()
        self.delivery_manifest: DeliveryManifest | None = None

    def extract_audio(self, request: AudioExtractionRequest) -> AudioExtractionResult:
        self._record("extract_audio", "call:extract_audio")
        self._fail_once("audio extraction")
        asset_id = MediaAssetId(f"{request.job_id.value}-audio-00")
        uri = self._asset_store.put_bytes(asset_id, "audio/wav", f"audio:{asset_id.value}".encode())
        return AudioExtractionResult((AudioBatch(asset_id, request.source.range, uri, 16_000),))

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        self._record("transcribe", "call:transcribe")
        self._fail_once("transcription")
        self.transcript_segments = (
            TranscriptSegment(
                TranscriptSegmentId("seg-01"),
                request.audio_batches[0].source_range,
                "Milestone moment lands cleanly.",
                0.98,
            ),
        )
        return TranscriptionResult(self.transcript_segments)

    def select(self, request: HighlightSelectionRequest) -> HighlightSelectionResult:
        self._record("select_highlights", "call:select_highlights")
        self._fail_once("highlight selection")
        selected = request.transcript_segments[0]
        self.highlights = tuple(
            HighlightRange(
                HighlightId(f"highlight-{index:02d}"),
                selected.source_range,
                f"Highlight {index}",
                "Strong checkpoint test highlight.",
                (selected.segment_id,),
            )
            for index in range(1, self._highlight_count + 1)
        )
        return HighlightSelectionResult(self.highlights)

    def render_clip(self, request: ClipRenderRequest) -> RenderedClipAsset:
        self._record("render_clip", f"call:render_clip:{request.highlight.highlight_id.value}")
        asset_id = MediaAssetId(f"{request.job_id.value}-{request.highlight.highlight_id.value}-clip")
        uri = self._asset_store.put_bytes(asset_id, "video/mp4", f"clip:{asset_id.value}".encode())
        self._fail_once("clip rendering")
        clip = RenderedClipAsset(
            asset_id,
            request.highlight.highlight_id,
            request.highlight.source_range,
            uri,
            f"{request.highlight.highlight_id.value}.mp4",
            "video/mp4",
            1,
            "source",
            "source",
        )
        with self._rendered_clips_lock:
            self.rendered_clips = (*self.rendered_clips, clip)
        return clip

    def attach_narration(self, request) -> RenderedClipAsset:
        raise AssertionError("narration mux is outside the default checkpoint path")

    def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        self._record("generate_text", "call:generate_text")
        asset_id = MediaAssetId(f"{request.job_id.value}-full-text")
        uri = self._asset_store.put_bytes(asset_id, "application/json", b"full text")
        self._fail_once("text generation")
        self.full_text_output = FullTextOutputArtifact(
            asset_id,
            uri,
            " ".join(segment.text for segment in request.transcript_segments),
            "Checkpoint text summary.",
            len(request.transcript_segments),
        )
        self.highlight_text_outputs = tuple(
            HighlightTextOutputArtifact(
                highlight.highlight_id,
                {
                    config.platform_id: PlatformHighlightText(
                        config.platform_id,
                        highlight.title,
                        f"{highlight.title}: persisted caption",
                        ("#GrandWizard",),
                    )
                    for config in request.platform_configs
                },
            )
            for highlight in request.highlights
        )
        return TextGenerationResult(self.full_text_output, self.highlight_text_outputs)

    def deliver(self, job: ClipJob) -> DeliveryManifest:
        self._record("deliver", "call:deliver")
        self._fail_once("delivery")
        if job.full_text_output is None:
            raise ValueError("full text output is required before delivery")
        self.delivery_manifest = DeliveryManifest(job.rendered_clips, job.full_text_output, job.highlight_text_outputs)
        return self.delivery_manifest

    def _record(self, count_key: str, event: str) -> None:
        self.call_counts[count_key] += 1
        self._recorder.events.append(event)

    def _fail_once(self, stage: str) -> None:
        if self._fail_once_at == stage and not self._failed:
            self._failed = True
            raise RuntimeError(f"{stage} failed once")


def job_asset_id():
    from grand_wizard_backend.domain import MediaAssetId

    return MediaAssetId("test-asset")


class RecordingFirestoreClient:
    def __init__(self) -> None:
        self.documents: dict[str, dict] = {}

    def collection(self, name: str):
        self.collection_name = name
        return self

    def document(self, document_id: str):
        self.document_id = document_id
        return self

    def set(self, payload: dict) -> None:
        self.documents[self.document_id] = payload

    def get(self):
        return RecordingSnapshot(self.documents.get(self.document_id))


class RecordingSnapshot:
    def __init__(self, payload: dict | None) -> None:
        self._payload = payload

    def to_dict(self) -> dict | None:
        return self._payload


class RecordingBucket:
    def __init__(self, name: str) -> None:
        self.name = name
        self.blobs: dict[str, RecordingBlob] = {}

    def blob(self, name: str):
        blob = RecordingBlob(name)
        self.blobs[name] = blob
        return blob


class RecordingBlob:
    def __init__(self, name: str) -> None:
        self.name = name
        self.content_type = ""
        self.data = b""

    def upload_from_file(self, file_obj, content_type: str, rewind: bool) -> None:
        if rewind:
            file_obj.seek(0)
        self.content_type = content_type
        self.data = file_obj.read()



class RecordingOpenAIClient:
    def __init__(self) -> None:
        self.transcription_request: dict = {}
        self.speech_request: dict = {}
        self.audio = RecordingOpenAIAudio(self)


class RecordingOpenAIAudio:
    def __init__(self, client: RecordingOpenAIClient) -> None:
        self.transcriptions = RecordingTranscriptions(client)
        self.speech = RecordingSpeech(client)


class RecordingTranscriptions:
    def __init__(self, client: RecordingOpenAIClient) -> None:
        self._client = client

    def create(self, **kwargs):
        self._client.transcription_request = kwargs
        return {
            "segments": [
                {"start": 1.0, "end": 2.5, "text": " Hook lands ", "avg_logprob": -0.05},
            ]
        }


class RecordingSpeech:
    def __init__(self, client: RecordingOpenAIClient) -> None:
        self._client = client

    def create(self, **kwargs):
        self._client.speech_request = kwargs
        return RecordingSpeechResponse()


class RecordingSpeechResponse:
    def read(self) -> bytes:
        return b"speech"

if __name__ == "__main__":
    unittest.main()
