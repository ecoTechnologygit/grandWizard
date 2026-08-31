"use strict";

const assert = require("node:assert/strict");
const app = require("./app.js");
const fs = require("node:fs");
const path = require("node:path");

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

async function boundedRejects(label, fn, validator) {
  let timeoutId = null;
  const timeout = new Promise((_resolve, reject) => {
    timeoutId = setTimeout(() => reject(new Error(label + " did not settle in time")), 100);
  });
  try {
    await Promise.race([assert.rejects(fn, validator), timeout]);
  } finally {
    clearTimeout(timeoutId);
  }
}

function timelineStepsFromHtml() {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  const listMatch = html.match(/<ol\b[^>]*\bid="run-steps"[^>]*>([\s\S]*?)<\/ol>/);
  assert.notEqual(listMatch, null);
  const steps = [];
  const itemPattern = /<li\b([^>]*)\bdata-step="([^"]+)"([^>]*)>([\s\S]*?)<\/li>/g;
  let match;
  while ((match = itemPattern.exec(listMatch[1])) !== null) {
    const attributes = (match[1] + " " + match[3]).trim();
    steps.push({
      step: match[2],
      label: match[4].replace(/<[^>]*>/g, "").replace(/\s+/g, " ").trim(),
      hidden: /\bhidden\b|aria-hidden="true"|display\s*:\s*none/i.test(attributes)
    });
  }
  return steps;
}

function assertProgressTransition(progressEvents, step) {
  const activeIndex = progressEvents.findIndex(([eventStep, state]) => eventStep === step && state === "active");
  const doneIndex = progressEvents.findIndex(([eventStep, state]) => eventStep === step && state === "done");
  assert.notEqual(activeIndex, -1, step + " should become active");
  assert.notEqual(doneIndex, -1, step + " should complete");
  assert.ok(activeIndex < doneIndex, step + " should become active before completion");
}

async function testTimelineMarkup() {
  const steps = timelineStepsFromHtml();
  assert.deepEqual(steps.map(({ step, label }) => ({ step, label })), [
    { step: "upload-session", label: "Create upload session" },
    { step: "direct-upload", label: "Direct Storage upload" },
    { step: "job-create", label: "Create clip job" },
    { step: "job-process", label: "Process clip job" },
    { step: "delivery-fetch", label: "Fetch delivery manifest" }
  ]);
  const processingSteps = steps.filter(({ step }) => step === "job-process");
  assert.equal(processingSteps.length, 1);
  assert.equal(processingSteps[0].hidden, false);
}

async function testViewNavigationContract() {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  assert.match(html, /href="#current-job"[^>]*data-view-link="current-job"/);
  assert.match(html, /href="#previous-clips"[^>]*data-view-link="previous-clips"/);
  assert.match(html, /href="#settings"[^>]*data-view-link="settings"/);
  assert.match(html, /data-view-panel="current-job"/);
  assert.match(html, /data-view-panel="previous-clips"/);
  assert.match(html, /data-view-panel="settings"/);

  assert.equal(app.currentViewFromHash(""), "current-job");
  assert.equal(app.currentViewFromHash("#previous-clips"), "previous-clips");
  assert.equal(app.currentViewFromHash("#/settings"), "settings");
  assert.equal(app.currentViewFromHash("#unknown"), "current-job");

  let focusedPanel = "";
  const panels = ["current-job", "previous-clips", "settings"].map((name) => makeElement({
    attributes: { "data-view-panel": name },
    focus: () => { focusedPanel = name; }
  }));
  const links = ["current-job", "previous-clips", "settings"].map((name) => makeElement({
    attributes: { "data-view-link": name }
  }));
  const document = {
    querySelectorAll: (selector) => {
      if (selector === "[data-view-panel]") {
        return panels;
      }
      if (selector === "[data-view-link]") {
        return links;
      }
      return [];
    }
  };

  assert.equal(app.showView(document, "previous-clips", true), "previous-clips");
  assert.equal(panels[0].hidden, true);
  assert.equal(panels[1].hidden, false);
  assert.equal(panels[1].classList.contains("is-active"), true);
  assert.equal(links[1].classList.contains("is-active"), true);
  assert.equal(links[1].attributes["aria-current"], "page");
  assert.equal(Object.prototype.hasOwnProperty.call(links[0].attributes, "aria-current"), false);
  assert.equal(focusedPanel, "previous-clips");
}

async function testSettingsPersistenceAndAccessPrompts() {
  const fixture = makeUiFixture(async () => response(500), {
    backendUrl: "",
    ownerToken: "",
    ownerId: ""
  });
  try {
    assert.equal(fixture.elements["current-setup-prompt"].hidden, false);
    assert.equal(fixture.elements["library-setup-prompt"].hidden, false);

    fixture.elements["backend-url"].value = " https://backend.example/// ";
    fixture.elements["owner-token"].value = " owner-pass ";
    fixture.elements["owner-id"].value = "owner-browser";
    fixture.elements["backend-url"].dispatch("input");
    fixture.elements["save-settings"].dispatch("click");

    assert.equal(fixture.storageData["grandWizard.backendUrl"], "https://backend.example");
    assert.equal(fixture.storageData["grandWizard.ownerToken"], "owner-pass");
    assert.equal(fixture.storageData["grandWizard.ownerId"], "owner-browser");
    assert.equal(fixture.elements["current-setup-prompt"].hidden, true);
    assert.equal(fixture.elements["library-setup-prompt"].hidden, true);
    assert.equal(fixture.elements["settings-state"].textContent, "Saved locally");

    fixture.elements["clear-settings"].dispatch("click");
    assert.equal(Object.prototype.hasOwnProperty.call(fixture.storageData, "grandWizard.ownerToken"), false);
    assert.equal(fixture.elements["backend-url"].value, "");
    assert.equal(fixture.elements["owner-token"].value, "");
    assert.equal(fixture.elements["owner-id"].value, "owner-browser");
    assert.equal(fixture.elements["current-setup-prompt"].hidden, false);
    assert.equal(fixture.elements["library-setup-prompt"].hidden, false);
  } finally {
    fixture.restore();
  }
}

