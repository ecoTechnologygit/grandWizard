from __future__ import annotations

import json
import sys
import types
from unittest import mock
import unittest
from uuid import UUID
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread

from grand_wizard_backend.domain import ClipJobId, ClipJobState, MediaAssetId, PlatformId
from grand_wizard_backend.http_api import route
from grand_wizard_backend.pipeline import (
    RuntimeConfigurationError,
    _build_openai_client,
    build_local_pipeline,
    build_runtime_pipeline,
    runtime_pipeline_factory,
    upload_session_creator_factory,
)
from grand_wizard_backend.ports import HighlightSelectionResult
from grand_wizard_backend.serialization import decode_clip_job, to_primitive
from grand_wizard_backend.settings import RuntimeSettings
from grand_wizard_backend.server import make_handler


OWNER_TOKEN = "configured-test-token"
AUTH_HEADERS = {"Authorization": f"Bearer {OWNER_TOKEN}"}
SAFE_FIREBASE_CONSTRUCTION_MESSAGE = (
    "Firebase clients could not be constructed from production configuration; "
    "verify Firebase credentials, project, billing, and storage bucket configuration"
)


def create_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "owner_id": "owner-browser",
        "account_id": "default",
        "source_uri": "gs://grand-wizard-uploads/owner-browser/raw-gameplay.mp4",
        "filename": "raw-gameplay.mp4",
        "duration_ms": 90_000,
        "content_type": "video/mp4",
    }
    payload.update(overrides)
    return payload


def upload_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "owner_id": "owner-browser",
        "account_id": "default",
        "filename": "raw-gameplay.mp4",
        "content_type": "video/mp4",
        "byte_size": 524_288_000,
        "duration_ms": 90_000,
    }
    payload.update(overrides)
    return payload




def id_sequence(*values: str):
    iterator = iter(values)

    def next_id() -> str:
        return next(iterator)

    return next_id


def assert_uuid4(test_case: unittest.TestCase, value: str) -> None:
    parsed = UUID(value)
    test_case.assertEqual(parsed.version, 4)
    test_case.assertEqual(str(parsed), value)


class YouTubeImportHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = RuntimeSettings.from_env({"GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN, "GRAND_WIZARD_OWNER_ID": "owner-browser"})
        self.pipeline = build_local_pipeline()
        self.importer_factory = mock.Mock()
        self.payload = {
            "owner_id": "owner-browser",
            "account_id": "default",
            "source_url": "https://youtu.be/BaW_jenozKc",
        }

    def request(self, payload=None, headers=None):
        return route(
            "POST",
            "/imports/youtube",
            lambda: self.pipeline,
            AUTH_HEADERS if headers is None else headers,
            self.settings,
            body=json.dumps(self.payload if payload is None else payload),
            youtube_import_factory=self.importer_factory,
        )

    def test_import_requires_authenticated_owner_and_owned_account_before_downloading(self) -> None:
        other_account = self.pipeline.create_account_package(owner_id="another-owner", display_name="Private")
        cases = (
            (self.payload, {}, 401),
            ({**self.payload, "owner_id": "another-owner"}, AUTH_HEADERS, 404),
            ({**self.payload, "account_id": other_account.account_id.value}, AUTH_HEADERS, 404),
            ({**self.payload, "account_id": "missing"}, AUTH_HEADERS, 404),
        )
        for payload, headers, status in cases:
            with self.subTest(payload=payload, headers=headers):
                response = self.request(payload, headers)
                self.assertEqual(response.status.value, status)
        self.importer_factory.assert_not_called()

    def test_invalid_import_requests_cannot_trigger_downloads(self) -> None:
        for override in (
            {"source_url": "https://youtube.com.attacker.test/watch?v=BaW_jenozKc"},
            {"source_url": "http://127.0.0.1/private"},
            {"source_url": "https://www.youtube.com/playlist?list=PL123"},
            {"source_url": ""},
            {"account_id": ""},
            {"source_uri": "gs://another-bucket/private.mp4"},
        ):
            with self.subTest(override=override):
                self.assertEqual(self.request({**self.payload, **override}).status.value, 400)
        self.importer_factory.assert_not_called()

    def test_unexpected_import_failure_does_not_expose_credentials(self) -> None:
        self.importer_factory.return_value.import_video.side_effect = RuntimeError(
            "storage token=private-secret https://storage.example/source?signature=secret"
        )
        response = self.request()
        self.assertEqual(response.status.value, 500)
        self.assertNotIn("private-secret", response.body.decode())
        self.assertNotIn("signature", response.body.decode())


class PublishingPresetHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = RuntimeSettings.from_env(
            {"GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN, "GRAND_WIZARD_OWNER_ID": "owner-browser"}
        )
        self.pipeline = build_local_pipeline()
        self.payload = {
            "owner_id": "owner-browser",
            "display_name": "My practical answer",
            "platform_id": "tiktok",
            "video_style_id": "searchable-answer",
            "subtitle_style": "clean",
            "caption_style_prompt": "Explain only the practical answer given in this clip.",
            "max_caption_chars": 400,
        }

    def request(self, method: str, path: str, payload=None, *, headers=None, settings=None):
        return route(
            method,
            path,
            lambda: self.pipeline,
            AUTH_HEADERS if headers is None else headers,
            settings or self.settings,
            body=json.dumps(payload) if payload is not None else None,
        )

    def test_catalog_requires_authentication_and_owner_scope(self) -> None:
        path = "/publishing-presets?owner_id=owner-browser"
        self.assertEqual(self.request("GET", path, headers={}).status.value, 401)
        self.assertEqual(self.request("GET", "/publishing-presets?owner_id=other-owner").status.value, 404)
        self.assertEqual(self.request("GET", "/publishing-presets").status.value, 400)
        catalog_response = self.request("GET", path)
        self.assertEqual(catalog_response.status.value, 200)
        catalog = json.loads(catalog_response.body)
        preset_ids = {preset["preset_id"] for preset in catalog["presets"]}
        self.assertEqual(
            preset_ids,
            {
                "instagram-clean-insight", "instagram-mini-lesson", "instagram-quote-context",
                "tiktok-fast-insight", "tiktok-searchable-answer", "tiktok-story-interview", "source-original",
            },
        )
        self.assertTrue(set(catalog["default_preset_ids"]).issubset(preset_ids))
        for preset_id in catalog["default_preset_ids"]:
            response = self.request("GET", f"/publishing-presets/{preset_id}")
            self.assertEqual(response.status.value, 200)

    def test_custom_presets_are_owner_private_and_names_are_unique_per_owner(self) -> None:
        created = self.request("POST", "/publishing-presets", self.payload)
        self.assertEqual(created.status.value, 201)
        preset_id = json.loads(created.body)["preset"]["preset_id"]
        other_settings = RuntimeSettings.from_env(
            {"GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN, "GRAND_WIZARD_OWNER_ID": "other-owner"}
        )
        duplicate = self.request(
            "POST", "/publishing-presets", {**self.payload, "display_name": " MY   practical ANSWER "}
        )
        self.assertEqual(duplicate.status.value, 400)
        foreign_copy = self.request(
            "POST", "/publishing-presets", {**self.payload, "owner_id": "other-owner"}, settings=other_settings
        )
        self.assertEqual(foreign_copy.status.value, 201)
        for method in ("GET", "PUT", "DELETE"):
            with self.subTest(method=method):
                response = self.request(
                    method,
                    f"/publishing-presets/{preset_id}",
                    {**self.payload, "owner_id": "other-owner"} if method == "PUT" else None,
                    settings=other_settings,
                )
                self.assertEqual(response.status.value, 404)
                self.assertNotIn(self.payload["caption_style_prompt"], response.body.decode())
        wrong_owner_create = self.request("POST", "/publishing-presets", {**self.payload, "owner_id": "other-owner"})
        self.assertEqual(wrong_owner_create.status.value, 404)
        owner_catalog = self.request("GET", "/publishing-presets?owner_id=owner-browser")
        custom_ids = {
            preset["preset_id"] for preset in json.loads(owner_catalog.body)["presets"] if not preset["is_builtin"]
        }
        self.assertEqual(custom_ids, {preset_id})
        updated = self.request(
            "PUT", f"/publishing-presets/{preset_id}", {**self.payload, "display_name": "A different answer"}
        )
        self.assertEqual(updated.status.value, 200)
        self.assertEqual(self.request("POST", "/publishing-presets", self.payload).status.value, 201)
        self.assertEqual(self.request("DELETE", f"/publishing-presets/{preset_id}").status.value, 200)
        self.assertEqual(self.request("GET", f"/publishing-presets/{preset_id}").status.value, 404)
        self.assertEqual(self.request("DELETE", f"/publishing-presets/{preset_id}").status.value, 404)

    def test_builtin_presets_cannot_be_changed_or_shadowed_by_client_identity(self) -> None:
        path = "/publishing-presets/instagram-clean-insight"
        original = json.loads(self.request("GET", path).body)
        self.assertEqual(self.request("PUT", path, self.payload).status.value, 400)
        self.assertEqual(self.request("DELETE", path).status.value, 400)
        for identity in ({"preset_id": "instagram-clean-insight"}, {"is_builtin": True}):
            with self.subTest(identity=identity):
                response = self.request("POST", "/publishing-presets", {**self.payload, **identity})
                self.assertEqual(response.status.value, 400)
        self.assertEqual(json.loads(self.request("GET", path).body), original)
        self.assertEqual(self.request("POST", "/publishing-presets", self.payload).status.value, 201)

    def test_invalid_pairings_and_editorial_budgets_are_rejected(self) -> None:
        for override in (
            {"platform_id": "youtube"},
            {"video_style_id": "unknown"},
            {"subtitle_style": "unknown"},
            {"video_style": {"layout": "crop"}},
            {"max_caption_chars": True},
            {"max_caption_chars": 0},
            {"max_caption_chars": 2201},
            {"caption_style_prompt": " "},
            {"caption_style_prompt": "x" * 2001},
            {"caption_template_id": "../another-owner"},
        ):
            with self.subTest(override=override):
                response = self.request("POST", "/publishing-presets", {**self.payload, **override})
                self.assertEqual(response.status.value, 400)
        for budget in (1, 2200):
            with self.subTest(budget=budget):
                response = self.request(
                    "POST", "/publishing-presets",
                    {**self.payload, "display_name": f"Budget {budget}", "max_caption_chars": budget},
                )
                self.assertEqual(response.status.value, 201)

    def test_linked_copy_style_is_owner_private_and_snapshot_survives_later_edits(self) -> None:
        template = self.pipeline.create_caption_template(
            owner_id="owner-browser",
            display_name="Reusable answer",
            platform_label="TikTok",
            display_label="Answer",
            caption_style_prompt="Give the clip's supported answer without exaggeration.",
        )
        foreign_template = self.pipeline.create_caption_template(
            owner_id="other-owner",
            display_name="Private style",
            platform_label="TikTok",
            display_label="Private",
            caption_style_prompt="This private prompt must not be disclosed.",
        )
        linked_payload = {key: value for key, value in self.payload.items() if key != "caption_style_prompt"}
        forbidden = self.request(
            "POST", "/publishing-presets",
            {**linked_payload, "caption_template_id": foreign_template.template_id.value},
        )
        self.assertEqual(forbidden.status.value, 400)
        self.assertNotIn(foreign_template.caption_style_prompt, forbidden.body.decode())
        created = self.request(
            "POST", "/publishing-presets", {**linked_payload, "caption_template_id": template.template_id.value}
        )
        self.assertEqual(created.status.value, 201)
        preset = json.loads(created.body)["preset"]
        self.assertEqual(preset["caption_style_prompt"], template.caption_style_prompt)
        job_response = self.request(
            "POST", "/jobs", create_payload(publishing_preset_ids=[preset["preset_id"]])
        )
        self.assertEqual(job_response.status.value, 201)
        job_id = json.loads(job_response.body)["job_id"]
        self.pipeline.update_caption_template(
            owner_id="owner-browser",
            template_id=template.template_id,
            display_name="Reusable answer",
            platform_label="TikTok",
            display_label="Answer",
            caption_style_prompt="A different style for future presets.",
        )
        saved = self.request("GET", f"/publishing-presets/{preset['preset_id']}")
        self.assertEqual(json.loads(saved.body)["preset"]["caption_style_prompt"], template.caption_style_prompt)
        self.assertEqual(self.request("DELETE", f"/publishing-presets/{preset['preset_id']}").status.value, 200)
        advanced = self.request("POST", f"/jobs/{job_id}/advance", {"account_id": "default"})
        self.assertEqual(advanced.status.value, 200)
        retained = json.loads(advanced.body)["selected_publishing_presets"][0]
        self.assertEqual(retained["caption_style_prompt"], template.caption_style_prompt)

    def test_job_creation_rejects_invalid_duplicate_foreign_and_mixed_selections(self) -> None:
        for selection in (
            None,
            "tiktok-fast-insight",
            [""],
            [False],
            ["../private"],
            ["missing-preset"],
            ["tiktok-fast-insight", " tiktok-fast-insight "],
        ):
            with self.subTest(selection=selection):
                response = self.request("POST", "/jobs", create_payload(publishing_preset_ids=selection))
                self.assertEqual(response.status.value, 400)
        for legacy_selection in (
            {"platform_ids": ["tiktok"]},
            {"platform_ids": []},
            {"platform_config_selection": "default"},
            {"caption_template_ids": []},
        ):
            with self.subTest(legacy_selection=legacy_selection):
                response = self.request(
                    "POST", "/jobs",
                    create_payload(publishing_preset_ids=["tiktok-fast-insight"], **legacy_selection),
                )
                self.assertEqual(response.status.value, 400)
        other_settings = RuntimeSettings.from_env(
            {"GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN, "GRAND_WIZARD_OWNER_ID": "other-owner"}
        )
        private = self.request(
            "POST", "/publishing-presets", {**self.payload, "owner_id": "other-owner"}, settings=other_settings
        )
        self.assertEqual(private.status.value, 201)
        private_id = json.loads(private.body)["preset"]["preset_id"]
        foreign_select = self.request("POST", "/jobs", create_payload(publishing_preset_ids=[private_id]))
        self.assertEqual(foreign_select.status.value, 400)
        self.assertNotIn(self.payload["caption_style_prompt"], foreign_select.body.decode())
        spoofed_owner = self.request(
            "POST", "/jobs", create_payload(owner_id="other-owner", publishing_preset_ids=[private_id])
        )
        self.assertEqual(spoofed_owner.status.value, 404)

    def test_advance_cannot_change_preset_or_caption_selection(self) -> None:
        created = self.request("POST", "/jobs", create_payload(publishing_preset_ids=["tiktok-fast-insight"]))
        self.assertEqual(created.status.value, 201)
        job = json.loads(created.body)
        for changes in (
            {"publishing_preset_ids": ["instagram-clean-insight"]},
            {"platform_ids": ["instagram_reels"]},
            {"platform_config_selection": "default"},
            {"caption_template_ids": []},
        ):
            with self.subTest(changes=changes):
                response = self.request("POST", f"/jobs/{job['job_id']}/advance", {"account_id": "default", **changes})
                self.assertEqual(response.status.value, 400)
        unchanged = self.request("GET", f"/jobs/{job['job_id']}?account_id=default")
        self.assertEqual(json.loads(unchanged.body)["state"], job["state"])
        advanced = self.request("POST", f"/jobs/{job['job_id']}/advance", {"account_id": "default"})
        self.assertEqual(advanced.status.value, 200)
        self.assertNotEqual(json.loads(advanced.body)["state"], job["state"])

    def test_one_rejected_preset_does_not_discard_another_presets_approved_clips(self) -> None:
        selector = self.pipeline._components.highlight_selector
        original_select = selector.select

        def reviewed_selection(request):
            if request.publishing_preset.preset_id == "tiktok-fast-insight":
                return HighlightSelectionResult(())
            return original_select(request)

        created = self.request("POST", "/jobs", create_payload(
            publishing_preset_ids=["instagram-clean-insight", "tiktok-fast-insight"],
        ))
        job_id = json.loads(created.body)["job_id"]
        with mock.patch.object(selector, "select", side_effect=reviewed_selection):
            response = self.request("POST", f"/jobs/{job_id}/advance", {"account_id": "default", "auto_advance": True})
        self.assertEqual(response.status.value, 200)
        delivered = json.loads(response.body)
        self.assertEqual(delivered["state"], "delivered")
        self.assertEqual({clip["publishing_preset_id"] for clip in delivered["rendered_clips"]}, {"instagram-clean-insight"})
        self.assertEqual({tuple(output["by_platform"]) for output in delivered["highlight_text_outputs"]}, {("instagram_reels",)})

    def test_no_approved_clips_stops_before_rendering_instead_of_padding_the_package(self) -> None:
        created = self.request("POST", "/jobs", create_payload(publishing_preset_ids=["tiktok-fast-insight"]))
        job_id = json.loads(created.body)["job_id"]
        with mock.patch.object(self.pipeline._components.highlight_selector, "select", return_value=HighlightSelectionResult(())):
            response = self.request("POST", f"/jobs/{job_id}/advance", {"account_id": "default", "auto_advance": True})
        self.assertEqual(response.status.value, 400)
        failed = json.loads(self.request("GET", f"/jobs/{job_id}?account_id=default").body)
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(failed["highlights"], [])
        self.assertEqual(failed["rendered_clips"], [])
        self.assertIsNone(failed["delivery"])


class JobHttpApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = RuntimeSettings.from_env({"GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN, "GRAND_WIZARD_OWNER_ID": "owner-browser"})
        self.pipeline = build_local_pipeline()
        self.pipeline_factory = lambda: self.pipeline

    def settings_for_owner(self, owner_id: str) -> RuntimeSettings:
        return RuntimeSettings.from_env({"GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN, "GRAND_WIZARD_OWNER_ID": owner_id})

    def advance_to_delivered(self, job_id: str, prefix: str = "") -> dict[str, object]:
        job: dict[str, object] = {"state": None}
        while job["state"] != ClipJobState.DELIVERED.value:
            response = route(
                "POST",
                f"{prefix}/jobs/{job_id}/advance",
                self.pipeline_factory,
                AUTH_HEADERS,
                self.settings,
                body=json.dumps({"account_id": "default", "platform_ids": ["tiktok"], "platform_config_selection": "default"}),
            )
            self.assertEqual(response.status.value, 200)
            job = json.loads(response.body)
        return job

    def advance_persisted_job_to_delivered(self, job_id: str) -> None:
        job = self.pipeline.job_store.get(ClipJobId(job_id))
        while job.state is not ClipJobState.DELIVERED:
            job = self.pipeline.advance(ClipJobId(job_id), platform_ids=(PlatformId("tiktok"),))

    def test_create_get_and_delivery_routes_share_local_job_state(self) -> None:
        create = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(platform_ids=["tiktok"], platform_config_selection="default")),
        )

        self.assertEqual(create.status.value, 201)
        created = json.loads(create.body)
        self.assertEqual(created["owner_id"], "owner-browser")
        self.assertEqual(created["source"]["original_uri"], "gs://grand-wizard-uploads/owner-browser/raw-gameplay.mp4")
        self.assertEqual(created["source"]["filename"], "raw-gameplay.mp4")
        self.assertEqual(created["source"]["duration_ms"], 90_000)
        self.assertEqual(created["source"]["content_type"], "video/mp4")
        self.assertEqual(created["state"], ClipJobState.CREATED.value)

        job_id = created["job_id"]
        assert_uuid4(self, job_id)
        assert_uuid4(self, created["source"]["source_id"])
        self.assertNotEqual(created["source"]["source_id"], "owner-browser-raw-gameplay-mp4")
        delivered = self.advance_to_delivered(job_id)
        platform_text = delivered["highlight_text_outputs"][0]["by_platform"]
        self.assertEqual(tuple(platform_text.keys()), ("tiktok",))

        state = route("GET", f"/jobs/{job_id}?account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        delivery = route("GET", f"/jobs/{job_id}/delivery?account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)

        self.assertEqual(state.status.value, 200)
        self.assertEqual(json.loads(state.body), delivered)
        self.assertEqual(delivery.status.value, 200)
        manifest = json.loads(delivery.body)
        self.assertEqual(manifest, delivered["delivery"])
        self.assertEqual(manifest["clip_assets"][0]["source_range"], delivered["highlights"][0]["source_range"])
        full_text_output = delivered["full_text_output"]
        self.assertEqual(full_text_output["download_url"], f"local://assets/{job_id}-full-text")
        self.assertEqual(manifest["full_text_output"]["download_url"], full_text_output["download_url"])
        sidecar_payload = json.loads(self.pipeline.asset_store.get_bytes(MediaAssetId(full_text_output["asset_id"])))
        self.assertEqual(sidecar_payload["summary"], full_text_output["summary"])
        self.assertEqual(sidecar_payload["transcript_text"], full_text_output["transcript_text"])
        self.assertEqual(sidecar_payload["segments"][0]["text"], "Opening context sets up the source footage.")
        self.assertIn("Milestone reaction: The transcript marks this range as the strongest standalone posting hook.", sidecar_payload["platform_copy"]["highlight-01"]["tiktok"]["caption"])


    def test_delivered_job_library_is_owner_scoped_delivered_only_and_newest_first(self) -> None:
        older = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(filename="older-delivered.mp4", source_uri="local://uploads/owner-browser/older-delivered.mp4")),
        )
        older_job_id = json.loads(older.body)["job_id"]
        self.advance_to_delivered(older_job_id)

        failed = self.pipeline.create(
            build_local_create_request(filename="failed.mp4", source_uri="local://uploads/owner-browser/failed.mp4")
        )
        self.pipeline.job_store.save(failed.fail("deterministic failure after create"))
        created = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(filename="created.mp4", source_uri="local://uploads/owner-browser/created.mp4")),
        )
        self.assertEqual(created.status.value, 201)

        rival = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings_for_owner("other-owner"),
            body=json.dumps(
                create_payload(
                    owner_id="other-owner",
                    filename="rival-delivered.mp4",
                    source_uri="local://uploads/other-owner/rival-delivered.mp4",
                )
            ),
        )
        rival_job_id = json.loads(rival.body)["job_id"]
        self.advance_persisted_job_to_delivered(rival_job_id)

        newer = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(filename="newer-delivered.mp4", source_uri="local://uploads/owner-browser/newer-delivered.mp4")),
        )
        newer_job_id = json.loads(newer.body)["job_id"]
        self.advance_to_delivered(newer_job_id)

        response = route("GET", "/jobs?owner_id=owner-browser&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        other_owner_response = route("GET", "/jobs?owner_id=other-owner&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        rival_result = route(
            "GET",
            f"/jobs/{rival_job_id}/result?owner_id=other-owner&account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
        )

        self.assertEqual(response.status.value, 200)
        jobs = json.loads(response.body)["jobs"]
        self.assertEqual([item["job_id"] for item in jobs], [newer_job_id, older_job_id])
        self.assertEqual([item["filename"] for item in jobs], ["newer-delivered.mp4", "older-delivered.mp4"])
        self.assertTrue(all(item["clip_count"] > 0 for item in jobs))
        self.assertNotIn("failed.mp4", [item["filename"] for item in jobs])
        self.assertNotIn("created.mp4", [item["filename"] for item in jobs])
        self.assertEqual(other_owner_response.status.value, 404)
        self.assertEqual(json.loads(other_owner_response.body), {"error": "not found"})
        self.assertEqual(rival_result.status.value, 404)
        self.assertEqual(json.loads(rival_result.body), {"error": "not found"})

    def test_account_packages_scope_uploads_jobs_library_and_results(self) -> None:
        initial_accounts = route(
            "GET",
            "/accounts?owner_id=owner-browser",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
        )
        self.assertEqual(initial_accounts.status.value, 200)
        self.assertEqual(json.loads(initial_accounts.body)["accounts"][0]["account_id"], "default")

        created_account = route(
            "POST",
            "/accounts",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps({"owner_id": "owner-browser", "display_name": "Streetwear Shorts", "niche": "Drop clips"}),
        )
        self.assertEqual(created_account.status.value, 201)
        account = json.loads(created_account.body)["account"]
        account_id = account["account_id"]
        self.assertEqual(account["owner_id"], "owner-browser")
        self.assertEqual(account["display_name"], "Streetwear Shorts")

        upload = route(
            "POST",
            "/uploads",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(upload_payload(account_id=account_id, filename="../launch.mov", content_type="video/quicktime")),
        )
        self.assertEqual(upload.status.value, 201)
        session = json.loads(upload.body)
        self.assertEqual(session["account_id"], account_id)
        self.assertIn(f"/owner-browser/{account_id}/", session["source_uri"])
        self.assertEqual(session["upload"]["storage_path"], f"uploads/owner-browser/{account_id}/{session['upload_session_id']}/launch.mov")

        custom_create = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                create_payload(
                    account_id=account_id,
                    source_uri=session["source_uri"],
                    upload_session_id=session["upload_session_id"],
                    filename=session["filename"],
                    duration_ms=session["duration_ms"],
                    content_type=session["content_type"],
                )
            ),
        )
        default_create = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(filename="default-account.mp4", source_uri="local://uploads/owner-browser/default/default-account.mp4")),
        )
        missing_account = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(account_id="missing-account")),
        )
        self.assertEqual(custom_create.status.value, 201)
        self.assertEqual(default_create.status.value, 201)
        self.assertEqual(missing_account.status.value, 400)
        custom_job_id = json.loads(custom_create.body)["job_id"]
        default_job_id = json.loads(default_create.body)["job_id"]
        while self.pipeline.job_store.get(ClipJobId(custom_job_id)).state is not ClipJobState.DELIVERED:
            self.pipeline.advance(ClipJobId(custom_job_id), platform_ids=(PlatformId("tiktok"),))
        while self.pipeline.job_store.get(ClipJobId(default_job_id)).state is not ClipJobState.DELIVERED:
            self.pipeline.advance(ClipJobId(default_job_id), platform_ids=(PlatformId("tiktok"),))

        custom_library = route("GET", f"/jobs?owner_id=owner-browser&account_id={account_id}", self.pipeline_factory, AUTH_HEADERS, self.settings)
        default_library = route("GET", "/jobs?owner_id=owner-browser&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        custom_result = route("GET", f"/jobs/{custom_job_id}/result?owner_id=owner-browser&account_id={account_id}", self.pipeline_factory, AUTH_HEADERS, self.settings)
        wrong_account_result = route("GET", f"/jobs/{custom_job_id}/result?owner_id=owner-browser&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        conflicting_advance = route(
            "POST",
            f"/jobs/{custom_job_id}/advance?account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps({"owner_id": "owner-browser", "account_id": account_id, "platform_ids": ["tiktok"], "platform_config_selection": "default"}),
        )

        self.assertEqual(custom_library.status.value, 200)
        self.assertEqual(default_library.status.value, 200)
        self.assertEqual([item["job_id"] for item in json.loads(custom_library.body)["jobs"]], [custom_job_id])
        self.assertEqual([item["job_id"] for item in json.loads(default_library.body)["jobs"]], [default_job_id])
        self.assertEqual(json.loads(custom_result.body)["job"]["account_id"], account_id)
        self.assertEqual(wrong_account_result.status.value, 404)
        self.assertEqual(conflicting_advance.status.value, 404)

    def test_legacy_job_state_and_delivery_reads_are_bound_to_authenticated_owner(self) -> None:
        rival = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings_for_owner("other-owner"),
            body=json.dumps(
                create_payload(
                    owner_id="other-owner",
                    filename="rival-legacy-read.mp4",
                    source_uri="local://uploads/other-owner/rival-legacy-read.mp4",
                )
            ),
        )
        self.assertEqual(rival.status.value, 201)
        rival_job_id = json.loads(rival.body)["job_id"]
        self.advance_persisted_job_to_delivered(rival_job_id)

        state_without_owner = route("GET", f"/jobs/{rival_job_id}?account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        delivery_without_owner = route(
            "GET",
            f"/jobs/{rival_job_id}/delivery?account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
        )
        state_with_spoofed_owner = route(
            "GET",
            f"/jobs/{rival_job_id}?owner_id=other-owner&account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
        )
        delivery_with_spoofed_owner = route(
            "GET",
            f"/jobs/{rival_job_id}/delivery?owner_id=other-owner&account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
        )

        for response in (
            state_without_owner,
            delivery_without_owner,
            state_with_spoofed_owner,
            delivery_with_spoofed_owner,
        ):
            self.assertEqual(response.status.value, 404)
            self.assertEqual(json.loads(response.body), {"error": "not found"})
            self.assertNotIn("rival-legacy-read.mp4", response.body.decode())


    def test_advance_route_is_bound_to_authenticated_owner(self) -> None:
        rival = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings_for_owner("other-owner"),
            body=json.dumps(
                create_payload(
                    owner_id="other-owner",
                    filename="rival-advance-read.mp4",
                    source_uri="local://uploads/other-owner/rival-advance-read.mp4",
                )
            ),
        )
        self.assertEqual(rival.status.value, 201)
        rival_job_id = json.loads(rival.body)["job_id"]
        self.advance_persisted_job_to_delivered(rival_job_id)

        without_owner = route(
            "POST",
            f"/jobs/{rival_job_id}/advance?account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps({"account_id": "default", "platform_ids": ["tiktok"], "platform_config_selection": "default"}),
        )
        with_spoofed_query_owner = route(
            "POST",
            f"/jobs/{rival_job_id}/advance?owner_id=other-owner&account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps({"account_id": "default", "platform_ids": ["tiktok"], "platform_config_selection": "default"}),
        )
        with_spoofed_body_owner = route(
            "POST",
            f"/jobs/{rival_job_id}/advance?account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps({"owner_id": "other-owner", "platform_ids": ["tiktok"], "platform_config_selection": "default"}),
        )

        for response in (without_owner, with_spoofed_query_owner, with_spoofed_body_owner):
            self.assertEqual(response.status.value, 404)
            self.assertEqual(json.loads(response.body), {"error": "not found"})
            body_text = response.body.decode()
            self.assertNotIn(rival_job_id, body_text)
            self.assertNotIn("other-owner", body_text)
            self.assertNotIn("rival-advance-read.mp4", body_text)

    def test_reopened_result_returns_delivery_detail_and_source_video_link_when_available(self) -> None:
        create = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(filename="source-available.mp4", source_uri="local://uploads/owner-browser/source-available.mp4")),
        )
        job_id = json.loads(create.body)["job_id"]
        delivered = self.advance_to_delivered(job_id)

        response = route("GET", f"/jobs/{job_id}/result?owner_id=owner-browser&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        cross_owner = route("GET", f"/jobs/{job_id}/result?owner_id=other-owner&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)

        self.assertEqual(response.status.value, 200)
        result = json.loads(response.body)
        self.assertEqual(result["job"], delivered)
        self.assertEqual(result["delivery"], delivered["delivery"])
        self.assertEqual(result["source_video"]["filename"], "source-available.mp4")
        self.assertEqual(result["source_video"]["download_url"], "local://uploads/owner-browser/source-available.mp4")
        self.assertIsNone(result["source_video"]["unavailable_reason"])
        self.assertEqual(result["delivery"]["full_text_output"]["download_url"], delivered["full_text_output"]["download_url"])
        self.assertEqual(result["job"]["full_text_output"]["download_url"], delivered["full_text_output"]["download_url"])
        cross_owner_body = cross_owner.body.decode()
        self.assertNotIn(delivered["full_text_output"]["download_url"], cross_owner_body)
        self.assertNotIn(delivered["full_text_output"]["summary"], cross_owner_body)
        self.assertEqual(cross_owner.status.value, 404)
        self.assertEqual(json.loads(cross_owner.body), {"error": "not found"})

    def test_reopened_result_keeps_artifacts_when_original_source_link_is_unavailable(self) -> None:
        create = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(filename="source-gone.mp4", source_uri="gs://missing-source-bucket/source-gone.mp4")),
        )
        job_id = json.loads(create.body)["job_id"]
        delivered = self.advance_to_delivered(job_id)

        response = route("GET", f"/jobs/{job_id}/result?owner_id=owner-browser&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)

        self.assertEqual(response.status.value, 200)
        result = json.loads(response.body)
        self.assertIsNone(result["source_video"]["download_url"])
        self.assertEqual(result["source_video"]["unavailable_reason"], "Original source video access is unavailable.")
        self.assertEqual(result["delivery"]["clip_assets"], delivered["delivery"]["clip_assets"])
        self.assertEqual(result["delivery"]["full_text_output"], delivered["delivery"]["full_text_output"])
        self.assertEqual(result["delivery"]["highlight_text_outputs"], delivered["delivery"]["highlight_text_outputs"])

    def test_upload_sessions_use_generated_ids_and_jobs_carry_source_ids(self) -> None:
        upload_factory = upload_session_creator_factory(
            self.settings,
            id_generator=id_sequence("upload-session-001", "upload-session-002"),
        )
        first_upload = route(
            "POST",
            "/uploads",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(upload_payload(filename="../raw gameplay.mov", content_type="video/quicktime")),
            upload_session_factory=upload_factory,
        )
        second_upload = route(
            "POST",
            "/uploads",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(upload_payload(filename="../raw gameplay.mov", content_type="video/quicktime")),
            upload_session_factory=upload_factory,
        )

        self.assertEqual(first_upload.status.value, 201)
        self.assertEqual(second_upload.status.value, 201)
        first_session = json.loads(first_upload.body)
        second_session = json.loads(second_upload.body)
        self.assertEqual(first_session["upload_session_id"], "upload-session-001")
        self.assertEqual(second_session["upload_session_id"], "upload-session-002")
        self.assertNotEqual(first_session["upload_session_id"], second_session["upload_session_id"])
        self.assertEqual(first_session["filename"], "raw-gameplay.mov")
        self.assertEqual(second_session["filename"], "raw-gameplay.mov")
        self.assertEqual(first_session["content_type"], "video/quicktime")

        self.assertEqual(first_session["byte_size"], 524_288_000)
        self.assertEqual(first_session["duration_ms"], 90_000)
        self.assertEqual(first_session["upload"]["storage_path"], "uploads/owner-browser/default/upload-session-001/raw-gameplay.mov")
        self.assertEqual(second_session["upload"]["storage_path"], "uploads/owner-browser/default/upload-session-002/raw-gameplay.mov")
        self.assertEqual(first_session["source_uri"], f"local://{first_session['upload']['storage_path']}")
        self.assertEqual(second_session["source_uri"], f"local://{second_session['upload']['storage_path']}")
        self.assertEqual(first_session["upload"]["url"], first_session["source_uri"])
        self.assertEqual(second_session["upload"]["url"], second_session["source_uri"])
        self.assertNotIn("..", first_session["source_uri"])
        self.assertNotIn("..", second_session["source_uri"])

        pipeline = build_local_pipeline(id_generator=id_sequence("job-opaque-001", "job-opaque-002"))
        pipeline_factory = lambda: pipeline
        create_responses = []
        for session in (first_session, second_session):
            create_responses.append(
                route(
                    "POST",
                    "/jobs",
                    pipeline_factory,
                    AUTH_HEADERS,
                    self.settings,
                    body=json.dumps(
                        create_payload(
                            source_uri=session["source_uri"],
                            upload_session_id=session["upload_session_id"],
                            filename=session["filename"],
                            duration_ms=session["duration_ms"],
                            content_type=session["content_type"],
                        )
                    ),
                )
            )

        first_job = json.loads(create_responses[0].body)
        second_job = json.loads(create_responses[1].body)
        self.assertEqual(create_responses[0].status.value, 201)
        self.assertEqual(create_responses[1].status.value, 201)
        self.assertEqual(first_job["job_id"], "job-opaque-001")
        self.assertEqual(second_job["job_id"], "job-opaque-002")
        self.assertNotEqual(first_job["job_id"], second_job["job_id"])
        self.assertEqual(first_job["source"]["source_id"], "upload-session-001")
        self.assertEqual(second_job["source"]["source_id"], "upload-session-002")
        self.assertEqual(first_job["source"]["filename"], "raw-gameplay.mov")
        self.assertEqual(second_job["source"]["filename"], "raw-gameplay.mov")

        delivered = []
        for created in (first_job, second_job):
            job = pipeline.job_store.get(ClipJobId(created["job_id"]))
            while job.state is not ClipJobState.DELIVERED:
                job = pipeline.advance(job.job_id, platform_ids=(PlatformId("tiktok"),))
            delivered.append(to_primitive(job))

        self.assertEqual(pipeline.job_store.get(ClipJobId("job-opaque-001")).source.source_id.value, "upload-session-001")
        self.assertEqual(pipeline.job_store.get(ClipJobId("job-opaque-002")).source.source_id.value, "upload-session-002")
        self.assertEqual({job["job_id"] for job in delivered}, {"job-opaque-001", "job-opaque-002"})
        first_assets = {
            delivered[0]["audio_batches"][0]["asset_id"],
            delivered[0]["rendered_clips"][0]["asset_id"],
            delivered[0]["full_text_output"]["asset_id"],
        }
        second_assets = {
            delivered[1]["audio_batches"][0]["asset_id"],
            delivered[1]["rendered_clips"][0]["asset_id"],
            delivered[1]["full_text_output"]["asset_id"],
        }
        self.assertTrue(all(asset_id.startswith("job-opaque-001") for asset_id in first_assets))
        self.assertTrue(all(asset_id.startswith("job-opaque-002") for asset_id in second_assets))
        self.assertTrue(first_assets.isdisjoint(second_assets))
        self.assertTrue(delivered[0]["audio_batches"][0]["uri"].endswith("/job-opaque-001-audio-00"))
        self.assertTrue(delivered[1]["audio_batches"][0]["uri"].endswith("/job-opaque-002-audio-00"))
        self.assertEqual(delivered[0]["full_text_output"]["uri"], "local://assets/job-opaque-001-full-text")
        self.assertEqual(delivered[1]["full_text_output"]["uri"], "local://assets/job-opaque-002-full-text")
        self.assertEqual(delivered[0]["full_text_output"]["download_url"], "local://assets/job-opaque-001-full-text")
        self.assertEqual(delivered[1]["full_text_output"]["download_url"], "local://assets/job-opaque-002-full-text")
        self.assertEqual(delivered[0]["rendered_clips"][0]["filename"], "raw-gameplay-highlight-01.mp4")
        self.assertEqual(delivered[1]["rendered_clips"][0]["filename"], "raw-gameplay-highlight-01.mp4")
        round_tripped = [to_primitive(decode_clip_job(job)) for job in delivered]
        self.assertEqual([job["job_id"] for job in round_tripped], ["job-opaque-001", "job-opaque-002"])
        self.assertEqual([job["source"]["source_id"] for job in round_tripped], ["upload-session-001", "upload-session-002"])
        self.assertEqual(
            [job["delivery"]["full_text_output"]["asset_id"] for job in round_tripped],
            ["job-opaque-001-full-text", "job-opaque-002-full-text"],
        )
        legacy_payload = json.loads(json.dumps(delivered[0]))
        del legacy_payload["full_text_output"]["download_url"]
        del legacy_payload["delivery"]["full_text_output"]["download_url"]
        legacy_round_trip = to_primitive(decode_clip_job(legacy_payload))
        self.assertIsNone(legacy_round_trip["full_text_output"]["download_url"])
        self.assertIsNone(legacy_round_trip["delivery"]["full_text_output"]["download_url"])
        nullable_payload = json.loads(json.dumps(delivered[1]))
        nullable_payload["full_text_output"]["download_url"] = None
        nullable_payload["delivery"]["full_text_output"]["download_url"] = None
        nullable_round_trip = to_primitive(decode_clip_job(nullable_payload))
        self.assertIsNone(nullable_round_trip["full_text_output"]["download_url"])
        self.assertIsNone(nullable_round_trip["delivery"]["full_text_output"]["download_url"])

    def test_source_ingest_endpoint_is_removed(self) -> None:
        response = route(
            "POST",
            "/source-ingests",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps({"owner_id": "owner-browser", "account_id": "default", "source_url": "https://youtu.be/clip-42"}),
        )

        self.assertEqual(response.status.value, 404)
        self.assertEqual(json.loads(response.body), {"error": "not found"})
        self.assertNotIn(OWNER_TOKEN, response.body.decode())

    def test_default_upload_session_ids_are_uuid4(self) -> None:
        response = route(
            "POST",
            "/uploads",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(upload_payload()),
        )

        self.assertEqual(response.status.value, 201)
        session = json.loads(response.body)
        assert_uuid4(self, session["upload_session_id"])
        self.assertIn(f"/{session['upload_session_id']}/", session["source_uri"])

    def test_direct_job_create_without_upload_session_mints_fresh_source_id(self) -> None:
        pipeline = build_local_pipeline(
            id_generator=id_sequence("direct-source-001", "direct-job-001", "direct-source-002", "direct-job-002")
        )
        pipeline_factory = lambda: pipeline
        first = route(
            "POST",
            "/jobs",
            pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(filename="same name.mp4")),
        )
        second = route(
            "POST",
            "/jobs",
            pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(filename="same name.mp4")),
        )

        self.assertEqual(first.status.value, 201)
        self.assertEqual(second.status.value, 201)
        first_job = json.loads(first.body)
        second_job = json.loads(second.body)
        self.assertEqual(first_job["job_id"], "direct-job-001")
        self.assertEqual(second_job["job_id"], "direct-job-002")
        self.assertEqual(first_job["source"]["source_id"], "direct-source-001")
        self.assertEqual(second_job["source"]["source_id"], "direct-source-002")
        self.assertEqual(first_job["source"]["filename"], "same-name.mp4")
        self.assertEqual(second_job["source"]["filename"], "same-name.mp4")
        self.assertEqual(pipeline.job_store.get(ClipJobId("direct-job-001")).source.source_id.value, "direct-source-001")
        self.assertEqual(pipeline.job_store.get(ClipJobId("direct-job-002")).source.source_id.value, "direct-source-002")

    def test_legacy_serialized_slug_ids_and_display_name_remain_readable(self) -> None:
        seeded = self.pipeline.run(
            build_local_create_request(
                filename="legacy-seed.mp4",
                source_uri="local://uploads/owner-browser/legacy-seed.mp4",
                platform_ids=["tiktok"],
            )
        )
        legacy_payload = to_primitive(seeded)
        legacy_payload["job_id"] = "job-owner-browser-legacy-final"
        legacy_payload["owner_id"] = "owner-browser"
        del legacy_payload["account_id"]
        legacy_payload["source"]["source_id"] = "owner-browser-legacy-final"
        legacy_payload["source"]["original_uri"] = "local://uploads/owner-browser/legacy/Legacy Final.mov"
        legacy_payload["source"]["filename"] = "Legacy Final.mov"
        legacy_payload["rendered_clips"][0]["filename"] = "Legacy Final-highlight-01.mp4"
        legacy_payload["delivery"]["clip_assets"][0]["filename"] = "Legacy Final-highlight-01.mp4"
        legacy_job = decode_clip_job(legacy_payload)
        self.pipeline.job_store.save(legacy_job)

        state = route(
            "GET",
            "/jobs/job-owner-browser-legacy-final?account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
        )
        library = route("GET", "/jobs?owner_id=owner-browser&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        result = route(
            "GET",
            "/jobs/job-owner-browser-legacy-final/result?owner_id=owner-browser&account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
        )

        self.assertEqual(state.status.value, 200)
        self.assertEqual(result.status.value, 200)
        state_payload = json.loads(state.body)
        library_payload = json.loads(library.body)
        result_payload = json.loads(result.body)
        self.assertEqual(state_payload["job_id"], "job-owner-browser-legacy-final")
        self.assertEqual(state_payload["account_id"], "default")
        self.assertEqual(state_payload["source"]["source_id"], "owner-browser-legacy-final")
        self.assertEqual(state_payload["source"]["filename"], "Legacy Final.mov")
        self.assertEqual(library_payload["jobs"][0]["job_id"], "job-owner-browser-legacy-final")
        self.assertEqual(library_payload["jobs"][0]["filename"], "Legacy Final.mov")
        self.assertEqual(result_payload["job"]["source"]["filename"], "Legacy Final.mov")
        self.assertEqual(result_payload["delivery"]["clip_assets"][0]["filename"], "Legacy Final-highlight-01.mp4")
        self.assertEqual(result_payload["source_video"]["filename"], "Legacy Final.mov")
        self.assertEqual(result_payload["source_video"]["download_url"], "local://uploads/owner-browser/legacy/Legacy Final.mov")

    def test_bad_json_and_validation_failures_return_safe_400_payloads(self) -> None:
        bad_json = route("POST", "/jobs", self.pipeline_factory, AUTH_HEADERS, self.settings, body="{")
        invalid = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(duration_ms=0)),
        )

        self.assertEqual(bad_json.status.value, 400)
        self.assertEqual(json.loads(bad_json.body), {"error": "invalid json"})
        self.assertEqual(invalid.status.value, 400)
        invalid_payload = json.loads(invalid.body)
        self.assertEqual(invalid_payload["error"], "invalid request")
        self.assertIn("duration_ms", invalid_payload["message"])
        self.assertNotIn("Traceback", invalid.body.decode())
        self.assertNotIn(OWNER_TOKEN, invalid.body.decode())


    def test_caption_template_crud_validation_and_owner_isolation(self) -> None:
        unauthenticated = route("GET", "/caption-templates?owner_id=owner-browser&account_id=default", self.pipeline_factory, {}, self.settings)
        self.assertEqual(unauthenticated.status.value, 401)

        unsafe_id = route(
            "POST",
            "/caption-templates",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                {
                    "owner_id": "owner-browser",
                    "template_id": "client-id",
                    "display_name": "Client id",
                    "platform_label": "TikTok",
                    "display_label": "Hook",
                    "caption_style_prompt": "Write a hook.",
                }
            ),
        )
        blank_name = route(
            "POST",
            "/caption-templates",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                {
                    "owner_id": "owner-browser",
                    "display_name": " ",
                    "platform_label": "TikTok",
                    "display_label": "Hook",
                    "caption_style_prompt": "Write a hook.",
                }
            ),
        )
        unsupported_comment = route(
            "POST",
            "/caption-templates",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                {
                    "owner_id": "owner-browser",
                    "display_name": "Comment attempt",
                    "platform_label": "TikTok",
                    "display_label": "Hook",
                    "caption_style_prompt": "Write a hook.",
                    "first_comment_prompt": "Not in caption-only scope.",
                }
            ),
        )
        too_long_prompt = route(
            "POST",
            "/caption-templates",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                {
                    "owner_id": "owner-browser",
                    "display_name": "Too long",
                    "platform_label": "TikTok",
                    "display_label": "Hook",
                    "caption_style_prompt": "x" * 2001,
                }
            ),
        )
        wrong_owner_create = route(
            "POST",
            "/caption-templates",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                {
                    "owner_id": "other-owner",
                    "display_name": "Wrong owner",
                    "platform_label": "TikTok",
                    "display_label": "Hook",
                    "caption_style_prompt": "Write a hook.",
                }
            ),
        )

        for response in (unsafe_id, blank_name, unsupported_comment, too_long_prompt):
            self.assertEqual(response.status.value, 400)
            self.assertEqual(json.loads(response.body)["error"], "invalid request")
            self.assertNotIn(OWNER_TOKEN, response.body.decode())
            self.assertNotIn("Traceback", response.body.decode())
        self.assertEqual(wrong_owner_create.status.value, 404)

        created = route(
            "POST",
            "/caption-templates",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                {
                    "owner_id": "owner-browser",
                    "display_name": "High energy hook",
                    "platform_label": "TikTok",
                    "display_label": "Hook caption",
                    "caption_style_prompt": "Write one high-energy caption with a concrete payoff.",
                }
            ),
        )
        self.assertEqual(created.status.value, 201)
        template = json.loads(created.body)
        template_id = template["template_id"]
        assert_uuid4(self, template_id)
        self.assertEqual(template["owner_id"], "owner-browser")
        self.assertEqual(template["display_name"], "High energy hook")
        self.assertEqual(template["platform_label"], "TikTok")
        self.assertEqual(template["display_label"], "Hook caption")
        self.assertTrue(template["created_at"])
        self.assertTrue(template["updated_at"])

        duplicate = route(
            "POST",
            "/caption-templates",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                {
                    "owner_id": "owner-browser",
                    "display_name": " high   ENERGY hook ",
                    "platform_label": "Shorts",
                    "display_label": "Duplicate",
                    "caption_style_prompt": "Different prompt.",
                }
            ),
        )
        listed = route("GET", "/caption-templates?owner_id=owner-browser&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        cross_owner_list = route("GET", "/caption-templates?owner_id=other-owner&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        cross_owner_get = route("GET", f"/caption-templates/{template_id}?owner_id=other-owner&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)

        self.assertEqual(duplicate.status.value, 400)
        self.assertEqual(listed.status.value, 200)
        self.assertEqual([item["template_id"] for item in json.loads(listed.body)["templates"]], [template_id])
        self.assertEqual(cross_owner_list.status.value, 404)
        self.assertEqual(cross_owner_get.status.value, 404)
        self.assertNotIn("High energy hook", cross_owner_get.body.decode())

        updated = route(
            "PUT",
            f"/caption-templates/{template_id}",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                {
                    "owner_id": "owner-browser",
                    "display_name": "Calm explainer",
                    "platform_label": "LinkedIn clip",
                    "display_label": "Explainer caption",
                    "caption_style_prompt": "Write one calm caption focused on the lesson.",
                }
            ),
        )
        self.assertEqual(updated.status.value, 200)
        updated_payload = json.loads(updated.body)
        self.assertEqual(updated_payload["template_id"], template_id)
        self.assertEqual(updated_payload["created_at"], template["created_at"])
        self.assertEqual(updated_payload["display_name"], "Calm explainer")
        self.assertEqual(updated_payload["caption_style_prompt"], "Write one calm caption focused on the lesson.")

        deleted = route("DELETE", f"/caption-templates/{template_id}?owner_id=owner-browser&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        missing_delete = route("DELETE", f"/caption-templates/{template_id}?owner_id=owner-browser&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        relisted = route("GET", "/caption-templates?owner_id=owner-browser&account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        self.assertEqual(deleted.status.value, 200)
        self.assertEqual(json.loads(deleted.body), {"deleted": True})
        self.assertEqual(missing_delete.status.value, 404)
        self.assertEqual(json.loads(relisted.body)["templates"], [])

    def test_job_create_rejects_payload_owner_before_foreign_template_resolution(self) -> None:
        pipeline = build_local_pipeline(
            id_generator=id_sequence(
                "template-rival-secret",
                "source-leak-attempt",
                "job-leak-attempt",
            )
        )
        pipeline_factory = lambda: pipeline
        foreign_template = pipeline.create_caption_template(
            owner_id="other-owner",
            display_name="Rival secret style",
            platform_label="TikTok",
            caption_style_prompt="Leaked prompt that must never appear in create errors.",
            display_label="Secret caption",
        )

        response = route(
            "POST",
            "/jobs",
            pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                create_payload(
                    owner_id="other-owner",
                    source_uri="local://uploads/other-owner/private-source.mp4",
                    caption_template_ids=[foreign_template.template_id.value],
                )
            ),
        )

        self.assertEqual(response.status.value, 404)
        self.assertEqual(json.loads(response.body), {"error": "not found"})
        body_text = response.body.decode()
        self.assertNotIn(foreign_template.template_id.value, body_text)
        self.assertNotIn("Rival secret style", body_text)
        self.assertNotIn("Leaked prompt", body_text)
        self.assertNotIn("other-owner", body_text)

    def test_selected_caption_templates_drive_generation_and_persisted_delivery(self) -> None:
        pipeline = build_local_pipeline(
            id_generator=id_sequence(
                "template-fast",
                "template-calm",
                "source-template-job",
                "job-template-driven",
                "source-wrong-owner",
                "job-wrong-owner",
            )
        )
        pipeline_factory = lambda: pipeline
        first = route(
            "POST",
            "/caption-templates",
            pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                {
                    "owner_id": "owner-browser",
                    "display_name": "Fast hook",
                    "platform_label": "TikTok",
                    "display_label": "Fast caption",
                    "caption_style_prompt": "Write one punchy caption for a fast hook.",
                }
            ),
        )
        second = route(
            "POST",
            "/caption-templates",
            pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                {
                    "owner_id": "owner-browser",
                    "display_name": "Calm recap",
                    "platform_label": "Newsletter clip",
                    "display_label": "Recap caption",
                    "caption_style_prompt": "Write one calm recap caption.",
                }
            ),
        )
        first_id = json.loads(first.body)["template_id"]
        second_id = json.loads(second.body)["template_id"]

        injection_attempt = route(
            "POST",
            "/jobs",
            pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(caption_style_prompt="client prompt bodies are not accepted")),
        )
        create = route(
            "POST",
            "/jobs",
            pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(caption_template_ids=[first_id, second_id], platform_ids=["tiktok"])),
        )
        wrong_owner_select = route(
            "POST",
            "/jobs",
            pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                create_payload(
                    owner_id="other-owner",
                    source_uri="local://uploads/other-owner/raw.mp4",
                    caption_template_ids=[first_id],
                )
            ),
        )

        self.assertEqual(injection_attempt.status.value, 400)
        self.assertIn("unsupported job request field", json.loads(injection_attempt.body)["message"])
        self.assertEqual(wrong_owner_select.status.value, 404)
        self.assertEqual(json.loads(wrong_owner_select.body), {"error": "not found"})
        self.assertNotIn(first_id, wrong_owner_select.body.decode())
        self.assertNotIn("other-owner", wrong_owner_select.body.decode())
        self.assertEqual(create.status.value, 201)
        created = json.loads(create.body)
        self.assertEqual(created["job_id"], "job-template-driven")
        self.assertEqual([item["template_id"] for item in created["selected_caption_templates"]], [first_id, second_id])

        job = created
        while job["state"] != ClipJobState.DELIVERED.value:
            advanced = route(
                "POST",
                "/jobs/job-template-driven/advance?account_id=default",
                pipeline_factory,
                AUTH_HEADERS,
                self.settings,
                body=json.dumps(
                    {
                        "platform_ids": ["tiktok"],
                        "platform_config_selection": "default",
                        "caption_template_ids": [first_id, second_id],
                    }
                ),
            )
            self.assertEqual(advanced.status.value, 200)
            job = json.loads(advanced.body)

        output = job["delivery"]["highlight_text_outputs"][0]
        self.assertEqual(output["by_platform"], {})
        self.assertEqual(set(output["by_caption_template"].keys()), {first_id, second_id})
        self.assertIn("Write one punchy caption", output["by_caption_template"][first_id]["caption"])
        self.assertEqual(output["by_caption_template"][first_id]["template_name"], "Fast hook")
        self.assertEqual(output["by_caption_template"][second_id]["display_label"], "Recap caption")
        self.assertEqual(job["delivery"]["clip_assets"][0]["source_range"], job["highlights"][0]["source_range"])
        self.assertEqual(job["rendered_clips"], job["delivery"]["clip_assets"])

        sidecar_payload = json.loads(pipeline.asset_store.get_bytes(MediaAssetId(job["full_text_output"]["asset_id"])))
        self.assertEqual(sidecar_payload["platform_copy"]["highlight-01"], {})
        self.assertEqual(
            sidecar_payload["caption_template_copy"]["highlight-01"][first_id]["platform_label"],
            "TikTok",
        )

        round_tripped = to_primitive(decode_clip_job(job))
        self.assertEqual(round_tripped["selected_caption_templates"][0]["template_id"], first_id)
        legacy_payload = json.loads(json.dumps(job))
        del legacy_payload["selected_caption_templates"]
        legacy_round_trip = to_primitive(decode_clip_job(legacy_payload))
        self.assertEqual(legacy_round_trip["selected_caption_templates"], [])

    def test_invalid_upload_sessions_return_safe_400_payloads(self) -> None:
        bad_json = route("POST", "/uploads", self.pipeline_factory, AUTH_HEADERS, self.settings, body="{")
        invalid_size = route(
            "POST",
            "/uploads",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(upload_payload(byte_size=0)),
        )
        full_bytes_attempt = route(
            "POST",
            "/uploads",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(upload_payload(data="not accepted through functions")),
        )
        origin_body_attempt = route(
            "POST",
            "/uploads",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(upload_payload(origin="https://console.grand-wizard.test")),
        )

        self.assertEqual(bad_json.status.value, 400)
        self.assertEqual(json.loads(bad_json.body), {"error": "invalid json"})
        for response in (invalid_size, full_bytes_attempt, origin_body_attempt):
            self.assertEqual(response.status.value, 400)
            payload = json.loads(response.body)
            self.assertEqual(payload["error"], "invalid request")
            self.assertNotIn("Traceback", response.body.decode())
            self.assertNotIn(OWNER_TOKEN, response.body.decode())


    def test_ios_client_upload_job_advance_and_result_contract(self) -> None:
        upload_factory = upload_session_creator_factory(
            self.settings,
            id_generator=id_sequence("upload-session-ios"),
        )
        upload = route(
            "POST",
            "/uploads",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(upload_payload(filename="iphone clip.mov", content_type="video/quicktime")),
            upload_session_factory=upload_factory,
        )
        self.assertEqual(upload.status.value, 201)
        session = json.loads(upload.body)
        self.assertEqual(session["source_uri"], f"local://{session['upload']['storage_path']}")
        self.assertIn("method", session["upload"])
        self.assertIn("url", session["upload"])
        self.assertIn("headers", session["upload"])

        create = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(
                create_payload(
                    source_uri=session["source_uri"],
                    upload_session_id=session["upload_session_id"],
                    filename=session["filename"],
                    content_type=session["content_type"],
                    duration_ms=session["duration_ms"],
                    platform_ids=[],
                )
            ),
        )
        self.assertEqual(create.status.value, 201)
        created = json.loads(create.body)
        self.assertEqual(created["source"]["original_uri"], session["source_uri"])
        self.assertEqual(created["source"]["source_id"], "upload-session-ios")

        job = created
        while job["state"] != ClipJobState.DELIVERED.value:
            advanced = route(
                "POST",
                f"/jobs/{created['job_id']}/advance?account_id=default",
                self.pipeline_factory,
                AUTH_HEADERS,
                self.settings,
                body=json.dumps({"platform_ids": [], "platform_config_selection": "default"}),
            )
            self.assertEqual(advanced.status.value, 200)
            job = json.loads(advanced.body)

        result = route(
            "GET",
            f"/jobs/{created['job_id']}/result?owner_id=owner-browser&account_id=default",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
        )
        self.assertEqual(result.status.value, 200)
        payload = json.loads(result.body)
        self.assertEqual(payload["job"]["job_id"], created["job_id"])
        self.assertEqual(payload["delivery"]["clip_assets"][0]["download_url"], job["delivery"]["clip_assets"][0]["download_url"])
        self.assertEqual(payload["delivery"]["full_text_output"]["summary"], job["delivery"]["full_text_output"]["summary"])

    def test_unexpected_upload_session_failures_return_safe_payloads(self) -> None:
        unsafe_token = "owner-upload-session-secret"
        unsafe_upload_url = f"https://upload.test/raw.mp4?X-Goog-Signature={unsafe_token}"

        class BrokenUploadSessionCreator:
            def create_upload_session(self, request) -> object:
                raise RuntimeError(f"Traceback: signed upload URL leaked: {unsafe_upload_url}")

        response = route(
            "POST",
            "/uploads",
            self.pipeline_factory,
            {**AUTH_HEADERS, "Origin": "https://console.grand-wizard.test"},
            self.settings,
            body=json.dumps(upload_payload()),
            upload_session_factory=lambda: BrokenUploadSessionCreator(),
        )

        self.assertEqual(response.status.value, 500)
        self.assertEqual(json.loads(response.body), {"error": "upload session creation failed"})
        body_text = response.body.decode()
        self.assertNotIn("Traceback", body_text)
        self.assertNotIn(unsafe_upload_url, body_text)
        self.assertNotIn(unsafe_token, body_text)

    def test_missing_job_routes_return_404_without_identifier_or_internal_detail(self) -> None:
        missing_state = route("GET", "/jobs/job-does-not-exist", self.pipeline_factory, AUTH_HEADERS, self.settings)
        missing_delivery = route(
            "GET",
            "/jobs/job-does-not-exist/delivery",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
        )

        self.assertEqual(missing_state.status.value, 404)
        self.assertEqual(missing_delivery.status.value, 404)
        self.assertEqual(json.loads(missing_state.body), {"error": "not found"})
        self.assertNotIn("job-does-not-exist", missing_state.body.decode())
        self.assertNotIn("unknown clip job", missing_delivery.body.decode())

    def test_owner_auth_is_required_for_every_non_health_job_endpoint_when_configured(self) -> None:
        health = route("GET", "/health", self.pipeline_factory, settings=self.settings)
        upload = route("POST", "/uploads", self.pipeline_factory, settings=self.settings, body=json.dumps(upload_payload()))
        create = route("POST", "/jobs", self.pipeline_factory, settings=self.settings, body=json.dumps(create_payload()))
        state = route("GET", "/jobs/job-any", self.pipeline_factory, settings=self.settings)
        delivery = route("GET", "/jobs/job-any/delivery", self.pipeline_factory, settings=self.settings)
        advance = route("POST", "/jobs/job-any/advance", self.pipeline_factory, settings=self.settings)
        sample = route("POST", "/jobs/sample", self.pipeline_factory, settings=self.settings)

        self.assertEqual(health.status.value, 200)
        for response in (upload, create, state, delivery, advance, sample):
            self.assertEqual(response.status.value, 401)
            self.assertEqual(json.loads(response.body), {"error": "admin login required"})
            self.assertNotIn(OWNER_TOKEN, response.body.decode())

    def test_firebase_style_api_prefix_uses_same_create_get_delivery_routes(self) -> None:
        create = route(
            "POST",
            "/api/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(filename="firebase-path.mp4")),
        )
        job_id = json.loads(create.body)["job_id"]
        delivered = self.advance_to_delivered(job_id, prefix="/api")

        state = route("GET", f"/api/jobs/{job_id}?account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)
        delivery = route("GET", f"/api/jobs/{job_id}/delivery?account_id=default", self.pipeline_factory, AUTH_HEADERS, self.settings)

        self.assertEqual(create.status.value, 201)
        self.assertEqual(state.status.value, 200)
        self.assertEqual(delivery.status.value, 200)
        self.assertEqual(json.loads(state.body), delivered)
        self.assertEqual(json.loads(state.body)["source"]["filename"], "firebase-path.mp4")

    def test_auto_advance_route_runs_job_to_delivery_in_one_request(self) -> None:
        create = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload(platform_ids=["tiktok"], platform_config_selection="default")),
        )
        job_id = json.loads(create.body)["job_id"]

        response = route(
            "POST",
            f"/jobs/{job_id}/advance",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps({"account_id": "default", "platform_ids": ["tiktok"], "platform_config_selection": "default", "auto_advance": True}),
        )
        payload = json.loads(response.body)

        self.assertEqual(response.status.value, 200)
        self.assertEqual(payload["state"], ClipJobState.DELIVERED.value)
        self.assertEqual(payload["delivery"]["clip_assets"][0]["highlight_id"], "highlight-01")
        self.assertGreaterEqual(len(payload["stage_timings"]), 7)

    def test_advance_rejects_non_boolean_auto_advance(self) -> None:
        create = route(
            "POST",
            "/jobs",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps(create_payload()),
        )
        job_id = json.loads(create.body)["job_id"]

        response = route(
            "POST",
            f"/jobs/{job_id}/advance",
            self.pipeline_factory,
            AUTH_HEADERS,
            self.settings,
            body=json.dumps({"account_id": "default", "auto_advance": "yes"}),
        )

        self.assertEqual(response.status.value, 400)
        self.assertEqual(json.loads(response.body), {"error": "invalid request", "message": "auto_advance must be a boolean when provided"})

    def test_local_http_server_supports_caption_template_put_and_delete(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(pipeline_factory=self.pipeline_factory, settings=self.settings))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def request(
                method: str,
                path: str,
                payload: dict[str, object] | None = None,
                headers: dict[str, str] | None = None,
            ) -> tuple[int, dict[str, object]]:
                request_headers = dict(AUTH_HEADERS if headers is None else headers)
                body = None
                if payload is not None:
                    body = json.dumps(payload)
                    request_headers["Content-Type"] = "application/json"
                connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                connection.request(method, path, body=body, headers=request_headers)
                response = connection.getresponse()
                response_payload = json.loads(response.read())
                connection.close()
                return response.status, response_payload

            create_status, created = request(
                "POST",
                "/caption-templates",
                {
                    "owner_id": "owner-browser",
                    "display_name": "Local server hook",
                    "platform_label": "TikTok",
                    "display_label": "Hook caption",
                    "caption_style_prompt": "Write one local-server caption with a sharp hook.",
                },
            )
            template_id = str(created["template_id"])

            unauthenticated_update_status, unauthenticated_update = request(
                "PUT",
                f"/caption-templates/{template_id}",
                {
                    "owner_id": "owner-browser",
                    "display_name": "Should not update",
                    "platform_label": "TikTok",
                    "display_label": "Unauthorized caption",
                    "caption_style_prompt": "This must be rejected before template mutation.",
                },
                headers={},
            )
            update_status, updated = request(
                "PUT",
                f"/caption-templates/{template_id}",
                {
                    "owner_id": "owner-browser",
                    "display_name": "Local server explainer",
                    "platform_label": "LinkedIn clip",
                    "display_label": "Explainer caption",
                    "caption_style_prompt": "Write one local-server caption focused on the lesson.",
                },
            )
            unauthenticated_delete_status, unauthenticated_delete = request(
                "DELETE",
                f"/caption-templates/{template_id}",
                headers={},
            )
            delete_status, deleted = request("DELETE", f"/caption-templates/{template_id}")
            list_status, relisted = request("GET", "/caption-templates?owner_id=owner-browser&account_id=default")

            self.assertEqual(create_status, 201)
            assert_uuid4(self, template_id)
            self.assertEqual(created["owner_id"], "owner-browser")
            self.assertEqual(unauthenticated_update_status, 401)
            self.assertEqual(unauthenticated_update, {"error": "admin login required"})
            self.assertEqual(update_status, 200)
            self.assertEqual(updated["template_id"], template_id)
            self.assertEqual(updated["created_at"], created["created_at"])
            self.assertEqual(updated["display_name"], "Local server explainer")
            self.assertEqual(updated["platform_label"], "LinkedIn clip")
            self.assertEqual(updated["caption_style_prompt"], "Write one local-server caption focused on the lesson.")
            self.assertEqual(unauthenticated_delete_status, 401)
            self.assertEqual(unauthenticated_delete, {"error": "admin login required"})
            self.assertEqual(delete_status, 200)
            self.assertEqual(deleted, {"deleted": True})
            self.assertEqual(list_status, 200)
            self.assertEqual(relisted["templates"], [])
        finally:
            server.shutdown()
            server.server_close()

    def test_local_http_server_keeps_job_store_across_create_get_delivery_requests(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(settings=self.settings))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            create_connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            create_connection.request(
                "POST",
                "/jobs",
                body=json.dumps(create_payload(filename="server-persisted.mp4")),
                headers={**AUTH_HEADERS, "Content-Type": "application/json"},
            )
            create_response = create_connection.getresponse()
            created = json.loads(create_response.read())
            create_connection.close()

            delivered = {"state": None}
            while delivered["state"] != ClipJobState.DELIVERED.value:
                advance_connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                advance_connection.request(
                    "POST",
                    f"/jobs/{created['job_id']}/advance?account_id=default",
                    body=json.dumps({"account_id": "default", "platform_ids": ["tiktok"], "platform_config_selection": "default"}),
                    headers={**AUTH_HEADERS, "Content-Type": "application/json"},
                )
                advance_response = advance_connection.getresponse()
                delivered = json.loads(advance_response.read())
                advance_connection.close()
                self.assertEqual(advance_response.status, 200)

            state_connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            state_connection.request("GET", f"/jobs/{created['job_id']}?account_id=default", headers=AUTH_HEADERS)
            state_response = state_connection.getresponse()
            state_payload = json.loads(state_response.read())
            state_connection.close()

            delivery_connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            delivery_connection.request("GET", f"/jobs/{created['job_id']}/delivery?account_id=default", headers=AUTH_HEADERS)
            delivery_response = delivery_connection.getresponse()
            delivery_payload = json.loads(delivery_response.read())
            delivery_connection.close()

            self.assertEqual(create_response.status, 201)
            self.assertEqual(state_response.status, 200)
            self.assertEqual(delivery_response.status, 200)
            self.assertEqual(state_payload["source"]["filename"], "server-persisted.mp4")
            self.assertEqual(delivery_payload, delivered["delivery"])
        finally:
            server.shutdown()
            server.server_close()


