from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from .adapters import raw_video_upload_path, safe_filename
from .identifiers import generated_id
from .ports import RawVideoUploadSessionRequest
from .settings import RuntimeSettings


MAX_VIDEO_SECONDS = 4 * 60 * 60
MAX_VIDEO_BYTES = 2 * 1024 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 900
_URL_ERROR = "Enter a valid YouTube video URL, not a playlist or channel."
_IMPORT_ERROR = "This YouTube video could not be imported. It must be available without sign-in, non-live, and contain audio and video."
_LIMIT_ERROR = "YouTube imports are limited to 4 hours and 2 GiB of media."
_RUNTIME_ERROR = "YouTube importing is not available in this runtime."
_CONTENT_TYPES = {".mp4": "video/mp4", ".webm": "video/webm", ".mkv": "video/x-matroska"}
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")
_PROXY_ENV = "GRAND_WIZARD_YOUTUBE_PROXY_URL"


class YouTubeImportError(RuntimeError):
    """An import failure whose message is safe to return to the caller."""


class _ImportLimitError(YouTubeImportError):
    def __init__(self) -> None:
        super().__init__(_LIMIT_ERROR)


def normalize_youtube_url(value: str) -> str:
    if not isinstance(value, str) or len(value) > 4096:
        raise ValueError(_URL_ERROR)
    value = value.strip(" ")
    if not value or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value) or "\\" in value:
        raise ValueError(_URL_ERROR)
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or parsed.username is not None or parsed.password is not None:
            raise ValueError(_URL_ERROR)
        if parsed.port not in (None, 443 if parsed.scheme == "https" else 80):
            raise ValueError(_URL_ERROR)
        if parsed.netloc.endswith(":") or "//" in parsed.path:
            raise ValueError(_URL_ERROR)
        host = parsed.hostname
        query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=100)
        parts = parsed.path.strip("/").split("/")
        if host in ("youtu.be", "www.youtu.be") and len(parts) == 1:
            video_id = parts[0]
        elif host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
            if parsed.path == "/watch" and len(query.get("v", [])) == 1:
                video_id = query["v"][0]
            elif len(parts) == 2 and parts[0] in ("shorts", "embed", "live"):
                video_id = parts[1]
            else:
                raise ValueError(_URL_ERROR)
        else:
            raise ValueError(_URL_ERROR)
        if not _VIDEO_ID.fullmatch(video_id):
            raise ValueError(_URL_ERROR)
    except (ValueError, UnicodeError):
        raise ValueError(_URL_ERROR) from None
    return f"https://www.youtube.com/watch?v={video_id}"


def _positive_number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise YouTubeImportError(_IMPORT_ERROR)
    return float(value)


def _validate_video_info(info: Any, video_id: str) -> float:
    if not isinstance(info, dict) or info.get("_type", "video") != "video" or info.get("id") != video_id:
        raise YouTubeImportError(_IMPORT_ERROR)
    if (info.get("is_live") or info.get("live_status") not in (None, "not_live", "was_live")
            or info.get("has_drm") or info.get("availability") not in (None, "public", "unlisted")
            or info.get("age_limit", 0) not in (None, 0)):
        raise YouTubeImportError(_IMPORT_ERROR)
    duration = _positive_number(info.get("duration"))
    if duration > MAX_VIDEO_SECONDS:
        raise _ImportLimitError()
    formats = info.get("requested_formats") or [info]
    if any(item.get("has_drm") for item in formats):
        raise YouTubeImportError(_IMPORT_ERROR)
    known_size = sum(_positive_number(size) for item in formats
                     if (size := item.get("filesize") or item.get("filesize_approx")) is not None)
    if known_size > MAX_VIDEO_BYTES:
        raise _ImportLimitError()
    return duration


def _probe_download(path: Path, ffmpeg: str) -> int:
    # imageio bundles ffmpeg, not ffprobe. Explicit stream maps also reject silent
    # videos and audio-only files; decoding the first sample rejects invalid media.
    with tempfile.TemporaryFile() as probe_log:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostdin", "-protocol_whitelist", "file,pipe",
             "-probesize", "5000000", "-analyzeduration", "5000000", "-i", str(path),
             "-map", "0:v:0", "-map", "0:a:0", "-frames:v", "1", "-t", "0.1", "-f", "null", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=probe_log, timeout=30, check=False,
        )
        probe_log.seek(0)
        output = probe_log.read(128 * 1024 + 1)
    if result.returncode or len(output) > 128 * 1024:
        raise YouTubeImportError(_IMPORT_ERROR)
    duration = re.search(rb"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)", output)
    if duration is None:
        raise YouTubeImportError(_IMPORT_ERROR)
    seconds = int(duration[1]) * 3600 + int(duration[2]) * 60 + float(duration[3])
    seconds = _positive_number(seconds)
    if seconds > MAX_VIDEO_SECONDS:
        raise _ImportLimitError()
    return max(1, round(seconds * 1000))