function makeClassList() {
  const names = new Set();
  return {
    add: (...items) => { items.forEach((item) => names.add(item)); },
    remove: (...items) => { items.forEach((item) => names.delete(item)); },
    contains: (item) => names.has(item),
    toString: () => Array.from(names).join(" ")
  };
}

function makeElement(overrides = {}) {
  const listeners = {};
  const attributes = Object.assign({}, overrides.attributes || {});
  const element = Object.assign({
    value: "",
    checked: false,
    files: null,
    disabled: false,
    hidden: false,
    className: "",
    innerHTML: "",
    textContent: "",
    classList: makeClassList(),
    addEventListener: (event, handler) => { listeners[event] = handler; },
    dispatch: (event, payload = {}) => listeners[event](payload),
    focus: () => {},
    getAttribute: (name) => attributes[name] || "",
    setAttribute: (name, value) => { attributes[name] = String(value); },
    removeAttribute: (name) => { delete attributes[name]; },
    querySelector: () => null,
    querySelectorAll: () => []
  }, overrides);
  element.attributes = attributes;
  return element;
}

function makeTemplateListElement() {
  const target = makeElement();
  let html = "";
  let editButtons = [];
  let deleteButtons = [];
  function buttonsFrom(attribute, value) {
    const pattern = new RegExp(attribute + "=\"([^\"]+)\"", "g");
    const buttons = [];
    let match = pattern.exec(value);
    while (match) {
      const attributes = {};
      attributes[attribute] = match[1];
      buttons.push(makeElement({ attributes }));
      match = pattern.exec(value);
    }
    return buttons;
  }
  Object.defineProperty(target, "innerHTML", {
    configurable: true,
    get: () => html,
    set: (value) => {
      html = String(value);
      editButtons = buttonsFrom("data-edit-template", html);
      deleteButtons = buttonsFrom("data-delete-template", html);
    }
  });
  target.querySelectorAll = (selector) => {
    if (selector === "[data-edit-template]") {
      return editButtons;
    }
    if (selector === "[data-delete-template]") {
      return deleteButtons;
    }
    return [];
  };
  return target;
}

function makeUiFixture(fetchImpl, options = {}) {
  const storageData = options.storageData || {};
  const storage = options.storage || {
    getItem: (key) => Object.prototype.hasOwnProperty.call(storageData, key) ? storageData[key] : "",
    setItem: (key, value) => { storageData[key] = String(value); },
    removeItem: (key) => { delete storageData[key]; }
  };
  const stepNames = ["upload-session", "direct-upload", "job-create", "job-process", "delivery-fetch"];
  const steps = Object.fromEntries(stepNames.map((name) => [name, makeElement({ stepName: name })]));
  const submit = makeElement();
  const libraryButton = makeElement({ attributes: { "data-job-id": options.libraryJobId || "job-new" } });
  const elements = {
    "backend-url": makeElement({ value: "https://backend.example" }),
    "owner-token": makeElement({ value: "fixture-owner-token" }),
    "owner-id": makeElement({ value: "owner-browser" }),
    "save-settings": makeElement({ textContent: "Save locally" }),
    "clear-settings": makeElement(),
    "settings-state": makeElement({ textContent: "Stored locally" }),
    "current-setup-prompt": makeElement({ hidden: true }),
    "library-setup-prompt": makeElement({ hidden: true }),
    "active-job-id": makeElement({ textContent: "Not started" }),
    "clip-form": makeElement(),
    "video-file": makeElement({ files: [makeFile()] }),
    "duration-seconds": makeElement({ value: "61" }),
    "content-type": makeElement({ value: "video/quicktime" }),
    "file-summary": makeElement(),
    "metadata-state": makeElement(),
    "run-steps": makeElement({
      querySelector: (selector) => {
        const match = selector.match(/^\[data-step="([^"]+)"\]$/);
        return match ? steps[match[1]] || null : null;
      },
      querySelectorAll: (selector) => selector === "li" ? Object.values(steps) : []
    }),
    "error-card": makeElement({ hidden: true }),
    "library-error-card": makeElement({ hidden: true }),
    "load-library": makeElement(),
    "library": makeElement({
      querySelectorAll: (selector) => selector === "[data-job-id]" && options.libraryJobId ? [libraryButton] : []
    }),
    "results": makeElement(),
    "previous-results": makeElement(),
    "caption-template-id": makeElement(),
    "caption-template-name": makeElement(),
    "caption-template-platform": makeElement(),
    "caption-template-display-label": makeElement(),
    "caption-template-prompt": makeElement(),
    "save-caption-template": makeElement({ textContent: "Create template" }),
    "cancel-caption-template-edit": makeElement({ hidden: true }),
    "load-caption-templates": makeElement(),
    "caption-template-error": makeElement({ hidden: true }),
    "caption-template-list": options.captionTemplateList || makeElement(),
    "job-template-list": options.jobTemplateList || makeElement()
  };
  const platformInputs = [makeElement({ checked: true, value: "tiktok" })];
  const templateInputs = options.templateInputs || [];
  const document = {
    getElementById: (id) => elements[id],
    querySelector: (selector) => selector === ".submit-button" ? submit : null,
    querySelectorAll: (selector) => {
      if (selector === "input[name=\"platform\"]") {
        return platformInputs;
      }
      if (selector === "input[name=\"caption-template\"]") {
        return templateInputs;
      }
      return [];
    }
  };
  const originalFetch = global.fetch;
  const originalStorage = global.localStorage;
  const originalLocation = global.location;
  global.fetch = fetchImpl;
  global.localStorage = storage;
  global.location = { hash: options.hash || "" };
  app.init(document);
  elements["backend-url"].value = options.backendUrl == null ? "https://backend.example" : options.backendUrl;
  elements["owner-token"].value = options.ownerToken == null ? "fixture-owner-token" : options.ownerToken;
  elements["owner-id"].value = options.ownerId == null ? "owner-browser" : options.ownerId;
  return {
    document,
    elements,
    steps,
    submit,
    storageData,
    storage,
    libraryButton,
    restore: () => {
      global.fetch = originalFetch;
      global.localStorage = originalStorage;
      global.location = originalLocation;
    }
  };
}