class RuntimePipelineSelectionTests(unittest.TestCase):
    def test_production_runtime_requires_firebase_clients_instead_of_local_fallback(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "GRAND_WIZARD_ADMIN_EMAIL": "admin@example.com",
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
                "FIREBASE_STORAGE_BUCKET": "grand-wizard-test.appspot.com",
                "OPENAI_API_KEY": "test-openai-key",
            }
        )

        with self.assertRaises(RuntimeConfigurationError):
            build_runtime_pipeline(settings)

        response = route(
            "POST",
            "/jobs",
            headers=AUTH_HEADERS,
            settings=settings,
            body=json.dumps(create_payload()),
        )
        self.assertEqual(response.status.value, 503)
        self.assertEqual(json.loads(response.body)["error"], "runtime configuration error")
        self.assertNotIn("Traceback", response.body.decode())


    def test_openai_client_disables_sdk_retries_so_stage_timeouts_are_bounded(self) -> None:
        constructor_kwargs: dict[str, object] = {}

        class RecordingOpenAI:
            def __init__(self, **kwargs: object) -> None:
                constructor_kwargs.update(kwargs)

        with mock.patch.dict(sys.modules, {"openai": types.SimpleNamespace(OpenAI=RecordingOpenAI)}):
            client = _build_openai_client("api-key")

        self.assertIsInstance(client, RecordingOpenAI)
        self.assertEqual(constructor_kwargs["api_key"], "api-key")
        self.assertEqual(constructor_kwargs["max_retries"], 0)

    def test_production_runtime_validates_settings_before_invoking_firebase_factories(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "GRAND_WIZARD_ADMIN_EMAIL": "admin@example.com",
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
            }
        )
        factory_calls: list[str] = []

        def firestore_client_factory() -> object:
            factory_calls.append("firestore")
            raise AssertionError("Firestore factory should not run with invalid production settings")

        def storage_bucket_factory(bucket_name: str) -> object:
            factory_calls.append(f"storage:{bucket_name}")
            raise AssertionError("Storage factory should not run with invalid production settings")

        pipeline_factory = runtime_pipeline_factory(
            settings,
            firestore_client_factory=firestore_client_factory,
            storage_bucket_factory=storage_bucket_factory,
        )
        response = route(
            "POST",
            "/jobs",
            pipeline_factory,
            AUTH_HEADERS,
            settings,
            body=json.dumps(create_payload()),
        )

        self.assertEqual(response.status.value, 503)
        self.assertEqual(
            json.loads(response.body),
            {
                "error": "runtime configuration error",
                "message": "Firebase project and storage bucket must be configured in production",
            },
        )
        self.assertEqual(factory_calls, [])

    def test_production_runtime_wraps_firebase_client_construction_failures_safely(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "GRAND_WIZARD_ADMIN_EMAIL": "admin@example.com",
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
                "OPENAI_API_KEY": "test-openai-key",
                "FIREBASE_STORAGE_BUCKET": "grand-wizard-test.appspot.com",
            }
        )
        unsafe_secret = "firebase-service-account-secret"

        def firestore_client() -> object:
            return object()

        def storage_bucket(bucket_name: str) -> object:
            return RecordingBucket(bucket_name)

        def broken_firestore_client() -> object:
            raise RuntimeError(f"Traceback: credential {unsafe_secret} is unavailable")

        def broken_storage_bucket(bucket_name: str) -> object:
            raise RuntimeError(f"billing disabled for {unsafe_secret} at {bucket_name}")

        failure_modes = (
            ("firestore", broken_firestore_client, storage_bucket),
            ("storage", firestore_client, broken_storage_bucket),
        )
        routes = (
            ("POST", "/jobs", json.dumps(create_payload())),
            ("GET", "/jobs/job-firebase-unavailable", None),
            ("GET", "/jobs/job-firebase-unavailable/delivery", None),
        )

        for client_name, firestore_factory, storage_factory in failure_modes:
            for method, path, body in routes:
                with self.subTest(client=client_name, method=method, path=path):
                    pipeline_factory = runtime_pipeline_factory(
                        settings,
                        firestore_client_factory=firestore_factory,
                        storage_bucket_factory=storage_factory,
                    )
                    response = route(method, path, pipeline_factory, AUTH_HEADERS, settings, body=body)

                    self.assertEqual(response.status.value, 503)
                    self.assertEqual(
                        json.loads(response.body),
                        {
                            "error": "runtime configuration error",
                            "message": SAFE_FIREBASE_CONSTRUCTION_MESSAGE,
                        },
                    )
                    body_text = response.body.decode()
                    self.assertNotIn("Traceback", body_text)
                    self.assertNotIn(unsafe_secret, body_text)
                    self.assertNotIn("billing disabled", body_text)


    def test_production_runtime_factory_reuses_pipeline_after_first_build(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "GRAND_WIZARD_ADMIN_EMAIL": "admin@example.com",
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
                "OPENAI_API_KEY": "test-openai-key",
                "FIREBASE_STORAGE_BUCKET": "grand-wizard-test.appspot.com",
            }
        )
        built_pipeline = object()
        firestore_calls: list[str] = []
        storage_calls: list[str] = []

        def firestore_client() -> object:
            firestore_calls.append("firestore")
            return object()

        def storage_bucket(bucket_name: str) -> object:
            storage_calls.append(bucket_name)
            return RecordingBucket(bucket_name)

        with mock.patch("grand_wizard_backend.pipeline.build_runtime_pipeline", return_value=built_pipeline) as build:
            factory = runtime_pipeline_factory(
                settings,
                firestore_client_factory=firestore_client,
                storage_bucket_factory=storage_bucket,
            )

            self.assertIs(factory(), built_pipeline)
            self.assertIs(factory(), built_pipeline)

        self.assertEqual(firestore_calls, ["firestore"])
        self.assertEqual(storage_calls, ["grand-wizard-test.appspot.com"])
        build.assert_called_once()
    def test_production_runtime_can_run_real_component_graph_with_injected_fakes(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "GRAND_WIZARD_ADMIN_EMAIL": "admin@example.com",
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
                "FIREBASE_STORAGE_BUCKET": "grand-wizard-test.appspot.com",
                "OPENAI_API_KEY": "test-openai-key",
                "OPENAI_TEXT_MODEL": "gpt-test-text",
            }
        )
        firestore_client = RecordingFirestoreClient()
        bucket = RecordingBucket("grand-wizard-test.appspot.com")
        source_path = "uploads/owner-browser/default/session/raw-gameplay.mp4"
        bucket.blobs[source_path] = RecordingBlob(source_path, data=b"source-video")
        openai_client = RecordingProductionOpenAIClient()
        pipeline = build_runtime_pipeline(
            settings,
            firestore_client=firestore_client,
            storage_bucket=bucket,
            openai_client=openai_client,
            ffmpeg_executable="ffmpeg-test",
            ffmpeg_runner=recording_ffmpeg_runner,
            ffmpeg_probe_runner=recording_ffmpeg_probe_runner,
        )

        job = pipeline.run(
            build_local_create_request(
                filename="raw-gameplay.mp4",
                source_uri=f"gs://grand-wizard-test.appspot.com/{source_path}",
                duration_ms=35_000,
                platform_ids=["tiktok"],
            )
        )
        loaded = pipeline.job_store.get(ClipJobId(job.job_id.value))

        self.assertEqual(loaded, job)
        self.assertEqual(job.state, ClipJobState.DELIVERED)
        self.assertEqual(job.highlights[0].source_range, job.rendered_clips[0].source_range)
        self.assertIsNone(job.rendered_clips[0].narration_asset_id)
        self.assertEqual(job.rendered_clips[0].audio_codec, "source")
        self.assertIn(job.job_id.value, firestore_client.documents)
        self.assertEqual(openai_client.speech_requests, [])
        self.assertGreaterEqual(len(bucket.blobs), 3)
        self.assertTrue(all(name.startswith(("grand-wizard/", "uploads/")) for name in bucket.blobs))
        self.assertIsNotNone(job.full_text_output)
        self.assertTrue(job.full_text_output.download_url.startswith("https://firebasestorage.googleapis.com/"))
        self.assertIn("grand-wizard%2F", job.full_text_output.download_url)
        self.assertNotIn("gs://", job.full_text_output.download_url)
        self.assertEqual(job.delivery.full_text_output.download_url, job.full_text_output.download_url)

        result_response = route(
            "GET",
            f"/jobs/{job.job_id.value}/result?owner_id=owner-browser&account_id=default",
            lambda: pipeline,
            AUTH_HEADERS,
            settings,
        )
        result_payload = json.loads(result_response.body)
        source_video = result_payload["source_video"]
        self.assertEqual(result_response.status.value, 200)
        self.assertTrue(source_video["download_url"].startswith("https://firebasestorage.googleapis.com/"))
        self.assertIn("uploads%2Fowner-browser%2Fdefault%2Fsession%2Fraw-gameplay.mp4", source_video["download_url"])
        self.assertIsNone(source_video["unavailable_reason"])
        self.assertEqual(result_payload["delivery"]["full_text_output"]["download_url"], job.full_text_output.download_url)
        self.assertEqual(result_payload["job"]["full_text_output"]["download_url"], job.full_text_output.download_url)

    def test_production_upload_session_uses_firebase_storage_resumable_boundary(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "GRAND_WIZARD_ADMIN_EMAIL": "admin@example.com",
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
                "FIREBASE_STORAGE_BUCKET": "grand-wizard-test.appspot.com",
            }
        )
        bucket = RecordingBucket("grand-wizard-test.appspot.com")
        upload_factory = upload_session_creator_factory(
            settings,
            storage_bucket_factory=lambda bucket_name: bucket,
            id_generator=id_sequence("firebase-upload-001", "firebase-upload-002"),
        )

        response = route(
            "POST",
            "/api/uploads",
            headers={**AUTH_HEADERS, "Origin": "https://console.grand-wizard.test"},
            settings=settings,
            body=json.dumps(upload_payload(filename="../../Final Match.MOV", content_type="video/quicktime")),
            upload_session_factory=upload_factory,
        )
        second_response = route(
            "POST",
            "/api/uploads",
            headers={**AUTH_HEADERS, "Origin": "https://console.grand-wizard.test"},
            settings=settings,
            body=json.dumps(upload_payload(filename="../../Final Match.MOV", content_type="video/quicktime")),
            upload_session_factory=upload_factory,
        )
        session = json.loads(response.body)
        storage_path = session["upload"]["storage_path"]
        blob = bucket.blobs[storage_path]

        self.assertEqual(response.status.value, 201)
        self.assertEqual(session["upload_session_id"], "firebase-upload-001")
        self.assertEqual(session["filename"], "Final-Match.MOV")
        self.assertEqual(storage_path, "uploads/owner-browser/default/firebase-upload-001/Final-Match.MOV")
        self.assertNotIn("..", storage_path)
        self.assertEqual(session["source_uri"], f"gs://grand-wizard-test.appspot.com/{storage_path}")
        self.assertEqual(session["upload"]["mode"], "firebase-resumable")
        self.assertEqual(session["upload"]["method"], "PUT")
        self.assertEqual(session["upload"]["url"], f"https://upload.test/{storage_path}")
        self.assertEqual(session["upload"]["headers"], {"Content-Type": "video/quicktime"})
        self.assertNotIn("origin", session)
        self.assertEqual(
            blob.resumable_sessions,
            [{"content_type": "video/quicktime", "size": 524_288_000, "origin": "https://console.grand-wizard.test"}],
        )
        self.assertEqual(blob.data, b"")
        second_session = json.loads(second_response.body)
        second_storage_path = second_session["upload"]["storage_path"]
        self.assertEqual(second_response.status.value, 201)
        self.assertEqual(second_session["upload_session_id"], "firebase-upload-002")
        self.assertEqual(second_storage_path, "uploads/owner-browser/default/firebase-upload-002/Final-Match.MOV")
        self.assertNotEqual(second_storage_path, storage_path)
        self.assertNotEqual(second_session["source_uri"], session["source_uri"])
        self.assertEqual(second_session["source_uri"], f"gs://grand-wizard-test.appspot.com/{second_storage_path}")
        self.assertEqual(second_session["upload"]["url"], f"https://upload.test/{second_storage_path}")

    def test_production_upload_session_omits_origin_when_header_is_missing_or_malformed(self) -> None:
        settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "GRAND_WIZARD_ADMIN_EMAIL": "admin@example.com",
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
                "FIREBASE_STORAGE_BUCKET": "grand-wizard-test.appspot.com",
            }
        )
        header_cases = (
            AUTH_HEADERS,
            {**AUTH_HEADERS, "Origin": "null"},
            {**AUTH_HEADERS, "Origin": "https://console.grand-wizard.test/uploads?token=owner-secret"},
            {**AUTH_HEADERS, "Origin": "https://console.grand-wizard.test:bad-port"},
            {**AUTH_HEADERS, "Origin": "https://owner:secret@console.grand-wizard.test"},
        )

        for headers in header_cases:
            with self.subTest(origin=headers.get("Origin", "missing")):
                bucket = RecordingBucket("grand-wizard-test.appspot.com")
                upload_factory = upload_session_creator_factory(
                    settings,
                    storage_bucket_factory=lambda bucket_name: bucket,
                    id_generator=id_sequence("firebase-origin-test"),
                )

                response = route(
                    "POST",
                    "/api/uploads",
                    headers=headers,
                    settings=settings,
                    body=json.dumps(upload_payload(filename="browser.mov", content_type="video/quicktime")),
                    upload_session_factory=upload_factory,
                )
                session = json.loads(response.body)
                storage_path = session["upload"]["storage_path"]
                blob = bucket.blobs[storage_path]

                self.assertEqual(response.status.value, 201)
                self.assertEqual(blob.resumable_sessions, [{"content_type": "video/quicktime", "size": 524_288_000, "origin": None}])
                body_text = response.body.decode()
                bad_origin = headers.get("Origin")
                if bad_origin:
                    self.assertNotIn(bad_origin, body_text)
                self.assertNotIn("owner-secret", body_text)
                self.assertNotIn("owner:secret", body_text)

    def test_production_upload_session_configuration_failures_are_safe_503s(self) -> None:
        missing_bucket_settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "GRAND_WIZARD_ADMIN_EMAIL": "admin@example.com",
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
            }
        )
        factory_calls: list[str] = []

        def storage_bucket_factory(bucket_name: str) -> object:
            factory_calls.append(bucket_name)
            raise AssertionError("Storage factory should not run with invalid production settings")

        response = route(
            "POST",
            "/uploads",
            headers=AUTH_HEADERS,
            settings=missing_bucket_settings,
            body=json.dumps(upload_payload()),
            upload_session_factory=upload_session_creator_factory(
                missing_bucket_settings,
                storage_bucket_factory=storage_bucket_factory,
            ),
        )

        self.assertEqual(response.status.value, 503)
        self.assertEqual(
            json.loads(response.body),
            {
                "error": "runtime configuration error",
                "message": "Firebase project and storage bucket must be configured in production",
            },
        )
        self.assertEqual(factory_calls, [])

        unsafe_secret = "firebase-service-account-secret"

        def broken_storage_bucket(bucket_name: str) -> object:
            raise RuntimeError(f"Traceback: credential {unsafe_secret} failed for {bucket_name}")

        configured_settings = RuntimeSettings.from_env(
            {
                "GRAND_WIZARD_ENV": "production",
                "GRAND_WIZARD_OWNER_TOKEN": OWNER_TOKEN,
                "GRAND_WIZARD_ADMIN_EMAIL": "admin@example.com",
                "FIREBASE_PROJECT_ID": "grand-wizard-test",
                "FIREBASE_STORAGE_BUCKET": "grand-wizard-test.appspot.com",
            }
        )
        broken = route(
            "POST",
            "/uploads",
            headers=AUTH_HEADERS,
            settings=configured_settings,
            body=json.dumps(upload_payload()),
            upload_session_factory=upload_session_creator_factory(
                configured_settings,
                storage_bucket_factory=broken_storage_bucket,
            ),
        )

        self.assertEqual(broken.status.value, 503)
        self.assertEqual(
            json.loads(broken.body),
            {
                "error": "runtime configuration error",
                "message": SAFE_FIREBASE_CONSTRUCTION_MESSAGE,
            },
        )
        self.assertNotIn("Traceback", broken.body.decode())
        self.assertNotIn(unsafe_secret, broken.body.decode())


