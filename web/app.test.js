"use strict";

const assert = require("node:assert/strict");
const app = require("./app.js");

function response(status, payload) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => payload === undefined ? "" : JSON.stringify(payload)
  };
}

function makeFile(overrides = {}) {
  return Object.assign({ name: "match-film.mov", type: "video/quicktime", size: 1024 * 1024 * 42 }, overrides);
}

async function rejectsStage(stage, fn) {
  await assert.rejects(fn, (err) => {
    assert.equal(err.stage, stage);
    assert.equal(typeof err.message, "string");
    assert.equal(err.message.includes("fixture-owner-token"), false);
    assert.equal(err.message.includes("Traceback"), false);
    return true;
  });
}

async function testPayloadBuilders() {
  const file = makeFile({ type: "" });
  assert.equal(app.normalizeBackendUrl(" https://example.test/// "), "https://example.test");
  assert.equal(app.durationMsFromSeconds("12.3456"), 12346);
  assert.deepEqual(app.buildUploadPayload({ ownerId: " owner-browser ", file, contentType: "", durationMs: 90000 }), {
    owner_id: "owner-browser",
    filename: "match-film.mov",
    content_type: "video/mp4",
    byte_size: 44040192,
    duration_ms: 90000
  });
  assert.deepEqual(app.buildJobPayload({
    ownerId: "owner-browser",
    file,
    contentType: "video/mp4",
    durationMs: 90000,
    platformIds: ["tiktok", "youtube_shorts"],
    session: {
      upload_session_id: "upload-session-123",
      source_uri: "gs://bucket/uploads/owner/upload-session-123/stored.mov",
      filename: "stored.mov",
      content_type: "video/quicktime"
    }
  }), {
    owner_id: "owner-browser",
    source_uri: "gs://bucket/uploads/owner/upload-session-123/stored.mov",
    upload_session_id: "upload-session-123",
    filename: "stored.mov",
    duration_ms: 90000,
    content_type: "video/quicktime",
    platform_ids: ["tiktok", "youtube_shorts"]
  });
}

async function testWorkflowContract() {
  const calls = [];
  const file = makeFile();
  let advanceCalls = 0;
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/uploads")) {
      return response(201, {
        owner_id: "owner-browser",
        filename: "match-film.mov",
        content_type: "video/quicktime",
        byte_size: file.size,
        duration_ms: 61000,
        upload_session_id: "upload-session-abc",
        source_uri: "gs://grand-wizard-uploads/uploads/owner-browser/upload-session-abc/match-film.mov",
        upload: {
          mode: "firebase-resumable",
          method: "PUT",
          url: "https://storage-upload.example/session-1",
          headers: { "Content-Type": "video/quicktime", "X-Goog-Upload-Command": "upload, finalize" },
          storage_path: "uploads/owner-browser/upload-session-abc/match-film.mov"
        }
      });
    }
    if (url === "https://storage-upload.example/session-1") {
      return response(200);
    }
    if (url.endsWith("/jobs")) {
      return response(201, {
        job_id: "job-123",
        owner_id: "owner-browser",
        state: "created",
        source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" },
        highlights: [{ highlight_id: "highlight-1", title: "Opening hook", reason: "Strong first beat", source_range: { start_ms: 1000, end_ms: 9000 } }]
      });
    }
    if (url.endsWith("/jobs/job-123/advance")) {
      advanceCalls += 1;
      return response(200, {
        job_id: "job-123",
        owner_id: "owner-browser",
        state: advanceCalls === 1 ? "transcribed" : "delivered",
        source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" },
        highlights: [{ highlight_id: "highlight-1", title: "Opening hook", reason: "Strong first beat", source_range: { start_ms: 1000, end_ms: 9000 } }]
      });
    }
    if (url.endsWith("/jobs/job-123/result?owner_id=owner-browser")) {
      return response(200, {
        job: {
          job_id: "job-123",
          owner_id: "owner-browser",
          state: "delivered",
          source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" },
          highlights: [{ highlight_id: "highlight-1", title: "Opening hook", reason: "Strong first beat", source_range: { start_ms: 1000, end_ms: 9000 } }]
        },
        delivery: {
          clip_assets: [{ filename: "opening-hook.mp4", download_url: "https://storage.example/opening-hook.mp4?token=abc", byte_size: 1000, video_codec: "h264", audio_codec: "aac", source_range: { start_ms: 1000, end_ms: 9000 } }],
          full_text_output: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1 },
          highlight_text_outputs: [{ highlight_id: "highlight-1", by_platform: { tiktok: { platform_id: "tiktok", headline: "Opening hook", caption: "Post this hook", tags: ["#clip"] } } }]
        },
        source_video: { filename: "match-film.mov", content_type: "video/quicktime", download_url: "https://storage.example/source.mov?token=source", unavailable_reason: null }
      });
    }
    return response(404, { error: "not found" });
  };

  const result = await app.runWorkflow({
    backendUrl: "https://backend.example///",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    file,
    contentType: "video/quicktime",
    durationMs: 61000,
    platformIds: ["tiktok", "youtube_shorts"],
    fetchImpl
  });

  assert.equal(result.job.job_id, "job-123");
  assert.equal(result.delivery.full_text_output.summary, "Tight summary");
  assert.equal(calls.length, 6);

  const uploadSession = calls[0];
  assert.equal(uploadSession.url, "https://backend.example/uploads");
  assert.equal(uploadSession.options.method, "POST");
  assert.equal(uploadSession.options.headers.Authorization, "Bearer fixture-owner-token");
  const uploadBody = JSON.parse(uploadSession.options.body);
  assert.deepEqual(uploadBody, {
    owner_id: "owner-browser",
    filename: "match-film.mov",
    content_type: "video/quicktime",
    byte_size: file.size,
    duration_ms: 61000
  });
  assert.equal(Object.prototype.hasOwnProperty.call(uploadBody, "data"), false);

  const directUpload = calls[1];
  assert.equal(directUpload.url, "https://storage-upload.example/session-1");
  assert.equal(directUpload.options.method, "PUT");
  assert.deepEqual(directUpload.options.headers, { "Content-Type": "video/quicktime", "X-Goog-Upload-Command": "upload, finalize" });
  assert.equal(Object.prototype.hasOwnProperty.call(directUpload.options.headers, "Authorization"), false);
  assert.equal(directUpload.options.body, file);

  const createJob = calls[2];
  assert.equal(createJob.url, "https://backend.example/jobs");
  const jobBody = JSON.parse(createJob.options.body);
  assert.equal(jobBody.source_uri, "gs://grand-wizard-uploads/uploads/owner-browser/upload-session-abc/match-film.mov");
  assert.equal(jobBody.upload_session_id, "upload-session-abc");
  assert.deepEqual(jobBody.platform_ids, ["tiktok", "youtube_shorts"]);

  const firstAdvance = calls[3];
  assert.equal(firstAdvance.url, "https://backend.example/jobs/job-123/advance");
  assert.equal(firstAdvance.options.method, "POST");
  assert.deepEqual(JSON.parse(firstAdvance.options.body).platform_ids, ["tiktok", "youtube_shorts"]);
  assert.equal(calls[4].url, "https://backend.example/jobs/job-123/advance");
  assert.equal(calls[5].url, "https://backend.example/jobs/job-123/result?owner_id=owner-browser");
  assert.equal(calls[5].options.method, "GET");
}