async function waitFor(label, predicate) {
  const deadline = Date.now() + 200;
  while (Date.now() < deadline) {
    if (predicate()) {
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 1));
  }
  throw new Error(label + " did not happen in time");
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
  assert.deepEqual(app.buildJobPayload({
    ownerId: "owner-browser",
    file,
    contentType: "video/mp4",
    durationMs: 90000,
    platformIds: ["tiktok"],
    captionTemplateIds: [" template-fast ", "", "template-calm"],
    session: {
      source_uri: "gs://bucket/stored.mov",
      filename: "stored.mov",
      content_type: "video/mp4"
    }
  }).caption_template_ids, ["template-fast", "template-calm"]);
}

async function testWorkflowContract() {
  const calls = [];
  const file = makeFile();
  let advanceCalls = 0;
  const progressEvents = [];
  const timelineEvents = [];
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
      const state = advanceCalls === 1 ? "transcribed" : "delivered";
      timelineEvents.push(["advance", state]);
      return response(200, {
        job_id: "job-123",
        owner_id: "owner-browser",
        state,
        source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" },
        highlights: [{ highlight_id: "highlight-1", title: "Opening hook", reason: "Strong first beat", source_range: { start_ms: 1000, end_ms: 9000 } }]
      });
    }
    if (url.endsWith("/jobs/job-123/result?owner_id=owner-browser")) {
      timelineEvents.push(["result-fetch"]);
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
          full_text_output: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1, download_url: "https://storage.example/full-text.json?token=full" },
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
    captionTemplateIds: ["template-fast"],
    fetchImpl,
    progress: (step, state) => {
      progressEvents.push([step, state]);
      timelineEvents.push(["progress", step, state]);
    }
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

  assert.deepEqual(jobBody.caption_template_ids, ["template-fast"]);
  const firstAdvance = calls[3];
  assert.equal(firstAdvance.url, "https://backend.example/jobs/job-123/advance");
  assert.equal(firstAdvance.options.method, "POST");
  assert.deepEqual(JSON.parse(firstAdvance.options.body).platform_ids, ["tiktok", "youtube_shorts"]);
  assert.equal(calls[4].url, "https://backend.example/jobs/job-123/advance");
  assert.deepEqual(JSON.parse(firstAdvance.options.body).caption_template_ids, ["template-fast"]);
  assert.equal(calls[5].url, "https://backend.example/jobs/job-123/result?owner_id=owner-browser");
  assert.equal(calls[5].options.method, "GET");
  assertProgressTransition(progressEvents, "upload-session");
  assertProgressTransition(progressEvents, "direct-upload");
  assertProgressTransition(progressEvents, "job-create");
  assertProgressTransition(progressEvents, "delivery-fetch");
  const processActiveIndexes = timelineEvents
    .map((event, index) => ({ event, index }))
    .filter(({ event }) => event[0] === "progress" && event[1] === "job-process" && event[2] === "active")
    .map(({ index }) => index);
  const processDoneIndex = timelineEvents.findIndex((event) => event[0] === "progress" && event[1] === "job-process" && event[2] === "done");
  const deliveredAdvanceIndex = timelineEvents.findIndex((event) => event[0] === "advance" && event[1] === "delivered");
  const deliveryActiveIndex = timelineEvents.findIndex((event) => event[0] === "progress" && event[1] === "delivery-fetch" && event[2] === "active");
  const resultFetchIndex = timelineEvents.findIndex((event) => event[0] === "result-fetch");
  assert.deepEqual(progressEvents.filter(([step, state]) => step === "job-process"), [
    ["job-process", "active"],
    ["job-process", "active"],
    ["job-process", "done"]
  ]);
  assert.equal(progressEvents.filter(([step, state]) => step === "job-process" && state === "done").length, 1);
  assert.ok(processActiveIndexes.length >= 1);
  assert.ok(processActiveIndexes[0] < processDoneIndex);
  assert.ok(deliveredAdvanceIndex < processDoneIndex);
  assert.ok(processDoneIndex < deliveryActiveIndex);
  assert.ok(deliveryActiveIndex < resultFetchIndex);
  assert.deepEqual(progressEvents.filter(([step, state]) => step === "delivery-fetch" && state === "done"), [["delivery-fetch", "done"]]);
}