def _download_in_worker(source_url: str, scratch: Path, proxy_url: str) -> dict[str, Any]:
    try:
        import deno
        import imageio_ffmpeg
        from yt_dlp import YoutubeDL

        ffmpeg = str(imageio_ffmpeg.get_ffmpeg_exe())
        deno_binary = str(deno.find_deno_bin())
    except Exception:
        raise YouTubeImportError(_RUNTIME_ERROR) from None

    source_url = normalize_youtube_url(source_url)
    video_id = source_url.rsplit("=", 1)[1]
    downloaded: dict[str, int] = {}

    def limit_progress(progress: dict[str, Any]) -> None:
        current = progress.get("downloaded_bytes", 0)
        total = progress.get("total_bytes") or progress.get("total_bytes_estimate") or current
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not math.isfinite(value) or value < 0 for value in (current, total)):
            raise YouTubeImportError(_IMPORT_ERROR)
        key = str(progress.get("filename", "source"))
        downloaded[key] = max(downloaded.get(key, 0), current, total)
        if sum(downloaded.values()) > MAX_VIDEO_BYTES:
            raise _ImportLimitError()

    options = {
        "allowed_extractors": ["^youtube$"],
        "noplaylist": True,
        "age_limit": 0,
        "geo_bypass": False,
        # An explicit empty proxy disables inherited HTTP(S)_PROXY/NO_PROXY too.
        "proxy": proxy_url,
        "allow_unplayable_formats": False,
        "usenetrc": False,
        "cachedir": False,
        "remote_components": [],
        "js_runtimes": {"deno": {"path": deno_binary}},
        "ffmpeg_location": ffmpeg,
        "format": "bv[vcodec^=avc1][height<=1080]+ba[acodec^=mp4a]/b[vcodec^=avc1][acodec^=mp4a][height<=1080]/bv[height<=1080]+ba/b[height<=1080]",
        "merge_output_format": "mp4/mkv",
        "outtmpl": str(scratch / "source.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": False,
        "socket_timeout": 20,
        "retries": 2,
        "fragment_retries": 2,
        "extractor_retries": 2,
        "file_access_retries": 1,
        "concurrent_fragment_downloads": 1,
        "skip_unavailable_fragments": False,
        "max_filesize": MAX_VIDEO_BYTES,
        "buffersize": 64 * 1024,
        "progress_hooks": [limit_progress],
    }
    with YoutubeDL(options) as downloader:
        info = downloader.extract_info(source_url, download=False, ie_key="Youtube")
        expected_duration = _validate_video_info(info, video_id)
        result = downloader.process_ie_result(info, download=True)
        _validate_video_info(result, video_id)

    completed = result.get("requested_downloads") or []
    if len(completed) != 1 or not completed[0].get("filepath"):
        # yt-dlp can skip an oversized download without raising an exception.
        raise YouTubeImportError(_IMPORT_ERROR)
    path = Path(completed[0]["filepath"])
    if path.parent.resolve() != scratch.resolve() or path.name not in {f"source{ext}" for ext in _CONTENT_TYPES} or path.is_symlink():
        raise YouTubeImportError(_IMPORT_ERROR)
    byte_size = path.stat().st_size
    if byte_size <= 0:
        raise YouTubeImportError(_IMPORT_ERROR)
    if byte_size > MAX_VIDEO_BYTES:
        raise _ImportLimitError()
    duration_ms = _probe_download(path, ffmpeg)
    if abs(duration_ms / 1000 - expected_duration) > max(2, expected_duration * 0.02):
        raise YouTubeImportError(_IMPORT_ERROR)
    return {"download_filename": path.name, "duration_ms": duration_ms}


def _run_download(source_url: str, scratch: Path, proxy_url: str) -> dict[str, Any]:
    # A separate process bounds extractor JS and ffmpeg as well as network reads.
    # Keep proxy credentials out of argv and do not change the parent's environment.
    worker_env = None
    if os.environ.get(_PROXY_ENV, "") != proxy_url:
        worker_env = os.environ.copy()
        worker_env[_PROXY_ENV] = proxy_url
    process = subprocess.Popen(
        [sys.executable, "-m", "grand_wizard_backend.youtube", source_url, str(scratch)],
        cwd=str(Path(__file__).resolve().parent.parent),
        env=worker_env,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        code = process.wait(timeout=DOWNLOAD_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise YouTubeImportError("YouTube import timed out. Try a shorter video.") from None
    finally:
        # Kill descendants even if the worker exited early (e.g. during a merge).
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
    if code == 2:
        raise _ImportLimitError()
    if code == 3:
        raise YouTubeImportError(_RUNTIME_ERROR)
    if code != 0:
        raise YouTubeImportError(_IMPORT_ERROR)
    manifest = scratch / "result.json"
    if manifest.stat().st_size > 4096:
        raise YouTubeImportError(_IMPORT_ERROR)
    return json.loads(manifest.read_text(encoding="utf-8"))


class YouTubeSourceImporter:
    def __init__(self, settings: RuntimeSettings, *, storage_bucket: Any = None) -> None:
        self._settings = settings
        self._storage_bucket = storage_bucket

    def import_video(self, *, owner_id: str, account_id: str, source_url: str) -> dict[str, Any]:
        source_url = normalize_youtube_url(source_url)
        # Validate identity before starting a subprocess or touching the network.
        RawVideoUploadSessionRequest(owner_id=owner_id, account_id=account_id,
                                     filename="youtube.mp4", content_type="video/mp4")
        if self._settings.grand_wizard_env != "local":
            bucket_name = self._settings.firebase_storage_bucket.strip()
            if not bucket_name or getattr(self._storage_bucket, "name", None) != bucket_name:
                raise YouTubeImportError(_RUNTIME_ERROR)
        temp_root = Path(self._settings.runtime_temp_dir or tempfile.gettempdir()).resolve()
        try:
            temp_root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="youtube-import-", dir=temp_root) as directory:
                scratch = Path(directory)
                metadata = _run_download(source_url, scratch, self._settings.youtube_proxy_url)
                leaf = metadata["download_filename"]
                if leaf not in {f"source{ext}" for ext in _CONTENT_TYPES}:
                    raise YouTubeImportError(_IMPORT_ERROR)
                path = scratch / leaf
                if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0:
                    raise YouTubeImportError(_IMPORT_ERROR)
                if path.stat().st_size > MAX_VIDEO_BYTES:
                    raise _ImportLimitError()
                duration_ms = metadata["duration_ms"]
                if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or not 0 < duration_ms <= MAX_VIDEO_SECONDS * 1000:
                    raise YouTubeImportError(_IMPORT_ERROR)
                session_id = generated_id(None, "upload_session_id")
                request = RawVideoUploadSessionRequest(
                    owner_id=owner_id, account_id=account_id,
                    filename=safe_filename(f"youtube-{source_url.rsplit('=', 1)[1]}{path.suffix}"),
                    content_type=_CONTENT_TYPES[path.suffix], byte_size=path.stat().st_size, duration_ms=duration_ms,
                )
                storage_path = raw_video_upload_path(request, session_id)
                if self._settings.grand_wizard_env == "local":
                    destination = temp_root / storage_path
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    path.replace(destination)
                    source_uri = destination.as_uri()
                else:
                    blob = self._storage_bucket.blob(storage_path)
                    # upload_from_file streams bounded chunks; no media is read into a bytes object.
                    blob.chunk_size = 8 * 1024 * 1024
                    with path.open("rb") as media:
                        blob.upload_from_file(media, size=request.byte_size, content_type=request.content_type,
                                              if_generation_match=0, timeout=60, retry=None)
                    source_uri = f"gs://{bucket_name}/{storage_path}"
                return {"upload_session_id": session_id, "owner_id": owner_id, "account_id": account_id,
                        "source_uri": source_uri, "filename": request.filename, "content_type": request.content_type,
                        "byte_size": request.byte_size, "duration_ms": request.duration_ms}
        except YouTubeImportError:
            raise
        except Exception:
            raise YouTubeImportError(_IMPORT_ERROR) from None


def youtube_importer_factory(
    settings: RuntimeSettings, *, storage_bucket_factory: Callable[[str], object] | None = None,
) -> Callable[[], YouTubeSourceImporter]:
    if settings.grand_wizard_env == "local":
        importer = YouTubeSourceImporter(settings)
        return lambda: importer

    def make_importer() -> YouTubeSourceImporter:
        if not settings.firebase_admin_auth_configured or not settings.firebase_configured or storage_bucket_factory is None:
            raise YouTubeImportError(_RUNTIME_ERROR)
        try:
            bucket = storage_bucket_factory(settings.firebase_storage_bucket)
            if getattr(bucket, "name", None) != settings.firebase_storage_bucket:
                raise YouTubeImportError(_RUNTIME_ERROR)
        except Exception:
            raise YouTubeImportError(_RUNTIME_ERROR) from None
        return YouTubeSourceImporter(settings, storage_bucket=bucket)

    return make_importer


if __name__ == "__main__":
    # Firebase (Linux) and local development (macOS) both support process groups
    # and a per-file hard cap, including files written by child ffmpeg processes.
    import resource

    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_VIDEO_BYTES, MAX_VIDEO_BYTES))
    try:
        result = _download_in_worker(sys.argv[1], Path(sys.argv[2]), os.environ.get(_PROXY_ENV, ""))
        (Path(sys.argv[2]) / "result.json").write_text(json.dumps(result), encoding="utf-8")
    except _ImportLimitError:
        sys.exit(2)
    except YouTubeImportError as error:
        sys.exit(3 if str(error) == _RUNTIME_ERROR else 1)
    except Exception:
        sys.exit(1)
