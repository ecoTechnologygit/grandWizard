from __future__ import annotations

import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
import unittest

from grand_wizard_backend.adapters import (
    FirebaseAssetStore,
    FirebaseJobStateStore,
    LocalAssetStore,
    OpenAITtsNarrationService,
    OpenAIWhisperTranscriptionService,
)
from grand_wizard_backend.domain import (
    AudioBatch,
    ClipJobState,
    HighlightId,
    HighlightRange,
    MediaAssetId,
    PlatformId,
    PlatformTextConfig,
    TimestampRange,
    TranscriptSegmentId,
    WORKFLOW_STATES,
)
from grand_wizard_backend.pipeline import build_local_pipeline, sample_video_request
from grand_wizard_backend.platforms import PlatformRegistry
from grand_wizard_backend.ports import NarrationRequest, TranscriptionRequest
from grand_wizard_backend.http_api import route
from grand_wizard_backend.server import make_handler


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
        self.assertIsNotNone(clip.narration_asset_id)
        self.assertIn("-narrated", clip.filename)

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

    def test_domain_rejects_invalid_timestamp_ranges_and_state_skips(self) -> None:
        with self.assertRaises(ValueError):
            TimestampRange(100, 100)

        pipeline = build_local_pipeline()
        job = pipeline._new_job(sample_video_request())
        with self.assertRaises(ValueError):
            job.transition(ClipJobState.TRANSCRIBED)


    def test_http_backend_serves_health_and_sample_job_without_credentials(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler())
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            connection.request("GET", "/health")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read()), {"ok": True, "service": "grand-wizard-backend"})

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
        health = route("GET", "/api/health")
        self.assertEqual(health.status.value, 200)
        self.assertEqual(json.loads(health.body), {"ok": True, "service": "grand-wizard-backend"})
        self.assertEqual(health.headers["Access-Control-Allow-Origin"], "*")

        preflight = route("OPTIONS", "/api/jobs/sample")
        self.assertEqual(preflight.status.value, 204)
        self.assertEqual(preflight.headers["Access-Control-Allow-Methods"], "GET,POST,OPTIONS")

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