async function testFailedAdvanceIsTerminal() {
  const calls = [];
  const file = makeFile();
  let advanceCalls = 0;
  let resultCalls = 0;
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/uploads")) {
      return response(201, { source_uri: "gs://bucket/raw.mov", filename: "raw.mov", content_type: "video/quicktime", upload: { method: "PUT", url: "https://storage.example/session", headers: {} } });
    }
    if (url === "https://storage.example/session") {
      return response(200);
    }
    if (url.endsWith("/jobs")) {
      return response(201, { job_id: "job-failed", owner_id: "owner-browser", state: "created" });
    }
    if (url.endsWith("/jobs/job-failed/advance")) {
      advanceCalls += 1;
      if (advanceCalls > 1) {
        throw new Error("unexpected second advance");
      }
      return response(200, {
        job_id: "job-failed",
        owner_id: "owner-browser",
        state: "failed",
        failure_reason: "Renderer rejected <b>unsafe</b>\u0000input",
        owner_token: "fixture-owner-token",
        trace: "Traceback"
      });
    }
    if (url.endsWith("/jobs/job-failed/result?owner_id=owner-browser")) {
      resultCalls += 1;
      throw new Error("unexpected result fetch");
    }
    return response(404, { error: "not found" });
  };

  await boundedRejects("failed advance", () => app.runWorkflow({
    backendUrl: "https://backend.example",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    file,
    contentType: "video/quicktime",
    durationMs: 61000,
    platformIds: ["tiktok"],
    fetchImpl
  }), (err) => {
    assert.equal(err instanceof app.ConsoleError, true);
    assert.equal(err.stage, "job-process");
    assert.equal(err.message, "Processing failed: Renderer rejected <b>unsafe</b> input");
    assert.equal(err.message.includes("fixture-owner-token"), false);
    assert.equal(err.message.includes("Traceback"), false);
    return true;
  });
  assert.equal(advanceCalls, 1);
  assert.equal(resultCalls, 0);
  assert.equal(calls.filter((call) => call.url.endsWith("/jobs/job-failed/advance")).length, 1);
}

async function testFailedCreatedJobIsTerminal() {
  const file = makeFile();
  let advanceCalls = 0;
  let resultCalls = 0;
  const fetchImpl = async (url) => {
    if (url.endsWith("/uploads")) {
      return response(201, { source_uri: "gs://bucket/raw.mov", filename: "raw.mov", content_type: "video/quicktime", upload: { method: "PUT", url: "https://storage.example/session", headers: {} } });
    }
    if (url === "https://storage.example/session") {
      return response(200);
    }
    if (url.endsWith("/jobs")) {
      return response(201, { job_id: "job-pre-failed", owner_id: "owner-browser", state: "failed", failure_reason: "Transcription provider quota expired" });
    }
    if (url.endsWith("/advance")) {
      advanceCalls += 1;
      throw new Error("unexpected advance");
    }
    if (url.indexOf("/result?") >= 0) {
      resultCalls += 1;
      throw new Error("unexpected result fetch");
    }
    return response(404, { error: "not found" });
  };

  await boundedRejects("pre-failed job", () => app.runWorkflow({
    backendUrl: "https://backend.example",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    file,
    contentType: "video/quicktime",
    durationMs: 61000,
    platformIds: ["tiktok"],
    fetchImpl
  }), (err) => {
    assert.equal(err.stage, "job-process");
    assert.equal(err.message, "Processing failed: Transcription provider quota expired");
    return true;
  });
  assert.equal(advanceCalls, 0);
  assert.equal(resultCalls, 0);
}

async function testBlankFailureReasonUsesGenericMessage() {
  const file = makeFile();
  const fetchImpl = async (url) => {
    if (url.endsWith("/uploads")) {
      return response(201, { source_uri: "gs://bucket/raw.mov", filename: "raw.mov", content_type: "video/quicktime", upload: { method: "PUT", url: "https://storage.example/session", headers: {} } });
    }
    if (url === "https://storage.example/session") {
      return response(200);
    }
    if (url.endsWith("/jobs")) {
      return response(201, { job_id: "job-blank-failed", owner_id: "owner-browser", state: "failed", failure_reason: "\u0000  " });
    }
    throw new Error("failed jobs must not advance or fetch results");
  };

  await boundedRejects("blank failure reason", () => app.runWorkflow({
    backendUrl: "https://backend.example",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    file,
    contentType: "video/quicktime",
    durationMs: 61000,
    platformIds: ["tiktok"],
    fetchImpl
  }), (err) => {
    assert.equal(err.stage, "job-process");
    assert.equal(err.message, "Processing failed: The job failed before delivery.");
    assert.equal(err.message.includes("undefined"), false);
    return true;
  });
}