async function testRenderDownloadLinks() {
  const target = {
    className: "",
    innerHTML: "",
    querySelectorAll: () => []
  };
  app.renderResults(target, {
    job: {
      job_id: "job-123",
      state: "narration_attached",
      source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" },
      highlights: []
    },
    delivery: {
      clip_assets: [{ filename: "opening-hook.mp4", download_url: "https://storage.example/opening-hook.mp4?token=abc", byte_size: 1000, video_codec: "h264", audio_codec: "aac", source_range: { start_ms: 1000, end_ms: 9000 } }],
      full_text_output: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1 },
      highlight_text_outputs: []
    },
    source_video: { filename: "match-film.mov", content_type: "video/quicktime", download_url: "https://storage.example/source.mov?token=source", unavailable_reason: null }
  });
  assert.equal(target.className, "results-grid");
  assert.match(target.innerHTML, /href="https:\/\/storage\.example\/opening-hook\.mp4\?token=abc"/);
  assert.match(target.innerHTML, /download="opening-hook\.mp4"/);
  assert.match(target.innerHTML, />Download clip<\/a>/);
  assert.match(target.innerHTML, />clips_ready</);
  assert.match(target.innerHTML, />Open source video<\/a>/);
  assert.match(target.innerHTML, /href="https:\/\/storage\.example\/source\.mov\?token=source"/);
}