def build_local_create_request(**overrides: object):
    from grand_wizard_backend.ports import ClipJobCreateRequest

    payload = create_payload(**overrides)
    return ClipJobCreateRequest(
        owner_id=str(payload["owner_id"]),
        source_uri=str(payload["source_uri"]),
        filename=str(payload["filename"]),
        duration_ms=int(payload["duration_ms"]),
        content_type=str(payload["content_type"]),
        platform_ids=tuple(PlatformId(str(item)) for item in payload.get("platform_ids", ())),
    )


class RecordingFirestoreClient:
    def __init__(self) -> None:
        self.documents: dict[str, dict] = {}

    def collection(self, name: str):
        if name != "clip_jobs":
            raise AssertionError(name)
        return RecordingCollection(self.documents)


class RecordingCollection:
    def __init__(self, documents: dict[str, dict]) -> None:
        self.documents = documents

    def document(self, document_id: str):
        return RecordingDocument(self.documents, document_id)

    def where(self, field: str, operator: str, value: object):
        return RecordingQuery(self.documents, ((field, operator, value),))


class RecordingQuery:
    def __init__(self, documents: dict[str, dict], filters: tuple[tuple[str, str, object], ...]) -> None:
        self.documents = documents
        self.filters = filters

    def where(self, field: str, operator: str, value: object):
        return RecordingQuery(self.documents, (*self.filters, (field, operator, value)))

    def stream(self):
        snapshots = []
        for payload in self.documents.values():
            if all(operator == "==" and payload.get(field) == value for field, operator, value in self.filters):
                snapshots.append(RecordingSnapshot(payload))
        return tuple(snapshots)