async function testUiProcessingFailureRendering() {
  let advanceCalls = 0;
  let resultCalls = 0;
  const fetchImpl = async (url) => {
    if (url.endsWith("/uploads")) {
      return response(201, { source_uri: "gs://bucket/raw.mov", filename: "raw.mov", content_type: "video/quicktime", upload: { method: "PUT", url: "https://storage.example/session", headers: {} } });
    }
    if (url === "https://storage.example/session") {
      return response(200);
    }
    if (url.endsWith("/jobs")) {
      return response(201, { job_id: "job-ui-failed", owner_id: "owner-browser", state: "created" });
    }
    if (url.endsWith("/jobs/job-ui-failed/advance")) {
      advanceCalls += 1;
      return response(503, {
        error: "processing service unavailable",
        message: "Retry after rendering workers recover\u0001",
        owner_token: "fixture-owner-token",
        trace: "Traceback"
      });
    }
    if (url.endsWith("/jobs/job-ui-failed/result?owner_id=owner-browser")) {
      resultCalls += 1;
      throw new Error("failed job UI must not fetch results");
    }
    return response(404, { error: "not found" });
  };
  const fixture = makeUiFixture(fetchImpl);
  try {
    fixture.elements["clip-form"].dispatch("submit", { preventDefault: () => {} });
    await waitFor("processing error card", () => fixture.submit.disabled === false && fixture.elements["error-card"].hidden === false);
    assert.equal(advanceCalls, 1);
    assert.equal(resultCalls, 0);
    assert.equal(fixture.steps["upload-session"].classList.contains("is-done"), true);
    assert.equal(fixture.steps["direct-upload"].classList.contains("is-done"), true);
    assert.equal(fixture.steps["job-create"].classList.contains("is-done"), true);
    assert.equal(fixture.steps["job-process"].classList.contains("is-error"), true);
    assert.equal(fixture.steps["job-process"].classList.contains("is-done"), false);
    assert.equal(fixture.steps["job-process"].classList.contains("is-active"), false);
    assert.equal(fixture.steps["delivery-fetch"].classList.contains("is-active"), false);
    assert.equal(fixture.steps["delivery-fetch"].classList.contains("is-done"), false);
    assert.equal(fixture.steps["delivery-fetch"].classList.contains("is-error"), false);
    assert.equal(fixture.elements["error-card"].textContent, "clip job processing: processing service unavailable: Retry after rendering workers recover");
    assert.equal(fixture.elements["error-card"].textContent.includes("fixture-owner-token"), false);
    assert.equal(fixture.elements["error-card"].textContent.includes("Traceback"), false);
    assert.equal(fixture.elements["error-card"].innerHTML, "");
    assert.equal(fixture.elements["results"].innerHTML, "");
  } finally {
    fixture.restore();
  }
}

