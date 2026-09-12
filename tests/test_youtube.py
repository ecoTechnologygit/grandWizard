from __future__ import annotations

import copy
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import unquote, urlsplit

from grand_wizard_backend.adapters import FirebaseStorageMediaSourceLoader
from grand_wizard_backend.domain import ClipJobId, MediaSource, MediaSourceId
from grand_wizard_backend.ports import MediaSourceLoadRequest
from grand_wizard_backend.settings import RuntimeSettings
from grand_wizard_backend.youtube import (
    MAX_VIDEO_SECONDS,
    YouTubeImportError,
    YouTubeSourceImporter,
    _download_in_worker,
    _probe_download,
    normalize_youtube_url,
    youtube_importer_factory,
)


VIDEO_ID = "dQw4w9WgXcQ"
WATCH_URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"


class YouTubeURLTests(unittest.TestCase):
    def test_individual_video_forms_discard_playlist_and_tracking(self) -> None:
        urls = (
            f"http://youtube.com:80/watch?v={VIDEO_ID}&list=playlist&t=10#fragment",
            f"https://youtu.be/{VIDEO_ID}?si=tracking",
            f"https://m.youtube.com/shorts/{VIDEO_ID}",
            f"https://www.youtube.com/embed/{VIDEO_ID}?start=1",
            f"https://www.youtube.com/live/{VIDEO_ID}",
        )
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(normalize_youtube_url(url), WATCH_URL)

    def test_malformed_or_ambiguous_links_never_start_download(self) -> None:
        urls = (
            f"https://youtube.com.evil.test/watch?v={VIDEO_ID}",
            f"https://evil.test/youtube.com/watch?v={VIDEO_ID}",
            f"https://user:password@youtube.com/watch?v={VIDEO_ID}",
            f"https://youtube.com:444/watch?v={VIDEO_ID}",
            f"https://youtube.com:/watch?v={VIDEO_ID}",
            f"https://youtube.com/watch?v={VIDEO_ID}&v=aaaaaaaaaaa",
            "https://youtube.com/playlist?list=playlist",
            "https://youtube.com/@channel",
            "https://youtube.com/watch?v=too-short",
            f"https://youtube.com/embed/{VIDEO_ID}/extra",
            f"https://youtube.com//embed/{VIDEO_ID}",
            f"https://you\ntube.com/watch?v={VIDEO_ID}",
            f"https://youtube.com\\@evil.test/watch?v={VIDEO_ID}",
            f"file://youtube.com/watch?v={VIDEO_ID}",
            f"//youtube.com/watch?v={VIDEO_ID}",
        )
        importer = YouTubeSourceImporter(RuntimeSettings())
        with mock.patch("grand_wizard_backend.youtube._run_download") as download:
            for url in urls:
                with self.subTest(url=url), self.assertRaises(ValueError):
                    importer.import_video(owner_id="owner", account_id="account", source_url=url)
            download.assert_not_called()