class RecordingDocument:
    def __init__(self, documents: dict[str, dict], document_id: str) -> None:
        self.documents = documents
        self.document_id = document_id

    def set(self, payload: dict) -> None:
        self.documents[self.document_id] = payload

    def get(self):
        return RecordingSnapshot(self.documents.get(self.document_id))


class RecordingSnapshot:
    def __init__(self, payload: dict | None) -> None:
        self._payload = payload

    def to_dict(self):
        return self._payload


class RecordingBucket:
    def __init__(self, name: str) -> None:
        self.name = name
        self.blobs: dict[str, RecordingBlob] = {}

    def blob(self, name: str):
        blob = self.blobs.get(name)
        if blob is None:
            blob = RecordingBlob(name)
            self.blobs[name] = blob
        return blob


class RecordingBlob:
    def __init__(self, name: str, data: bytes = b"") -> None:
        self.name = name
        self.content_type = ""
        self.data = data
        self.metadata: dict[str, str] | None = None
        self.patch_count = 0
        self.resumable_sessions: list[dict[str, object]] = []

    def create_resumable_upload_session(
        self,
        content_type: str,
        size: int | None = None,
        origin: str | None = None,
    ) -> str:
        self.resumable_sessions.append({"content_type": content_type, "size": size, "origin": origin})
        return f"https://upload.test/{self.name}"

    def upload_from_file(self, file_obj, content_type: str, rewind: bool) -> None:
        if rewind:
            file_obj.seek(0)
        self.content_type = content_type
        self.data = file_obj.read()

    def exists(self) -> bool:
        return bool(self.data)

    def reload(self) -> None:
        return None

    def patch(self) -> None:
        self.patch_count += 1

    def download_to_filename(self, filename: str) -> None:
        with open(filename, "wb") as file_obj:
            file_obj.write(self.data)