async function testUiDeliveredWorkflowRendering() {
  let advanceCalls = 0;
  let resultCalls = 0;
  const fetchImpl = async (url) => {
    if (url.endsWith("/uploads")) {
      return response(201, { source_uri: "gs://bucket/raw.mov", filename: "raw.mov", content_type: "video/quicktime", upload: { method: "PUT", url: "https://storage.example/session", headers: {} } });
    }
    if (url === "https://storage.example/session") {
      return response(200);
    }
    if (url.endsWith("/jobs")) {
      return response(201, { job_id: "job-ui-delivered", owner_id: "owner-browser", state: "created", source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" }, highlights: [] });
    }
    if (url.endsWith("/jobs/job-ui-delivered/advance")) {
      advanceCalls += 1;
      return response(200, { job_id: "job-ui-delivered", owner_id: "owner-browser", state: advanceCalls === 1 ? "transcribed" : "delivered", source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" }, highlights: [] });
    }
    if (url.endsWith("/jobs/job-ui-delivered/result?owner_id=owner-browser")) {
      resultCalls += 1;
      return response(200, {
        job: { job_id: "job-ui-delivered", owner_id: "owner-browser", state: "delivered", source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" }, highlights: [] },
        delivery: { clip_assets: [], full_text_output: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1, download_url: "https://storage.example/full-text.json?token=ui" }, highlight_text_outputs: [] },
        source_video: null
      });
    }
    return response(404, { error: "not found" });
  };
  const fixture = makeUiFixture(fetchImpl);
  try {
    fixture.elements["clip-form"].dispatch("submit", { preventDefault: () => {} });
    await waitFor("delivered results", () => fixture.submit.disabled === false && fixture.elements["results"].innerHTML.indexOf("Tight summary") >= 0);
    assert.equal(advanceCalls, 2);
    assert.equal(resultCalls, 1);
    assert.equal(fixture.steps["job-process"].classList.contains("is-done"), true);
    assert.equal(fixture.steps["delivery-fetch"].classList.contains("is-done"), true);
    assert.equal(fixture.elements["error-card"].hidden, true);
    assert.equal(fixture.elements["error-card"].textContent, "");
    assert.equal(fixture.elements["active-job-id"].textContent, "job-ui-delivered");
  } finally {
    fixture.restore();
  }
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
      full_text_output: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1, download_url: "https://storage.example/full-text.json?token=a&owner=owner-browser" },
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
  assert.match(target.innerHTML, /href="https:\/\/storage\.example\/full-text\.json\?token=a&amp;owner=owner-browser"/);
  assert.match(target.innerHTML, /download="job-123-transcript-metadata\.json"/);
  assert.match(target.innerHTML, />Download transcript\/metadata<\/a>/);
  assert.match(target.innerHTML, /Tight summary/);
  assert.match(target.innerHTML, /Full transcript/);
}

async function testClipDownloadCaptionPairing() {
  const target = {
    className: "",
    innerHTML: "",
    querySelectorAll: () => []
  };
  app.renderResults(target, {
    job: {
      job_id: "job-paired",
      state: "delivered",
      source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" },
      highlights: [{
        highlight_id: "highlight-1",
        title: "Opening hook",
        reason: "Strong first beat",
        source_range: { start_ms: 1000, end_ms: 9000 }
      }]
    },
    delivery: {
      clip_assets: [{
        highlight_id: "highlight-1",
        filename: "opening-hook.mp4",
        download_url: "https://storage.example/opening-hook.mp4?token=abc",
        byte_size: 1000,
        video_codec: "h264",
        audio_codec: "aac",
        source_range: { start_ms: 1000, end_ms: 9000 }
      }],
      full_text_output: {
        transcript_text: "Full transcript",
        summary: "Tight summary",
        segment_count: 1,
        download_url: "https://storage.example/full-text.json?token=full"
      },
      highlight_text_outputs: [{
        highlight_id: "highlight-1",
        by_platform: {
          tiktok: {
            platform_id: "tiktok",
            headline: "Opening headline",
            caption: "Post this hook",
            tags: ["#clip"]
          }
        }
      }]
    },
    source_video: null
  });

  assert.match(
    target.innerHTML,
    /<section class="delivery-card">[\s\S]*Opening hook[\s\S]*Strong first beat[\s\S]*opening-hook\.mp4[\s\S]*>Download clip<\/a>[\s\S]*tiktok[\s\S]*Opening headline[\s\S]*Post this hook[\s\S]*#clip[\s\S]*<\/section>/
  );
  assert.doesNotMatch(target.innerHTML, /Platform highlight copy/);
  assert.match(target.innerHTML, />Download transcript\/metadata<\/a>/);
  assert.match(target.innerHTML, /Full transcript/);
}


async function testCaptionTemplateApiContracts() {
  const calls = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (options.method === "GET") {
      return response(200, { templates: [] });
    }
    if (options.method === "POST") {
      return response(201, { template_id: "template-1", owner_id: "owner-browser" });
    }
    if (options.method === "PUT") {
      return response(200, { template_id: "template-1", owner_id: "owner-browser" });
    }
    if (options.method === "DELETE") {
      return response(200, { deleted: true });
    }
    return response(404, { error: "not found" });
  };
  const options = {
    backendUrl: "https://backend.example/",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    fetchImpl
  };
  await app.fetchCaptionTemplates(options);
  await app.createCaptionTemplate(options, {
    display_name: " High energy ",
    platform_label: " TikTok ",
    display_label: " Hook ",
    caption_style_prompt: " Write one caption. "
  });
  await app.updateCaptionTemplate(options, "template-1", {
    display_name: "Calm recap",
    platform_label: "Newsletter",
    display_label: "Recap",
    caption_style_prompt: "Write calmly."
  });
  await app.deleteCaptionTemplate(options, "template-1");

  assert.equal(calls[0].url, "https://backend.example/caption-templates?owner_id=owner-browser");
  assert.equal(calls[0].options.method, "GET");
  assert.equal(calls[1].url, "https://backend.example/caption-templates");
  assert.equal(calls[1].options.method, "POST");
  assert.deepEqual(JSON.parse(calls[1].options.body), {
    owner_id: "owner-browser",
    display_name: "High energy",
    platform_label: "TikTok",
    display_label: "Hook",
    caption_style_prompt: "Write one caption."
  });
  assert.equal(calls[2].url, "https://backend.example/caption-templates/template-1?owner_id=owner-browser");
  assert.equal(calls[2].options.method, "PUT");
  assert.equal(calls[3].url, "https://backend.example/caption-templates/template-1?owner_id=owner-browser");
  assert.equal(calls[3].options.method, "DELETE");
  assert.equal(calls.every((call) => call.options.headers.Authorization === "Bearer fixture-owner-token"), true);

  await rejectsStage("auth", () => app.fetchCaptionTemplates(Object.assign({}, options, {
    fetchImpl: async () => response(401, { error: "owner authentication required", message: "fixture-owner-token" })
  })));
}

async function testSettingsTemplateCrudUx() {
  const calls = [];
  let failNextDelete = true;
  let templates = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/caption-templates") && options.method === "POST") {
      const body = JSON.parse(options.body);
      templates = [Object.assign({ template_id: "template-created", owner_id: "owner-browser", created_at: "created-at" }, body)];
      return response(201, templates[0]);
    }
    if (url.endsWith("/caption-templates/template-created?owner_id=owner-browser") && options.method === "PUT") {
      const body = JSON.parse(options.body);
      templates = [Object.assign({}, templates[0], body, { template_id: "template-created", owner_id: "owner-browser", updated_at: "updated-at" })];
      return response(200, templates[0]);
    }
    if (url.endsWith("/caption-templates/template-created?owner_id=owner-browser") && options.method === "DELETE") {
      if (failNextDelete) {
        failNextDelete = false;
        return response(503, { error: "template store unavailable", message: "try again later" });
      }
      templates = [];
      return response(200, { deleted: true });
    }
    if (url.endsWith("/caption-templates?owner_id=owner-browser") && options.method === "GET") {
      return response(200, { templates });
    }
    return response(404, { error: "not found" });
  };
  const fixture = makeUiFixture(fetchImpl, { captionTemplateList: makeTemplateListElement() });
  try {
    fixture.elements["caption-template-name"].value = "High energy";
    fixture.elements["caption-template-platform"].value = "TikTok";
    fixture.elements["caption-template-display-label"].value = "Hook caption";
    fixture.elements["caption-template-prompt"].value = "Write one energetic caption.";
    fixture.elements["save-caption-template"].dispatch("click");
    await waitFor("template list render", () => fixture.elements["caption-template-list"].innerHTML.indexOf("High energy") >= 0);

    assert.equal(calls[0].url, "https://backend.example/caption-templates");
    assert.equal(calls[0].options.method, "POST");
    assert.equal(JSON.parse(calls[0].options.body).caption_style_prompt, "Write one energetic caption.");
    assert.equal(calls[1].url, "https://backend.example/caption-templates?owner_id=owner-browser");
    assert.equal(calls[1].options.method, "GET");
    assert.match(fixture.elements["job-template-list"].innerHTML, /template-created/);
    assert.match(fixture.elements["job-template-list"].innerHTML, /High energy/);
    assert.equal(Object.values(fixture.storageData).some((value) => String(value).includes("Write one energetic caption")), false);
    assert.equal(fixture.elements["save-caption-template"].textContent, "Create template");
    assert.equal(fixture.elements["caption-template-prompt"].value, "");

    const editButtons = fixture.elements["caption-template-list"].querySelectorAll("[data-edit-template]");
    assert.equal(editButtons.length, 1);
    editButtons[0].dispatch("click");
    assert.equal(fixture.elements["caption-template-id"].value, "template-created");
    assert.equal(fixture.elements["caption-template-name"].value, "High energy");
    assert.equal(fixture.elements["caption-template-platform"].value, "TikTok");
    assert.equal(fixture.elements["caption-template-display-label"].value, "Hook caption");
    assert.equal(fixture.elements["caption-template-prompt"].value, "Write one energetic caption.");
    assert.equal(fixture.elements["save-caption-template"].textContent, "Update template");
    assert.equal(fixture.elements["cancel-caption-template-edit"].hidden, false);

    fixture.elements["caption-template-name"].value = "Calm recap";
    fixture.elements["caption-template-platform"].value = "Newsletter";
    fixture.elements["caption-template-display-label"].value = "Recap caption";
    fixture.elements["caption-template-prompt"].value = "Write calmly.";
    fixture.elements["save-caption-template"].dispatch("click");
    await waitFor("template list update", () => fixture.elements["caption-template-list"].innerHTML.indexOf("Calm recap") >= 0);

    assert.equal(calls[2].url, "https://backend.example/caption-templates/template-created?owner_id=owner-browser");
    assert.equal(calls[2].options.method, "PUT");
    assert.deepEqual(JSON.parse(calls[2].options.body), {
      owner_id: "owner-browser",
      display_name: "Calm recap",
      platform_label: "Newsletter",
      display_label: "Recap caption",
      caption_style_prompt: "Write calmly."
    });
    assert.equal(calls[3].url, "https://backend.example/caption-templates?owner_id=owner-browser");
    assert.equal(calls[3].options.method, "GET");
    assert.match(fixture.elements["job-template-list"].innerHTML, /template-created/);
    assert.match(fixture.elements["job-template-list"].innerHTML, /Calm recap/);
    assert.doesNotMatch(fixture.elements["job-template-list"].innerHTML, /High energy/);
    assert.equal(fixture.elements["save-caption-template"].textContent, "Create template");
    assert.equal(fixture.elements["caption-template-id"].value, "");

    const deleteButtons = fixture.elements["caption-template-list"].querySelectorAll("[data-delete-template]");
    assert.equal(deleteButtons.length, 1);
    deleteButtons[0].dispatch("click");
    await waitFor("template delete error", () => fixture.elements["caption-template-error"].hidden === false);
    assert.equal(calls[4].url, "https://backend.example/caption-templates/template-created?owner_id=owner-browser");
    assert.equal(calls[4].options.method, "DELETE");
    assert.match(fixture.elements["caption-template-error"].textContent, /caption template request: template store unavailable: try again later/);
    assert.match(fixture.elements["caption-template-list"].innerHTML, /Calm recap/);
    assert.match(fixture.elements["job-template-list"].innerHTML, /template-created/);

    deleteButtons[0].dispatch("click");
    await waitFor("template list delete", () => fixture.elements["caption-template-list"].innerHTML.indexOf("No backend caption templates") >= 0);
    assert.equal(calls[5].url, "https://backend.example/caption-templates/template-created?owner_id=owner-browser");
    assert.equal(calls[5].options.method, "DELETE");
    assert.equal(calls[6].url, "https://backend.example/caption-templates?owner_id=owner-browser");
    assert.equal(calls[6].options.method, "GET");
    assert.match(fixture.elements["job-template-list"].innerHTML, /Default platform captions will be generated/);
    assert.doesNotMatch(fixture.elements["job-template-list"].innerHTML, /template-created/);
  } finally {
    fixture.restore();
  }
}