async function testLibraryFetchRenderAndUnavailableSource() {
  const calls = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/jobs?owner_id=owner-browser")) {
      return response(200, {
        jobs: [
          { job_id: "job-new", filename: "newer.mp4", duration_ms: 90000, content_type: "video/mp4", clip_count: 2, completed_at: null },
          { job_id: "job-old", filename: "older.mp4", duration_ms: 61000, content_type: "video/mp4", clip_count: 1, completed_at: null }
        ]
      });
    }
    if (url.endsWith("/jobs/job-new/result?owner_id=owner-browser")) {
      return response(200, {
        job: {
          job_id: "job-new",
          state: "delivered",
          source: { filename: "newer.mp4", duration_ms: 90000, content_type: "video/mp4" },
          highlights: [{ highlight_id: "highlight-1", title: "Opening hook", reason: "Strong first beat", source_range: { start_ms: 1000, end_ms: 9000 } }]
        },
        delivery: {
          clip_assets: [{ filename: "opening-hook.mp4", download_url: "https://storage.example/opening-hook.mp4?token=abc", byte_size: 1000, video_codec: "h264", audio_codec: "aac", source_range: { start_ms: 1000, end_ms: 9000 } }],
          full_text_output: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1 },
          highlight_text_outputs: [{ highlight_id: "highlight-1", by_platform: { tiktok: { platform_id: "tiktok", headline: "Opening hook", caption: "Post this hook", tags: ["#clip"] } } }]
        },
        source_video: { filename: "newer.mp4", content_type: "video/mp4", download_url: null, unavailable_reason: "Original source video access is unavailable." }
      });
    }
    return response(404, { error: "not found" });
  };

  const library = await app.fetchLibrary({
    backendUrl: "https://backend.example/",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    fetchImpl
  });
  const result = await app.fetchJobResult({
    backendUrl: "https://backend.example/",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    jobId: "job-new",
    fetchImpl
  });
  let clickHandler = null;
  const libraryTarget = {
    className: "",
    innerHTML: "",
    querySelectorAll: () => [{
      addEventListener: (_event, handler) => { clickHandler = handler; },
      getAttribute: () => "job-new"
    }]
  };
  let selectedJobId = "";
  app.renderLibrary(libraryTarget, library, (jobId) => { selectedJobId = jobId; });
  clickHandler();

  const resultTarget = { className: "", innerHTML: "", querySelectorAll: () => [] };
  app.renderResults(resultTarget, result);

  assert.equal(calls[0].url, "https://backend.example/jobs?owner_id=owner-browser");
  assert.equal(calls[0].options.headers.Authorization, "Bearer fixture-owner-token");
  assert.equal(calls[1].url, "https://backend.example/jobs/job-new/result?owner_id=owner-browser");
  assert.equal(libraryTarget.className, "library-list");
  assert.ok(libraryTarget.innerHTML.indexOf("newer.mp4") < libraryTarget.innerHTML.indexOf("older.mp4"));
  assert.equal(selectedJobId, "job-new");
  assert.match(resultTarget.innerHTML, /Original source video access is unavailable\./);
  assert.match(resultTarget.innerHTML, /opening-hook\.mp4/);
  assert.match(resultTarget.innerHTML, /Full transcript/);
  assert.match(resultTarget.innerHTML, /Post this hook/);

}

async function testSafeErrorStages() {
  const file = makeFile();
  const base = {
    backendUrl: "https://backend.example",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    file,
    contentType: "video/quicktime",
    durationMs: 61000,
    platformIds: ["tiktok"]
  };

  await rejectsStage("auth", () => app.runWorkflow(Object.assign({}, base, {
    fetchImpl: async () => response(401, { error: "owner authentication required", message: "fixture-owner-token" })
  })));

  await rejectsStage("upload-session", () => app.runWorkflow(Object.assign({}, base, {
    fetchImpl: async () => response(400, { error: "invalid request", message: "duration_ms must be positive" })
  })));

  await rejectsStage("direct-upload", () => app.runWorkflow(Object.assign({}, base, {
    fetchImpl: async (url) => url.endsWith("/uploads")
      ? response(201, { source_uri: "gs://bucket/raw.mov", filename: "raw.mov", content_type: "video/quicktime", upload: { method: "PUT", url: "https://storage.example/session", headers: {} } })
      : response(500, { error: "signed url details should not be displayed" })
  })));

  await rejectsStage("job-create", () => app.runWorkflow(Object.assign({}, base, {
    fetchImpl: async (url) => {
      if (url.endsWith("/uploads")) {
        return response(201, { source_uri: "gs://bucket/raw.mov", filename: "raw.mov", content_type: "video/quicktime", upload: { method: "PUT", url: "https://storage.example/session", headers: {} } });
      }
      if (url === "https://storage.example/session") {
        return response(200);
      }
      return response(500, { error: "job processing failed" });
    }
  })));

  await rejectsStage("job-process", () => app.runWorkflow(Object.assign({}, base, {
    fetchImpl: async (url) => {
      if (url.endsWith("/uploads")) {
        return response(201, { source_uri: "gs://bucket/raw.mov", filename: "raw.mov", content_type: "video/quicktime", upload: { method: "PUT", url: "https://storage.example/session", headers: {} } });
      }
      if (url === "https://storage.example/session") {
        return response(200);
      }
      if (url.endsWith("/jobs")) {
        return response(201, { job_id: "job-advance", state: "created" });
      }
      return response(500, { error: "job processing failed" });
    }
  })));

  await rejectsStage("delivery-fetch", () => app.runWorkflow(Object.assign({}, base, {
    fetchImpl: async (url) => {
      if (url.endsWith("/uploads")) {
        return response(201, { source_uri: "gs://bucket/raw.mov", filename: "raw.mov", content_type: "video/quicktime", upload: { method: "PUT", url: "https://storage.example/session", headers: {} } });
      }
      if (url === "https://storage.example/session") {
        return response(200);
      }
      if (url.endsWith("/jobs")) {
        return response(201, { job_id: "job-500", state: "delivered" });
      }
      return response(503, { error: "runtime configuration error", message: "delivery unavailable" });
    }
  })));
}

async function main() {
  await testPayloadBuilders();
  await testWorkflowContract();
  await testRenderDownloadLinks();
  await testLibraryFetchRenderAndUnavailableSource();
  await testSafeErrorStages();
  console.log("web console contract smoke passed");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