class RecordingProductionOpenAIClient:
    def __init__(self) -> None:
        self.transcription_requests: list[dict] = []
        self.response_requests: list[dict] = []
        self.speech_requests: list[dict] = []
        self.audio = RecordingProductionAudio(self)
        self.responses = RecordingProductionResponses(self)


class RecordingProductionAudio:
    def __init__(self, client: RecordingProductionOpenAIClient) -> None:
        self.transcriptions = RecordingProductionTranscriptions(client)
        self.speech = RecordingProductionSpeech(client)


class RecordingProductionTranscriptions:
    def __init__(self, client: RecordingProductionOpenAIClient) -> None:
        self._client = client

    def create(self, **kwargs):
        self._client.transcription_requests.append(kwargs)
        return {"segments": [{"start": 2.0, "end": 4.0, "text": "Water deeply so moisture reaches roots.", "avg_logprob": -0.1}]}


class RecordingProductionSpeech:
    def __init__(self, client: RecordingProductionOpenAIClient) -> None:
        self._client = client

    def create(self, **kwargs):
        self._client.speech_requests.append(kwargs)
        return RecordingProductionSpeechResponse()


class RecordingProductionSpeechResponse:
    def read(self) -> bytes:
        return b"speech-bytes"


class RecordingProductionResponses:
    def __init__(self, client: RecordingProductionOpenAIClient) -> None:
        self._client = client

    def create(self, **kwargs):
        self._client.response_requests.append(kwargs)
        schema_name = kwargs["text"]["format"]["name"]
        if schema_name == "grand_wizard_highlight_selection":
            return {
                "output_text": json.dumps(
                    {
                        "highlights": [
                            {
                                "id": "highlight-01",
                                "start_ms": 2_000,
                                "end_ms": 4_000,
                                "title": "Water deeply",
                                "reason": "The instruction explains how to reach the roots.",
                            }
                        ]
                    }
                )
            }
        if schema_name == "grand_wizard_highlight_review":
            return {"output_text": json.dumps({"reviews": {"candidate_1": {
                "keep": True,
                "self_contained": True,
                "complete_payoff": True,
                "clear_opening": True,
                "useful_or_engaging": True,
                "main_point": "How watering reaches the roots.",
                "payoff_cue_ids": [1],
                "support_cue_ids": [1],
                "reason": "The watering instruction includes its mechanism.",
            }}})}
        return {
            "output_text": json.dumps(
                {
                    "full_transcript_summary": "Water deeply to get moisture to the roots.",
                    "highlights": [
                        {
                            "id": "highlight-01",
                            "platforms": {
                                "tiktok": {
                                    "headline": "Water deeply",
                                    "caption": "Deep watering gets moisture to the roots.",
                                    "tags": ["#GrandWizard"],
                                }
                            },
                        }
                    ],
                }
            )
        }


def recording_ffmpeg_runner(args: tuple[str, ...]) -> None:
    with open(args[-1], "wb") as file_obj:
        file_obj.write(f"ffmpeg:{' '.join(args)}".encode())


def recording_ffmpeg_probe_runner(args: tuple[str, ...]) -> str:
    stream_specifier = args[args.index("-map") + 1]
    if stream_specifier not in ("0:v:0", "0:a:0"):
        raise AssertionError(f"unexpected stream probe {stream_specifier}")
    return (
        "#format: frame checksums\n"
        "#version: 2\n"
        "#hash: SHA256\n"
        "#tb 0: 1/1000\n"
        "#stream#, dts,        pts, duration,     size, hash\n"
        "0,          0,          0,     2000,     1, abc\n"
    )


if __name__ == "__main__":
    unittest.main()