async function testCaptionTemplateResultPairing() {
  const target = {
    className: "",
    innerHTML: "",
    querySelectorAll: () => []
  };
  app.renderResults(target, {
    job: {
      job_id: "job-template-result",
      state: "delivered",
      source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" },
      highlights: [{
        highlight_id: "highlight-1",
        title: "Opening hook",
        reason: "Strong first beat",
        source_range: { start_ms: 1000, end_ms: 9000 }
      }]
    },
    delivery: {
      clip_assets: [{
        highlight_id: "highlight-1",
        filename: "opening-hook.mp4",
        download_url: "https://storage.example/opening-hook.mp4?token=abc",
        byte_size: 1000,
        video_codec: "h264",
        audio_codec: "aac",
        source_range: { start_ms: 1000, end_ms: 9000 }
      }],
      full_text_output: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1 },
      highlight_text_outputs: [{
        highlight_id: "highlight-1",
        by_platform: {},
        by_caption_template: {
          "template-fast": {
            template_id: "template-fast",
            template_name: "Fast hook",
            platform_label: "TikTok",
            display_label: "Hook caption",
            caption: "Post this template caption"
          }
        }
      }]
    },
    source_video: null
  });

  assert.match(
    target.innerHTML,
    /<section class="delivery-card">[\s\S]*opening-hook\.mp4[\s\S]*>Download clip<\/a>[\s\S]*TikTok[\s\S]*Hook caption[\s\S]*Post this template caption[\s\S]*Template: Fast hook[\s\S]*<\/section>/
  );
  assert.doesNotMatch(target.innerHTML, /No captions returned/);
}
async function testPreviousResultsStaySeparateFromCurrentOutput() {
  const calls = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/jobs?owner_id=owner-browser")) {
      return response(200, {
        jobs: [{ job_id: "job-archive", filename: "archive.mp4", duration_ms: 42000, content_type: "video/mp4", clip_count: 1, completed_at: "2026-08-30T12:00:00Z" }]
      });
    }
    if (url.endsWith("/jobs/job-archive/result?owner_id=owner-browser")) {
      return response(200, {
        job: {
          job_id: "job-archive",
          state: "delivered",
          source: { filename: "archive.mp4", duration_ms: 42000, content_type: "video/mp4" },
          highlights: [{ highlight_id: "highlight-archive", title: "Archive hook", reason: "Worth reposting", source_range: { start_ms: 2000, end_ms: 7000 } }]
        },
        delivery: {
          clip_assets: [{ highlight_id: "highlight-archive", filename: "archive-hook.mp4", download_url: "https://storage.example/archive-hook.mp4", byte_size: 2048, video_codec: "h264", audio_codec: "aac", source_range: { start_ms: 2000, end_ms: 7000 } }],
          full_text_output: { transcript_text: "Archived transcript", summary: "Archived summary", segment_count: 1 },
          highlight_text_outputs: [{ highlight_id: "highlight-archive", by_platform: { tiktok: { platform_id: "tiktok", headline: "Archive headline", caption: "Archived caption", tags: ["#archive"] } } }]
        },
        source_video: null
      });
    }
    return response(404, { error: "not found" });
  };

  const fixture = makeUiFixture(fetchImpl, { libraryJobId: "job-archive" });
  try {
    fixture.elements["results"].innerHTML = "Current result stays put";
    fixture.elements["load-library"].dispatch("click");
    await waitFor("library render", () => fixture.elements["library"].innerHTML.indexOf("archive.mp4") >= 0);
    fixture.libraryButton.dispatch("click");
    await waitFor("previous result render", () => fixture.elements["previous-results"].innerHTML.indexOf("Archived caption") >= 0);

    assert.equal(calls[0].url, "https://backend.example/jobs?owner_id=owner-browser");
    assert.equal(calls[0].options.headers.Authorization, "Bearer fixture-owner-token");
    assert.equal(calls[1].url, "https://backend.example/jobs/job-archive/result?owner_id=owner-browser");
    assert.equal(fixture.elements["results"].innerHTML, "Current result stays put");
    assert.match(fixture.elements["previous-results"].innerHTML, /archive-hook\.mp4/);
    assert.match(fixture.elements["previous-results"].innerHTML, /Archived transcript/);
    assert.equal(fixture.elements["error-card"].hidden, true);
  } finally {
    fixture.restore();
  }
}