class YouTubePersistenceTests(unittest.TestCase):
    @staticmethod
    def download_fixture(source_url: str, scratch: Path, proxy_url: str) -> dict[str, object]:
        (scratch / "source.mp4").write_bytes(b"downloaded media fixture")
        return {"download_filename": "source.mp4", "duration_ms": 1234}

    def test_local_source_survives_scratch_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            importer = youtube_importer_factory(RuntimeSettings(runtime_temp_dir=root))()
            with mock.patch("grand_wizard_backend.youtube._run_download", side_effect=self.download_fixture):
                session = importer.import_video(owner_id="owner", account_id="account", source_url=WATCH_URL)
            path = Path(unquote(urlsplit(session["source_uri"]).path))
            self.assertEqual(path.read_bytes(), b"downloaded media fixture")
            self.assertEqual(session["duration_ms"], 1234)
            self.assertEqual(session["byte_size"], path.stat().st_size)
            self.assertEqual(list(Path(root).glob("youtube-import-*")), [])
            self.assertNotIn("upload", session)

    def test_production_source_is_readable_by_existing_owner_account_loader(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            bucket = mock.Mock(name="storage-bucket")
            bucket.name = "configured.appspot.com"
            blob = mock.Mock()
            blob.generation = "1"
            stored: list[bytes] = []

            def upload(media, **kwargs):
                stored.append(media.read())

            blob.upload_from_file.side_effect = upload
            blob.download_to_filename.side_effect = lambda path: Path(path).write_bytes(stored[0])
            bucket.blob.return_value = blob
            settings = RuntimeSettings(grand_wizard_env="production", admin_firebase_uid="admin",
                                       firebase_project_id="configured", firebase_storage_bucket=bucket.name,
                                       runtime_temp_dir=root)
            importer = youtube_importer_factory(settings, storage_bucket_factory=lambda name: bucket)()
            with mock.patch("grand_wizard_backend.youtube._run_download", side_effect=self.download_fixture):
                session = importer.import_video(owner_id="Owner / A", account_id="Account / B", source_url=WATCH_URL)
            self.assertTrue(session["source_uri"].startswith("gs://configured.appspot.com/uploads/owner-a/account-b/"))
            source = MediaSource(source_id=MediaSourceId(session["upload_session_id"]),
                                 original_uri=session["source_uri"], filename=session["filename"],
                                 duration_ms=session["duration_ms"], content_type=session["content_type"])
            loader = FirebaseStorageMediaSourceLoader(bucket, bucket.name, root)
            loaded = loader.load_source(MediaSourceLoadRequest(job_id=ClipJobId("job-youtube"),
                                        owner_id="Owner / A", account_id="Account / B", source=source))
            self.assertEqual(Path(loaded.local_path).read_bytes(), b"downloaded media fixture")
            with self.assertRaises(ValueError):
                loader.load_source(MediaSourceLoadRequest(job_id=ClipJobId("job-other"),
                                   owner_id="Owner / A", account_id="another-account", source=source))
            self.assertEqual(list(Path(root).glob("youtube-import-*")), [])

    def test_failure_cleans_partial_download_without_exposing_extractor_details(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            def fail(source_url, scratch, proxy_url):
                (scratch / "source.mp4.part").write_bytes(b"partial media")
                raise RuntimeError("secret extractor URL and token")

            importer = YouTubeSourceImporter(RuntimeSettings(runtime_temp_dir=root))
            with mock.patch("grand_wizard_backend.youtube._run_download", side_effect=fail):
                with self.assertRaises(YouTubeImportError) as caught:
                    importer.import_video(owner_id="owner", account_id="account", source_url=WATCH_URL)
            self.assertNotIn("secret", str(caught.exception))
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_failed_storage_upload_never_returns_source_and_removes_scratch(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            bucket = mock.Mock()
            bucket.name = "configured.appspot.com"
            bucket.blob.return_value.upload_from_file.side_effect = RuntimeError("private storage diagnostic")
            settings = RuntimeSettings(grand_wizard_env="production", firebase_storage_bucket=bucket.name,
                                       runtime_temp_dir=root)
            importer = YouTubeSourceImporter(settings, storage_bucket=bucket)
            with mock.patch("grand_wizard_backend.youtube._run_download", side_effect=self.download_fixture):
                with self.assertRaises(YouTubeImportError) as caught:
                    importer.import_video(owner_id="owner", account_id="account", source_url=WATCH_URL)
            self.assertNotIn("private", str(caught.exception))
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_mismatched_bucket_is_rejected_before_download(self) -> None:
        bucket = mock.Mock()
        bucket.name = "wrong.appspot.com"
        settings = RuntimeSettings(grand_wizard_env="production", firebase_storage_bucket="configured.appspot.com")
        with mock.patch("grand_wizard_backend.youtube._run_download") as download:
            with self.assertRaises(YouTubeImportError):
                YouTubeSourceImporter(settings, storage_bucket=bucket).import_video(
                    owner_id="owner", account_id="account", source_url=WATCH_URL)
            download.assert_not_called()


class YouTubeDownloaderTests(unittest.TestCase):
    @staticmethod
    def video_info() -> dict[str, object]:
        return {"id": VIDEO_ID, "title": "fixture", "duration": 1.0, "live_status": "not_live",
                "availability": "public", "formats": [
                    {"format_id": "video", "url": "https://media.invalid/video", "ext": "mp4",
                     "protocol": "https", "vcodec": "avc1.64001f", "acodec": "none", "height": 64},
                    {"format_id": "audio", "url": "https://media.invalid/audio", "ext": "m4a",
                     "protocol": "https", "vcodec": "none", "acodec": "mp4a.40.2"},
                ]}

    def test_restricted_nonfinite_or_overlong_metadata_never_downloads_media(self) -> None:
        from yt_dlp import YoutubeDL

        changes = ({"duration": float("nan")}, {"duration": float("inf")}, {"duration": -1},
                   {"duration": MAX_VIDEO_SECONDS + 1}, {"live_status": "is_live"},
                   {"live_status": "is_upcoming"}, {"live_status": "post_live"}, {"has_drm": True},
                   {"age_limit": 18}, {"availability": "needs_auth"}, {"_type": "playlist"})
        with tempfile.TemporaryDirectory() as root:
            for change in changes:
                with self.subTest(change=change):
                    info = self.video_info() | change
                    with mock.patch.object(YoutubeDL, "extract_info", return_value=info), \
                         mock.patch.object(YoutubeDL, "process_ie_result") as download:
                        with self.assertRaises(YouTubeImportError):
                            _download_in_worker(WATCH_URL, Path(root), "")
                        download.assert_not_called()

    def test_split_streams_merge_with_bundled_ffmpeg_without_ffprobe(self) -> None:
        import imageio_ffmpeg
        from yt_dlp import YoutubeDL

        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            binary_dir = root_path / "bin"
            binary_dir.mkdir()
            ffmpeg = binary_dir / "ffmpeg"
            ffmpeg.symlink_to(imageio_ffmpeg.get_ffmpeg_exe())
            video = root_path / "video.mp4"
            audio = root_path / "audio.m4a"
            subprocess.run(
                [str(ffmpeg), "-nostdin", "-y", "-f", "lavfi", "-i", "color=s=64x64:r=10:d=1",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-map", "0:v", "-c:v", "libx264",
                 "-pix_fmt", "yuv420p", str(video), "-map", "1:a", "-c:a", "aac", str(audio)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30,
            )
            scratch = root_path / "scratch"
            scratch.mkdir()

            def download(filename, info, **kwargs):
                shutil.copyfile(video if info["format_id"] == "video" else audio, filename)
                return True, True

            with mock.patch.object(YoutubeDL, "extract_info", return_value=copy.deepcopy(self.video_info())), \
                 mock.patch.object(YoutubeDL, "dl", side_effect=download), \
                 mock.patch.object(imageio_ffmpeg, "get_ffmpeg_exe", return_value=str(ffmpeg)):
                result = _download_in_worker(WATCH_URL, scratch, "")
            merged = scratch / result["download_filename"]
            self.assertEqual(merged.suffix, ".mp4")
            self.assertAlmostEqual(result["duration_ms"], 1000, delta=100)
            self.assertAlmostEqual(_probe_download(merged, str(ffmpeg)), 1000, delta=100)
            with self.assertRaises(YouTubeImportError):
                _probe_download(video, str(ffmpeg))
            with self.assertRaises(YouTubeImportError):
                _probe_download(audio, str(ffmpeg))

    def test_skipped_download_cannot_return_a_plausible_source(self) -> None:
        from yt_dlp import YoutubeDL

        with tempfile.TemporaryDirectory() as root:
            scratch = Path(root)
            (scratch / "source.mp4").write_bytes(b"incomplete media")
            with mock.patch.object(YoutubeDL, "extract_info", return_value=self.video_info()), \
                 mock.patch.object(YoutubeDL, "process_ie_result", return_value=self.video_info()):
                with self.assertRaises(YouTubeImportError):
                    _download_in_worker(WATCH_URL, scratch, "")

    def test_explicit_proxy_ignores_environment_bypass_and_never_falls_back_to_direct(self) -> None:
        import imageio_ffmpeg
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError

        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            fixture = root_path / "fixture.mp4"
            subprocess.run(
                [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-y",
                 "-f", "lavfi", "-i", "color=s=64x64:r=10:d=1",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(fixture)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30,
            )
            media = fixture.read_bytes()
            origin_requests: list[str] = []
            proxy_requests: list[str] = []

            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    if self.path.startswith("http://"):
                        proxy_requests.append(self.path)
                        self.send_error(403)
                        return
                    origin_requests.append(self.path)
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Length", str(len(media)))
                    self.end_headers()
                    self.wfile.write(media)

                def log_message(self, *args):
                    pass

            with HTTPServer(("127.0.0.1", 0), Handler) as server:
                thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
                thread.start()
                try:
                    proxy_url = f"http://127.0.0.1:{server.server_port}"
                    media_url = f"{proxy_url}/fixture.mp4"
                    info = {"id": VIDEO_ID, "title": "fixture", "duration": 1.0,
                            "url": media_url, "ext": "mp4", "protocol": "http",
                            "vcodec": "avc1.64001f", "acodec": "mp4a.40.2", "height": 64}
                    environment = {key: proxy_url for key in
                                   ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")}
                    direct = root_path / "direct"
                    direct.mkdir()
                    with mock.patch.dict(os.environ, environment | {"NO_PROXY": "", "no_proxy": ""}), \
                         mock.patch.object(YoutubeDL, "extract_info", return_value=copy.deepcopy(info)):
                        result = _download_in_worker(WATCH_URL, direct, "")
                    self.assertEqual((direct / result["download_filename"]).read_bytes(), media)
                    self.assertEqual(origin_requests, ["/fixture.mp4"])
                    self.assertEqual(proxy_requests, [])

                    proxied = root_path / "proxied"
                    proxied.mkdir()
                    with mock.patch.dict(os.environ, environment | {"NO_PROXY": "*", "no_proxy": "*"}), \
                         mock.patch.object(YoutubeDL, "extract_info", return_value=copy.deepcopy(info)):
                        with self.assertRaises(DownloadError):
                            _download_in_worker(WATCH_URL, proxied, proxy_url)
                    self.assertIn(media_url, proxy_requests)
                    self.assertEqual(origin_requests, ["/fixture.mp4"])
                finally:
                    server.shutdown()
                    thread.join(timeout=5)