async function testRenderUnavailableFullTextDownload() {
  const unavailableCases = [
    { label: "null", artifact: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1, download_url: null } },
    { label: "blank", artifact: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1, download_url: "   " } },
    { label: "internal", artifact: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1, uri: "gs://private-bucket/full-text.json", download_url: "gs://private-bucket/full-text.json" } }
  ];
  unavailableCases.forEach((testCase) => {
    const target = {
      className: "",
      innerHTML: "",
      querySelectorAll: () => []
    };
    app.renderResults(target, {
      job: {
        job_id: "job-123",
        state: "delivered",
        source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" },
        highlights: []
      },
      delivery: {
        clip_assets: [],
        full_text_output: testCase.artifact,
        highlight_text_outputs: []
      },
      source_video: null
    });

    assert.match(target.innerHTML, /Transcript\/metadata download unavailable/);
    assert.match(target.innerHTML, /Tight summary/);
    assert.match(target.innerHTML, /Full transcript/);
    assert.doesNotMatch(target.innerHTML, /Download transcript\/metadata<\/a>/);
    assert.doesNotMatch(target.innerHTML, /href=/);
    assert.doesNotMatch(target.innerHTML, /gs:\/\/private-bucket/);
  });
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
  await testTimelineMarkup();
  await testViewNavigationContract();
  await testSettingsPersistenceAndAccessPrompts();
  await testPayloadBuilders();
  await testWorkflowContract();
  await testFailedAdvanceIsTerminal();
  await testFailedCreatedJobIsTerminal();
  await testBlankFailureReasonUsesGenericMessage();
  await testUiProcessingFailureRendering();
  await testUiDeliveredWorkflowRendering();
  await testRenderDownloadLinks();
  await testClipDownloadCaptionPairing();
  await testCaptionTemplateApiContracts();
  await testSettingsTemplateCrudUx();
  await testCaptionTemplateResultPairing();
  await testPreviousResultsStaySeparateFromCurrentOutput();
  await testLibraryFetchRenderAndUnavailableSource();
  await testRenderUnavailableFullTextDownload();
  await testSafeErrorStages();
  console.log("web console contract smoke passed");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
