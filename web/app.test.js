"use strict";

const assert = require("node:assert/strict");
const app = require("./app.js");
const DIRECT_API_BASE_URL = "https://us-central1-grand-wizard-ai-clipper.cloudfunctions.net/api";

function response(status, payload) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => payload === undefined ? "" : JSON.stringify(payload)
  };
}

function blobResponse(status, blob, headers = {}) {
  const normalizedHeaders = Object.fromEntries(Object.entries(headers).map(([key, value]) => [key.toLowerCase(), value]));
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: {
      get: (name) => normalizedHeaders[String(name).toLowerCase()] || ""
    },
    blob: async () => blob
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


function assertProgressTransition(progressEvents, step) {
  const activeIndex = progressEvents.findIndex(([eventStep, state]) => eventStep === step && state === "active");
  const doneIndex = progressEvents.findIndex(([eventStep, state]) => eventStep === step && state === "done");
  assert.notEqual(activeIndex, -1, step + " should become active");
  assert.notEqual(doneIndex, -1, step + " should complete");
  assert.ok(activeIndex < doneIndex, step + " should become active before completion");
}


async function testViewNavigationContract() {
  assert.equal(app.currentViewFromHash(""), "accounts");
  assert.equal(app.currentViewFromHash("#accounts"), "accounts");
  assert.equal(app.currentViewFromHash("#previous-clips"), "previous-clips");
  assert.equal(app.currentViewFromHash("#/settings"), "settings");
  assert.equal(app.currentViewFromHash("#unknown"), "accounts");

  let focusedPanel = "";
  const viewNames = ["accounts", "current-job", "previous-clips", "settings"];
  const panels = viewNames.map((name) => makeElement({
    attributes: { "data-view-panel": name },
    focus: () => { focusedPanel = name; }
  }));
  const links = viewNames.map((name) => makeElement({
    attributes: { "data-view-link": name }
  }));
  const shell = makeElement();
  const document = {
    getElementById: (id) => id === "app-shell" ? shell : null,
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
  assert.equal(panels[2].hidden, false);
  assert.equal(panels[2].classList.contains("is-active"), true);
  assert.equal(links[2].classList.contains("is-active"), true);
  assert.equal(links[2].attributes["aria-current"], "page");
  assert.equal(Object.prototype.hasOwnProperty.call(links[0].attributes, "aria-current"), false);
  assert.equal(focusedPanel, "previous-clips");
  assert.equal(shell.classList.contains("is-account-home"), false);

  assert.equal(app.showView(document, "accounts", false), "accounts");
  assert.equal(shell.classList.contains("is-account-home"), true);
}

async function testSettingsPersistenceAndAccessPrompts() {
  const fixture = makeUiFixture(async () => response(500), {
    ownerToken: "",
    ownerId: "",
    accountId: ""
  });

  assert.equal(app.loadSettings({ getItem: () => "" }).backendUrl, DIRECT_API_BASE_URL);
  try {
    assert.equal(fixture.elements["current-setup-prompt"].hidden, false);
    assert.equal(fixture.elements["library-setup-prompt"].hidden, false);

    fixture.elements["owner-token"].value = "firebase-id-token";
    fixture.elements["owner-id"].value = "owner-browser";
    fixture.elements["account-id"].value = "chef-clips";
    fixture.elements["account-id"].dispatch("input");
    fixture.elements["save-settings"].dispatch("click");

    assert.equal(Object.prototype.hasOwnProperty.call(fixture.storageData, "grandWizard.backendUrl"), false);
    assert.equal(Object.prototype.hasOwnProperty.call(fixture.storageData, "grandWizard.ownerToken"), false);
    assert.equal(fixture.storageData["grandWizard.ownerId"], "owner-browser");
    assert.equal(fixture.storageData["grandWizard.accountId"], "chef-clips");
    assert.equal(fixture.elements["current-setup-prompt"].hidden, true);
    assert.equal(fixture.elements["library-setup-prompt"].hidden, true);
    assert.equal(fixture.elements["settings-state"].textContent, "Saved locally");

    fixture.elements["clear-settings"].dispatch("click");
    assert.equal(fixture.elements["owner-token"].value, "firebase-id-token");
    assert.equal(fixture.elements["owner-id"].value, "owner-browser");
    assert.equal(fixture.elements["account-id"].value, "default");
    assert.equal(fixture.elements["current-setup-prompt"].hidden, true);
    assert.equal(fixture.elements["library-setup-prompt"].hidden, true);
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


function makeAccountFolderListElement() {
  const target = makeElement();
  let html = "";
  let buttons = [];
  Object.defineProperty(target, "innerHTML", {
    configurable: true,
    get: () => html,
    set: (value) => {
      html = String(value);
      const pattern = /data-account-folder="([^"]+)"/g;
      buttons = [];
      let match = pattern.exec(html);
      while (match) {
        buttons.push(makeElement({ attributes: { "data-account-folder": match[1] } }));
        match = pattern.exec(html);
      }
    }
  });
  target.querySelectorAll = (selector) => selector === "[data-account-folder]" ? buttons : [];
  target.buttonFor = (accountId) => buttons.find((button) => button.attributes["data-account-folder"] === accountId);
  return target;
}

function presetCatalog() {
  const styles = [
    { style_id: "clean-insight", display_name: "Clean Insight", description: "One clear takeaway", min_duration_ms: 30000, max_duration_ms: 60000, layout: "speaker", pacing: "natural" },
    { style_id: "fast-insight", display_name: "Fast Insight", description: "A complete fast insight", min_duration_ms: 20000, max_duration_ms: 45000, layout: "speaker", pacing: "tight" },
    { style_id: "source-original", display_name: "Source original", description: "Original framing", min_duration_ms: 30000, max_duration_ms: 90000, layout: "source", pacing: "natural" }
  ];
  return {
    presets: styles.map((style, index) => ({
      preset_id: ["instagram-clean-insight", "tiktok-fast-insight", "source-original"][index],
      display_name: ["IG Clean Insight", "TikTok Fast Insight", "Source original"][index],
      platform_id: ["instagram_reels", "tiktok", "x"][index],
      video_style: style, subtitle_style: "clean", caption_style_prompt: "Write a clear takeaway.",
      max_caption_chars: 400, caption_template_id: null, is_builtin: true
    })),
    video_styles: styles,
    subtitle_styles: [{ style_id: "clean", display_name: "Clean", description: "Readable subtitles" }],
    default_preset_ids: ["instagram-clean-insight", "tiktok-fast-insight"]
  };
}

function makePresetListElement() {
  const target = makeElement();
  let html = "";
  let inputs = [];
  Object.defineProperty(target, "innerHTML", {
    get: () => html,
    set: (value) => {
      html = String(value);
      inputs = Array.from(html.matchAll(/<input type="checkbox" name="publishing-preset" value="([^"]+)"([^>]*)>/g), (match) =>
        makeElement({ value: match[1], checked: match[2].includes(" checked"), disabled: match[2].includes(" disabled") }));
    }
  });
  target.querySelectorAll = (selector) => selector === "input[name=\"publishing-preset\"]" ? inputs : [];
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
    "account-id": makeElement({ value: "default" }),
    "account-name": makeElement(),
    "account-niche": makeElement(),
    "load-accounts": makeElement(),
    "create-account": makeElement(),
    "account-error": makeElement({ hidden: true }),
    "home-account-name": makeElement(),
    "home-account-niche": makeElement(),
    "home-create-account": makeElement(),
    "home-account-error": makeElement({ hidden: true }),
    "account-folder-list": makeAccountFolderListElement(),
    "account-folder-count": makeElement(),
    "save-settings": makeElement({ textContent: "Save locally" }),
    "clear-settings": makeElement(),
    "settings-state": makeElement({ textContent: "Stored locally" }),
    "current-setup-prompt": makeElement({ hidden: true }),
    "library-setup-prompt": makeElement({ hidden: true }),
    "active-job-id": makeElement({ textContent: "Not started" }),
    "clip-form": makeElement(),
    "video-file": makeElement({ files: [makeFile()] }),
    "source-url": makeElement(),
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
    "global-search": makeElement(),
    "recent-work-list": makeElement(),
    "library-count": makeElement(),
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
    "job-preset-list": makePresetListElement(),
    "job-preset-error": makeElement({ hidden: true }),
    "reload-job-presets": makeElement(),
    "publishing-preset-list": makeElement(),
    "publishing-preset-form": makeElement(),
    "publishing-preset-id": makeElement(),
    "publishing-preset-name": makeElement(),
    "publishing-preset-platform": makeElement({ value: "instagram_reels" }),
    "publishing-preset-video-style": makeElement({ value: "clean-insight" }),
    "publishing-preset-subtitle-style": makeElement({ value: "clean" }),
    "publishing-preset-style-description": makeElement(),
    "publishing-preset-template": makeElement(),
    "publishing-preset-prompt": makeElement(),
    "publishing-preset-max-chars": makeElement({ value: "400" }),
    "publishing-preset-error": makeElement({ hidden: true }),
    "save-publishing-preset": makeElement(),
    "cancel-publishing-preset-edit": makeElement(),
    "load-publishing-presets": makeElement()
  };
  elements["publishing-preset-form"].reset = () => {
    ["id", "name", "template", "prompt"].forEach((key) => { elements["publishing-preset-" + key].value = ""; });
    elements["publishing-preset-platform"].value = "instagram_reels";
    elements["publishing-preset-max-chars"].value = "400";
  };
  const document = {
    getElementById: (id) => elements[id],
    querySelector: (selector) => selector === "#clip-form .submit-button" ? submit : null,
    querySelectorAll: () => []
  };
  const originalFetch = global.fetch;
  const originalStorage = global.localStorage;
  const originalLocation = global.location;
  global.fetch = (url, request) => url.includes("/publishing-presets?") && request.method === "GET"
    ? (options.catalogFetch ? options.catalogFetch(url, request) : Promise.resolve(response(200, presetCatalog())))
    : fetchImpl(url, request);
  global.localStorage = storage;
  global.location = { hash: options.hash || "" };
  app.init(document);
  elements["backend-url"].value = options.backendUrl == null ? "https://backend.example" : options.backendUrl;
  elements["owner-token"].value = options.ownerToken == null ? "fixture-owner-token" : options.ownerToken;
  elements["owner-id"].value = options.ownerId == null ? "owner-browser" : options.ownerId;
  elements["account-id"].value = options.accountId == null ? "default" : options.accountId;
  return {
    document,
    elements,
    steps,
    submit,
    storageData,
    storage,
    libraryButton,
    loadPresets: async () => {
      elements["reload-job-presets"].dispatch("click");
      await waitFor("preset catalog", () => elements["job-preset-list"].querySelectorAll("input[name=\"publishing-preset\"]").some((input) => !input.disabled));
    },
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
    account_id: "default",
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
    publishingPresetIds: ["tiktok-fast-insight", "instagram-clean-insight"],
    session: {
      upload_session_id: "upload-session-123",
      source_uri: "gs://bucket/uploads/owner/upload-session-123/stored.mov",
      filename: "stored.mov",
      content_type: "video/quicktime"
    }
  }), {
    owner_id: "owner-browser",
    account_id: "default",
    source_uri: "gs://bucket/uploads/owner/upload-session-123/stored.mov",
    upload_session_id: "upload-session-123",
    filename: "stored.mov",
    duration_ms: 90000,
    content_type: "video/quicktime",
    publishing_preset_ids: ["tiktok-fast-insight", "instagram-clean-insight"]
  });
  assert.deepEqual(app.buildJobPayload({
    ownerId: "owner-browser",
    file,
    contentType: "video/mp4",
    durationMs: 90000,
    publishingPresetIds: [" tiktok-fast-insight ", "", "instagram-clean-insight"],
    session: {
      source_uri: "gs://bucket/stored.mov",
      filename: "stored.mov",
      content_type: "video/mp4"
    }
  }).publishing_preset_ids, ["tiktok-fast-insight", "instagram-clean-insight"]);
  assert.deepEqual(app.buildJobPayload({
    ownerId: "owner-browser",
    accountId: "chef-clips",
    durationMs: NaN,
    publishingPresetIds: ["source-original"],
    session: {
      upload_session_id: "source-link-123",
      source_uri: "gs://bucket/source-link.mp4",
      filename: "source-link.mp4",
      content_type: "video/mp4",
      duration_ms: 125000
    }
  }), {
    owner_id: "owner-browser",
    account_id: "chef-clips",
    source_uri: "gs://bucket/source-link.mp4",
    upload_session_id: "source-link-123",
    filename: "source-link.mp4",
    duration_ms: 125000,
    content_type: "video/mp4",
    publishing_preset_ids: ["source-original"]
  });
}

async function testWorkflowContract() {
  const calls = [];
  assert.equal(app.buildUploadPayload({ ownerId: "owner-browser", accountId: "chef-clips", file: makeFile(), contentType: "video/mp4", durationMs: 90000 }).account_id, "chef-clips");
  const file = makeFile();
  let advanceCalls = 0;
  const progressEvents = [];
  const timelineEvents = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/uploads")) {
      return response(201, {
        account_id: "default",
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
        account_id: "default",
        source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" },
        highlights: [{ highlight_id: "highlight-1", title: "Opening hook", reason: "Strong first beat", source_range: { start_ms: 1000, end_ms: 9000 } }]
      });
    }
    if (url.endsWith("/jobs/job-123/advance")) {
      advanceCalls += 1;
      timelineEvents.push(["advance", "delivered"]);
      return response(200, {
        job_id: "job-123",
        owner_id: "owner-browser",
        account_id: "default",
        state: "delivered",
        source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" },
        highlights: [{ highlight_id: "highlight-1", title: "Opening hook", reason: "Strong first beat", source_range: { start_ms: 1000, end_ms: 9000 } }]
      });
    }
    if (url.endsWith("/jobs/job-123/result?owner_id=owner-browser&account_id=default")) {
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
    publishingPresetIds: ["tiktok-fast-insight", "instagram-clean-insight"],
    fetchImpl,
    progress: (step, state) => {
      progressEvents.push([step, state]);
      timelineEvents.push(["progress", step, state]);
    }
  });

  assert.equal(result.job.job_id, "job-123");
  assert.equal(result.delivery.full_text_output.summary, "Tight summary");
  assert.equal(calls.length, 5);

  const uploadSession = calls[0];
  assert.equal(uploadSession.url, "https://backend.example/uploads");
  assert.equal(uploadSession.options.method, "POST");
  assert.equal(uploadSession.options.headers.Authorization, "Bearer fixture-owner-token");
  const uploadBody = JSON.parse(uploadSession.options.body);
  assert.deepEqual(uploadBody, {
    owner_id: "owner-browser",
    account_id: "default",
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
  assert.equal(jobBody.account_id, "default");
  assert.equal(jobBody.source_uri, "gs://grand-wizard-uploads/uploads/owner-browser/upload-session-abc/match-film.mov");
  assert.equal(jobBody.upload_session_id, "upload-session-abc");
  assert.deepEqual(jobBody.publishing_preset_ids, ["tiktok-fast-insight", "instagram-clean-insight"]);

  assert.equal("platform_ids" in jobBody || "caption_template_ids" in jobBody, false);
  const firstAdvance = calls[3];
  assert.equal(firstAdvance.url, "https://backend.example/jobs/job-123/advance");
  assert.equal(firstAdvance.options.method, "POST");
  assert.deepEqual(JSON.parse(firstAdvance.options.body), { account_id: "default", auto_advance: true });

  assert.equal(calls[4].url, "https://backend.example/jobs/job-123/result?owner_id=owner-browser&account_id=default");
  assert.equal(calls[4].options.method, "GET");
  assert.equal(advanceCalls, 1);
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

async function testSourceLinkWorkflowContract() {
  const calls = [];
  const progressEvents = [];
  const sourceBlob = new Blob(["source video bytes"], { type: "video/mp4" });
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url === "https://cdn.example/source-link.mp4") {
      return blobResponse(200, sourceBlob, { "Content-Type": "video/mp4" });
    }
    if (url.endsWith("/uploads")) {
      return response(201, {
        account_id: "chef-clips",
        owner_id: "owner-browser",
        filename: "source-link.mp4",
        content_type: "video/mp4",
        byte_size: sourceBlob.size,
        duration_ms: 125000,
        upload_session_id: "source-link-abc",
        source_uri: "gs://grand-wizard-uploads/uploads/owner-browser/chef-clips/source-link-abc/source-link.mp4",
        upload: {
          method: "PUT",
          url: "https://storage-upload.example/source-link-abc",
          headers: { "Content-Type": "video/mp4" }
        }
      });
    }
    if (url === "https://storage-upload.example/source-link-abc") {
      return response(200);
    }
    if (url.endsWith("/jobs")) {
      return response(201, {
        job_id: "job-source-link",
        owner_id: "owner-browser",
        account_id: "chef-clips",
        state: "created",
        source: { filename: "source-link.mp4", duration_ms: 125000, content_type: "video/mp4" },
        highlights: []
      });
    }
    if (url.endsWith("/jobs/job-source-link/advance")) {
      return response(200, {
        job_id: "job-source-link",
        owner_id: "owner-browser",
        account_id: "chef-clips",
        state: "delivered",
        source: { filename: "source-link.mp4", duration_ms: 125000, content_type: "video/mp4" },
        highlights: []
      });
    }
    if (url.endsWith("/jobs/job-source-link/result?owner_id=owner-browser&account_id=chef-clips")) {
      return response(200, {
        job: { job_id: "job-source-link", owner_id: "owner-browser", account_id: "chef-clips", state: "delivered" },
        delivery: { clip_assets: [], full_text_output: null, highlight_text_outputs: [] },
        source_video: { filename: "source-link.mp4", content_type: "video/mp4", download_url: "https://storage.example/source-link.mp4", unavailable_reason: null }
      });
    }
    return response(404, { error: "not found" });
  };

  const result = await app.runWorkflow({
    backendUrl: "https://backend.example",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    accountId: "chef-clips",
    sourceUrl: "https://cdn.example/source-link.mp4",
    durationMs: 125000,
    publishingPresetIds: ["tiktok-fast-insight"],
    fetchImpl,
    progress: (step, state) => progressEvents.push([step, state])
  });

  assert.equal(result.job.job_id, "job-source-link");
  assert.equal(calls.length, 6);
  assert.equal(calls[0].url, "https://cdn.example/source-link.mp4");
  assert.equal(calls[0].options.method, "GET");
  assert.equal(calls[1].url, "https://backend.example/uploads");
  const uploadBody = JSON.parse(calls[1].options.body);
  assert.equal(uploadBody.owner_id, "owner-browser");
  assert.equal(uploadBody.account_id, "chef-clips");
  assert.equal(uploadBody.filename, "source-link.mp4");
  assert.equal(uploadBody.content_type, "video/mp4");
  assert.equal(uploadBody.byte_size, sourceBlob.size);
  assert.equal(uploadBody.duration_ms, 125000);
  assert.equal(calls[2].url, "https://storage-upload.example/source-link-abc");
  assert.equal(calls[2].options.body.size, sourceBlob.size);
  assert.equal(calls[3].url, "https://backend.example/jobs");
  const jobBody = JSON.parse(calls[3].options.body);
  assert.equal(jobBody.source_uri, "gs://grand-wizard-uploads/uploads/owner-browser/chef-clips/source-link-abc/source-link.mp4");
  assert.equal(jobBody.upload_session_id, "source-link-abc");
  assert.equal(jobBody.duration_ms, 125000);
  assert.equal(jobBody.content_type, "video/mp4");
  assert.deepEqual(jobBody.publishing_preset_ids, ["tiktok-fast-insight"]);
  assert.equal("platform_ids" in jobBody || "caption_template_ids" in jobBody, false);
  assert.deepEqual(JSON.parse(calls[4].options.body), { account_id: "chef-clips", auto_advance: true });
  assertProgressTransition(progressEvents, "upload-session");
  assertProgressTransition(progressEvents, "direct-upload");
  assertProgressTransition(progressEvents, "job-create");
  assertProgressTransition(progressEvents, "delivery-fetch");
}

async function testYoutubeSourceLinkWorkflowContract() {
  const calls = [];
  const progressEvents = [];
  let finishImport;
  const importResponse = new Promise((resolve) => { finishImport = resolve; });
  const resultPayload = {
    job: { job_id: "job-youtube", owner_id: "owner-browser", account_id: "chef-clips", state: "delivered" },
    delivery: { clip_assets: [], full_text_output: null, highlight_text_outputs: [] }
  };
  const publishingPresetIds = ["tiktok-fast-insight"];
  const workflow = app.runWorkflow({
    backendUrl: "https://backend.example",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    accountId: "chef-clips",
    sourceUrl: "https://youtu.be/abcdefghijk?t=45",
    file: makeFile(),
    durationMs: 1,
    publishingPresetIds,
    fetchImpl: async (url, options) => {
      calls.push({ url, options });
      if (url.endsWith("/imports/youtube")) {
        return importResponse;
      }
      if (url.endsWith("/jobs")) {
        return response(201, { job_id: "job-youtube", state: "created" });
      }
      if (url.endsWith("/jobs/job-youtube/advance")) {
        return response(200, resultPayload.job);
      }
      if (url.endsWith("/jobs/job-youtube/result?owner_id=owner-browser&account_id=chef-clips")) {
        return response(200, resultPayload);
      }
      throw new Error("YouTube must not fetch media in the browser or request an upload");
    },
    progress: (step, state, detail) => progressEvents.push([step, state, detail])
  });
  await waitFor("YouTube import request", () => calls.length === 1);
  publishingPresetIds.splice(0, 1, "source-original");
  assert.equal(calls[0].url, "https://backend.example/imports/youtube");
  assert.equal(calls[0].options.headers.Authorization, "Bearer fixture-owner-token");
  assert.deepEqual(JSON.parse(calls[0].options.body), {
    owner_id: "owner-browser", account_id: "chef-clips", source_url: "https://youtu.be/abcdefghijk?t=45"
  });
  assert.equal(progressEvents.some(([, state]) => state === "done"), false);
  assert.equal(progressEvents.some(([, , detail]) => /%/.test(detail || "")), false);
  finishImport(response(201, {
    upload_session_id: "youtube-session",
    owner_id: "owner-browser",
    account_id: "chef-clips",
    source_uri: "gs://bucket/uploads/owner-browser/chef-clips/youtube-session/video.mp4",
    filename: "video.mp4",
    content_type: "video/mp4",
    byte_size: 5000,
    duration_ms: 125000
  }));
  assert.deepEqual(await workflow, resultPayload);
  assert.equal(calls.length, 4);
  const jobBody = JSON.parse(calls[1].options.body);
  assert.equal(jobBody.source_uri, "gs://bucket/uploads/owner-browser/chef-clips/youtube-session/video.mp4");
  assert.equal(jobBody.duration_ms, 125000);
  assert.equal(jobBody.filename, "video.mp4");
  assert.equal(jobBody.account_id, "chef-clips");
  assert.deepEqual(jobBody.publishing_preset_ids, ["tiktok-fast-insight"]);
  assert.deepEqual(JSON.parse(calls[2].options.body), { account_id: "chef-clips", auto_advance: true });
  assertProgressTransition(progressEvents, "upload-session");
  assertProgressTransition(progressEvents, "job-process");
  assertProgressTransition(progressEvents, "delivery-fetch");
}

async function testSourceSelectionIgnoresStaleFileMetadata() {
  const videos = [];
  const originalDocument = global.document;
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;
  const fixture = makeUiFixture(async () => response(404, { error: "not found" }));
  global.document = { createElement: () => { const video = {}; videos.push(video); return video; } };
  URL.createObjectURL = () => "blob:source-metadata";
  URL.revokeObjectURL = () => {};
  try {
    const input = fixture.elements["source-url"];
    const fileInput = fixture.elements["video-file"];
    const duration = fixture.elements["duration-seconds"];
    const contentType = fixture.elements["content-type"];
    fileInput.dispatch("change");
    input.value = "https://www.youtube.com/shorts/abcdefghijk";
    input.dispatch("input");
    const sourceState = fixture.elements["metadata-state"].textContent;
    videos[0].duration = 61;
    videos[0].onloadedmetadata();
    videos[0].onerror();
    assert.equal(duration.value, "");
    assert.equal(duration.disabled, true);
    assert.equal(contentType.value, "");
    assert.equal(contentType.disabled, true);
    assert.equal(fixture.elements["metadata-state"].textContent, sourceState);
    assert.equal(fixture.elements["metadata-state"].classList.contains("is-warn"), false);

    fileInput.files = [makeFile({ name: "new-source.mp4", type: "video/mp4" })];
    fileInput.dispatch("change");
    assert.equal(input.value, "");
    assert.equal(duration.disabled, false);
    assert.equal(contentType.disabled, false);
    assert.equal(contentType.value, "video/mp4");
    videos[0].onloadedmetadata();
    assert.equal(duration.value, "");
    videos[1].duration = 12.5;
    videos[1].onloadedmetadata();
    assert.equal(duration.value, "12.5");
    assert.equal(fixture.elements["metadata-state"].classList.contains("is-good"), true);
  } finally {
    fixture.restore();
    global.document = originalDocument;
    URL.createObjectURL = originalCreateObjectURL;
    URL.revokeObjectURL = originalRevokeObjectURL;
  }
}

async function testYoutubeImportFailureDoesNotCreateJob() {
  const calls = [];
  let finishImport;
  const importResponse = new Promise((resolve) => { finishImport = resolve; });
  const fixture = makeUiFixture(async (url) => {
    calls.push(url);
    return importResponse;
  });
  try {
    await fixture.loadPresets();
    fixture.elements["source-url"].value = "https://www.youtube.com/watch?v=abcdefghijk";
    fixture.elements["source-url"].dispatch("input");
    fixture.elements["clip-form"].dispatch("submit", { preventDefault: () => {} });
    assert.equal(fixture.submit.disabled, true);
    await waitFor("pending import", () => calls.length === 1);
    assert.equal(calls[0], "https://backend.example/imports/youtube");
    finishImport(response(422, { error: "This video is not available for import." }));
    await waitFor("import error displayed", () => !fixture.submit.disabled && !fixture.elements["error-card"].hidden);
    assert.equal(calls.length, 1);
    assert.match(fixture.elements["error-card"].textContent, /This video is not available for import/);
    assert.equal(fixture.steps["upload-session"].classList.contains("is-error"), true);
    assert.equal(fixture.steps["job-create"].classList.contains("is-active"), false);
    assert.equal(fixture.steps["job-create"].classList.contains("is-done"), false);
    assert.equal(fixture.elements["results"].innerHTML, "");
  } finally {
    fixture.restore();
  }
}

async function testDirectUploadUsesXhrProgressAndTimeout() {
  const previousXhr = global.XMLHttpRequest;
  const sent = [];
  const file = makeFile({ size: 1024 });
  class FakeUploadRequest {
    constructor() {
      this.upload = {};
      this.headers = {};
      sent.push(this);
    }
    open(method, url, async) {
      this.method = method;
      this.url = url;
      this.async = async;
    }
    setRequestHeader(name, value) {
      this.headers[name] = value;
    }
    send(body) {
      this.body = body;
      this.upload.onprogress({ loaded: 256, total: 1024, lengthComputable: true });
      this.upload.onprogress({ loaded: 768, total: 1024, lengthComputable: true });
      this.status = 200;
      this.onload();
    }
  }
  try {
    global.XMLHttpRequest = FakeUploadRequest;
    const progressEvents = [];
    await app.uploadBytesDirectly(global.fetch, {
      method: "PUT",
      url: "https://storage-upload.example/session-progress",
      headers: { "Content-Type": "video/quicktime" }
    }, file, (step, state, detail) => progressEvents.push([step, state, detail]));

    assert.equal(sent.length, 1);
    assert.equal(sent[0].method, "PUT");
    assert.equal(sent[0].url, "https://storage-upload.example/session-progress");
    assert.equal(sent[0].async, true);
    assert.equal(sent[0].timeout, 15 * 60 * 1000);
    assert.deepEqual(sent[0].headers, { "Content-Type": "video/quicktime" });
    assert.equal(sent[0].body, file);
    assert.deepEqual(progressEvents, [
      ["direct-upload", "active", "25%"],
      ["direct-upload", "active", "75%"],
      ["direct-upload", "active", "100%"]
    ]);
  } finally {
    global.XMLHttpRequest = previousXhr;
  }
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
    if (url.endsWith("/jobs/job-failed/result?owner_id=owner-browser&account_id=default")) {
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
    publishingPresetIds: ["tiktok-fast-insight"],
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
    publishingPresetIds: ["tiktok-fast-insight"],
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
    publishingPresetIds: ["tiktok-fast-insight"],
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
    if (url.endsWith("/jobs/job-ui-failed/result?owner_id=owner-browser&account_id=default")) {
      resultCalls += 1;
      throw new Error("failed job UI must not fetch results");
    }
    return response(404, { error: "not found" });
  };
  const fixture = makeUiFixture(fetchImpl);
  try {
    await fixture.loadPresets();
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
    if (url.endsWith("/jobs/job-ui-delivered/result?owner_id=owner-browser&account_id=default")) {
      resultCalls += 1;
      return response(200, {
        job: { job_id: "job-ui-delivered", owner_id: "owner-browser", state: "delivered", source: { filename: "match-film.mov", duration_ms: 61000, content_type: "video/quicktime" }, highlights: [], stage_timings: [{ stage: "audio_extracted", duration_ms: 123000, status: "succeeded", started_at: "2026-09-01T00:00:00Z", completed_at: "2026-09-01T00:02:03Z" }] },
        delivery: { clip_assets: [], full_text_output: { transcript_text: "Full transcript", summary: "Tight summary", segment_count: 1, download_url: "https://storage.example/full-text.json?token=ui" }, highlight_text_outputs: [] },
        source_video: null
      });
    }
    return response(404, { error: "not found" });
  };
  const fixture = makeUiFixture(fetchImpl);
  try {
    await fixture.loadPresets();
    fixture.elements["clip-form"].dispatch("submit", { preventDefault: () => {} });
    await waitFor("delivered results", () => fixture.submit.disabled === false && fixture.elements["results"].innerHTML.indexOf("Tight summary") >= 0);
    assert.equal(advanceCalls, 2);
    assert.equal(resultCalls, 1);
    assert.equal(fixture.steps["job-process"].classList.contains("is-done"), true);
    assert.equal(fixture.steps["delivery-fetch"].classList.contains("is-done"), true);
    assert.equal(fixture.elements["error-card"].hidden, true);
    assert.equal(fixture.elements["error-card"].textContent, "");
    assert.equal(fixture.elements["active-job-id"].textContent, "job-ui-delivered");
    assert.match(fixture.elements["results"].innerHTML, /Transcribe audio/);
    assert.match(fixture.elements["results"].innerHTML, /2:03 · done/);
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

    deleteButtons[0].dispatch("click");
    await waitFor("template list delete", () => fixture.elements["caption-template-list"].innerHTML.indexOf("No backend caption templates") >= 0);
    assert.equal(calls[5].url, "https://backend.example/caption-templates/template-created?owner_id=owner-browser");
    assert.equal(calls[5].options.method, "DELETE");
    assert.equal(calls[6].url, "https://backend.example/caption-templates?owner_id=owner-browser");
    assert.equal(calls[6].options.method, "GET");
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
    if (url.endsWith("/jobs?owner_id=owner-browser&account_id=default")) {
      return response(200, {
        jobs: [{ job_id: "job-archive", filename: "archive.mp4", duration_ms: 42000, content_type: "video/mp4", clip_count: 1, completed_at: "2026-08-30T12:00:00Z" }]
      });
    }
    if (url.endsWith("/jobs/job-archive/result?owner_id=owner-browser&account_id=default")) {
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

    assert.equal(calls[0].url, "https://backend.example/jobs?owner_id=owner-browser&account_id=default");
    assert.equal(calls[0].options.headers.Authorization, "Bearer fixture-owner-token");
    assert.equal(calls[1].url, "https://backend.example/jobs/job-archive/result?owner_id=owner-browser&account_id=default");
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
    if (url.endsWith("/jobs?owner_id=owner-browser&account_id=default")) {
      return response(200, {
        jobs: [
          { job_id: "job-new", filename: "newer.mp4", duration_ms: 90000, content_type: "video/mp4", clip_count: 2, completed_at: null },
          { job_id: "job-old", filename: "older.mp4", duration_ms: 61000, content_type: "video/mp4", clip_count: 1, completed_at: null }
        ]
      });
    }
    if (url.endsWith("/jobs/job-new/result?owner_id=owner-browser&account_id=default")) {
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

  assert.equal(calls[0].url, "https://backend.example/jobs?owner_id=owner-browser&account_id=default");
  assert.equal(calls[0].options.headers.Authorization, "Bearer fixture-owner-token");
  assert.equal(calls[1].url, "https://backend.example/jobs/job-new/result?owner_id=owner-browser&account_id=default");
  assert.equal(libraryTarget.className, "library-list");
  assert.ok(libraryTarget.innerHTML.indexOf("newer.mp4") < libraryTarget.innerHTML.indexOf("older.mp4"));
  assert.equal(selectedJobId, "job-new");
  assert.match(resultTarget.innerHTML, /Original source video access is unavailable\./);
  assert.match(resultTarget.innerHTML, /opening-hook\.mp4/);
  assert.match(resultTarget.innerHTML, /Full transcript/);
  assert.match(resultTarget.innerHTML, /Post this hook/);

}

async function testAdminSessionApiContract() {
  const calls = [];
  const session = await app.fetchSession({
    backendUrl: "/api",
    ownerToken: "firebase-id-token",
    fetchImpl: async (url, options) => {
      calls.push({ url, options });
      return response(200, { owner_id: "owner-browser", account_id: "default" });
    }
  });

  assert.deepEqual(session, { owner_id: "owner-browser", account_id: "default" });
  assert.equal(calls[0].url, "/api/session");
  assert.equal(calls[0].options.headers.Authorization, "Bearer firebase-id-token");
  await rejectsStage("auth", () => app.fetchSession({ backendUrl: "/api", ownerToken: "", fetchImpl: async () => response(200) }));
}

async function testAccountPackageApiAndSelectionContracts() {
  const calls = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/accounts?owner_id=owner-browser")) {
      return response(200, {
        accounts: [
          { account_id: "default", display_name: "Default account", niche: "Legacy/default workspace" },
          { account_id: "chef-clips", display_name: "Chef Clips", niche: "Kitchen hooks" }
        ]
      });
    }
    if (url.endsWith("/accounts")) {
      return response(201, { account: { account_id: "gym-clips", owner_id: "owner-browser", display_name: "Gym Clips", niche: "Fitness" } });
    }
    return response(404, { error: "not found" });
  };

  const listed = await app.fetchAccountPackages({
    backendUrl: "https://backend.example/",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    fetchImpl
  });
  const created = await app.createAccountPackage({
    backendUrl: "https://backend.example/",
    ownerToken: "fixture-owner-token",
    ownerId: "owner-browser",
    fetchImpl
  }, { display_name: " Gym Clips ", niche: " Fitness " });

  const select = makeElement({ value: "chef-clips" });
  app.renderAccountPackages(select, listed.accounts);

  assert.equal(calls[0].url, "https://backend.example/accounts?owner_id=owner-browser");
  assert.equal(calls[0].options.headers.Authorization, "Bearer fixture-owner-token");
  assert.equal(calls[1].url, "https://backend.example/accounts");
  assert.deepEqual(JSON.parse(calls[1].options.body), {
    owner_id: "owner-browser",
    display_name: "Gym Clips",
    niche: "Fitness"
  });
  assert.equal(created.account.account_id, "gym-clips");
  assert.match(select.innerHTML, /value="default"/);
  assert.match(select.innerHTML, /Chef Clips/);
  assert.match(select.innerHTML, /value="chef-clips" selected/);

  const storageData = {};
  app.saveSettings({
    setItem: (key, value) => { storageData[key] = value; }
  }, {
    backendUrl: "https://backend.example/",
    ownerToken: "token",
    ownerId: "owner-browser",
    accountId: "chef-clips"
  });
  assert.equal(storageData["grandWizard.accountId"], "chef-clips");
  assert.equal(Object.prototype.hasOwnProperty.call(storageData, "grandWizard.backendUrl"), false);
  assert.equal(Object.prototype.hasOwnProperty.call(storageData, "grandWizard.ownerToken"), false);
  assert.equal(app.loadSettings({ getItem: (key) => storageData[key] || "" }).accountId, "chef-clips");
}

async function testInlineAccountSelectionPreloadsLibrary() {
  const calls = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/accounts?owner_id=owner-browser")) {
      return response(200, {
        accounts: [
          { account_id: "default", display_name: "Default account" },
          { account_id: "chef-clips", display_name: "Chef Clips" }
        ]
      });
    }
    if (url.endsWith("/jobs?owner_id=owner-browser&account_id=chef-clips")) {
      return response(200, {
        jobs: [{ job_id: "chef-job", filename: "chef-hook.mp4", duration_ms: 12000, clip_count: 3, completed_at: "today" }]
      });
    }
    return response(404, { error: "not found" });
  };
  const fixture = makeUiFixture(fetchImpl, { ownerToken: "firebase-id-token", ownerId: "owner-browser" });
  try {
    fixture.elements["account-id"].value = "chef-clips";
    fixture.elements["account-id"].dispatch("change");
    await waitFor("account library preload", () => /chef-hook\.mp4/.test(fixture.elements["library"].innerHTML));
    assert.ok(calls.some((call) => call.url.endsWith("/jobs?owner_id=owner-browser&account_id=chef-clips")));
    assert.equal(fixture.storageData["grandWizard.accountId"], "chef-clips");
    assert.match(fixture.elements["recent-work-list"].innerHTML, /chef-hook\.mp4/);
  } finally {
    fixture.restore();
  }
}

async function testEmptyAccountLibraryCountSettles() {
  const fetchImpl = async (url) => {
    if (url.endsWith("/jobs?owner_id=owner-browser&account_id=empty-clips")) {
      return response(200, { jobs: [] });
    }
    return response(404, { error: "not found" });
  };
  const fixture = makeUiFixture(fetchImpl, { ownerToken: "firebase-id-token", ownerId: "owner-browser" });
  try {
    fixture.elements["account-id"].value = "empty-clips";
    fixture.elements["account-id"].dispatch("change");
    await waitFor("empty library count", () => fixture.elements["library-count"].textContent === "0 finished package(s)");
    assert.match(fixture.elements["library"].innerHTML, /No finished clip packages/);
  } finally {
    fixture.restore();
  }
}

async function testAccountLibraryErrorReplacesLoadingState() {
  const fetchImpl = async (url) => {
    if (url.endsWith("/jobs?owner_id=owner-browser&account_id=broken-clips")) {
      return response(503, { error: "library store unavailable", message: "try again later" });
    }
    return response(404, { error: "not found" });
  };
  const fixture = makeUiFixture(fetchImpl, { ownerToken: "firebase-id-token", ownerId: "owner-browser" });
  try {
    fixture.elements["account-id"].value = "broken-clips";
    fixture.elements["account-id"].dispatch("change");
    await waitFor("library error state", () => fixture.elements["library-count"].textContent === "Library unavailable");
    assert.match(fixture.elements["library-error-card"].textContent, /previous results fetch: library store unavailable: try again later/);
  } finally {
    fixture.restore();
  }
}

async function testAccountFolderHomeSelectionOpensWorkspace() {
  const calls = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/accounts?owner_id=owner-browser")) {
      return response(200, {
        accounts: [
          { account_id: "default", display_name: "Default account", niche: "General" },
          { account_id: "chef-clips", display_name: "Chef Clips", niche: "Kitchen hooks" }
        ]
      });
    }
    if (url.endsWith("/jobs?owner_id=owner-browser&account_id=default")) {
      return response(200, { jobs: [] });
    }
    if (url.endsWith("/jobs?owner_id=owner-browser&account_id=chef-clips")) {
      return response(200, { jobs: [{ job_id: "chef-job", filename: "knife-skills.mp4", duration_ms: 30000, clip_count: 4 }] });
    }
    if (url.endsWith("/caption-templates?owner_id=owner-browser")) {
      return response(200, { templates: [] });
    }
    return response(404, { error: "not found" });
  };
  const fixture = makeUiFixture(fetchImpl, { ownerToken: "firebase-id-token", ownerId: "owner-browser" });
  try {
    fixture.elements["load-accounts"].dispatch("click");
    await waitFor("folder list render", () => /Chef Clips/.test(fixture.elements["account-folder-list"].innerHTML));
    fixture.elements["account-folder-list"].buttonFor("chef-clips").dispatch("click");
    await waitFor("folder library render", () => /knife-skills\.mp4/.test(fixture.elements["library"].innerHTML));
    assert.equal(fixture.elements["account-id"].value, "chef-clips");
    assert.equal(fixture.storageData["grandWizard.accountId"], "chef-clips");
    assert.equal(global.location.hash, "#current-job");
  } finally {
    fixture.restore();
  }
}

async function testInlineAccountCreationOpensCreatedFolder() {
  const calls = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/accounts") && options.method === "POST") {
      return response(201, { account: { account_id: "streetwear-shorts", display_name: "Streetwear Shorts", niche: "Drops" } });
    }
    if (url.endsWith("/accounts?owner_id=owner-browser")) {
      return response(200, {
        accounts: [
          { account_id: "default", display_name: "Default account" },
          { account_id: "streetwear-shorts", display_name: "Streetwear Shorts" }
        ]
      });
    }
    if (url.endsWith("/jobs?owner_id=owner-browser&account_id=streetwear-shorts")) {
      return response(200, { jobs: [{ job_id: "drop-1", filename: "drop-edit.mp4", duration_ms: 45000, clip_count: 2 }] });
    }
    return response(404, { error: "not found" });
  };
  const fixture = makeUiFixture(fetchImpl, { ownerToken: "firebase-id-token", ownerId: "owner-browser" });
  try {
    fixture.elements["home-account-name"].value = "Streetwear Shorts";
    fixture.elements["home-account-niche"].value = "Drops";
    fixture.elements["home-create-account"].dispatch("click");
    await waitFor("created account library preload", () => /drop-edit\.mp4/.test(fixture.elements["library"].innerHTML));
    assert.equal(JSON.parse(calls.find((call) => call.url.endsWith("/accounts") && call.options.method === "POST").options.body).display_name, "Streetwear Shorts");
    assert.equal(fixture.elements["account-id"].value, "streetwear-shorts");
    assert.equal(fixture.storageData["grandWizard.accountId"], "streetwear-shorts");
    assert.match(fixture.elements["library"].innerHTML, /drop-edit\.mp4/);
  } finally {
    fixture.restore();
  }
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
    publishingPresetIds: ["tiktok-fast-insight"]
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

async function testHourlyCalendarRendersAccountScopedAttachments() {
  const storageData = {};
  const storage = {
    getItem: (key) => Object.prototype.hasOwnProperty.call(storageData, key) ? storageData[key] : "",
    setItem: (key, value) => { storageData[key] = String(value); },
    removeItem: (key) => { delete storageData[key]; }
  };
  const start = new Date(Date.now() - 3 * 60 * 60 * 1000);
  start.setMinutes(0, 0, 0);
  const slotId = start.toISOString();
  app.saveHourlyCalendar(storage, "owner-browser", "chef-clips", {
    slots: {
      [slotId]: {
        clipIds: ["job-1::asset-1"],
        templateIds: ["template-fast", "template-clean"],
        caption: "Lead with the plating shot."
      }
    }
  });
  const target = makeElement();
  const tray = makeElement();
  const accountLabel = makeElement();
  const prev = makeElement();
  const els = {
    backendUrl: makeElement({ value: "https://backend.example" }),
    ownerToken: makeElement({ value: "fixture-owner-token" }),
    ownerId: makeElement({ value: "owner-browser" }),
    accountId: makeElement({ value: "chef-clips" }),
    storage,
    calendarStart: start,
    calendarHours: target,
    calendarClipTray: tray,
    calendarAccountLabel: accountLabel,
    calendarPrev: prev,
    libraryPayload: {
      jobs: [{
        job_id: "job-1",
        filename: "chef-service.mp4",
        completed_at: "2026-09-01T12:00:00Z",
        clip_count: 2
      }]
    },
    calendarClipPackages: {
      "job-1": {
        job: {
          job_id: "job-1",
          highlights: [{
            highlight_id: "highlight-1",
            title: "Plating payoff",
            source_range: { start_ms: 1000, end_ms: 4000 }
          }]
        },
        delivery: {
          clip_assets: [{
            asset_id: "asset-1",
            highlight_id: "highlight-1",
            filename: "plating-payoff.mp4",
            download_url: "https://cdn.example/plating-payoff.mp4",
            source_range: { start_ms: 1000, end_ms: 4000 }
          }],
          highlight_text_outputs: [{
            highlight_id: "highlight-1",
            by_caption_template: {
              "template-fast": { display_label: "Fast hook", platform_label: "TikTok", caption: "Fast caption" },
              "template-clean": { display_label: "Clean caption", platform_label: "Shorts", caption: "Clean caption" }
            }
          }]
        }
      }
    },
    captionTemplates: [{
      template_id: "template-fast",
      display_name: "Fast hook",
      platform_label: "TikTok"
    }, {
      template_id: "template-clean",
      display_name: "Clean caption",
      platform_label: "Shorts"
    }]
  };

  app.renderHourlyCalendar(els);

  assert.equal((target.innerHTML.match(/<article class="calendar-slot/g) || []).length, 12);
  assert.match(target.innerHTML, /Assign or edit clips/);
  assert.match(target.innerHTML, /class="calendar-slot is-planned is-past"/);
  assert.match(target.innerHTML, /<select multiple data-calendar-clips/);
  assert.match(target.innerHTML, /<select multiple data-calendar-styles/);
  assert.match(target.innerHTML, /data-calendar-drop>Drop individual clips here/);
  assert.match(tray.innerHTML, /draggable="true" data-calendar-drag-clip="job-1::asset-1"/);
  assert.match(target.innerHTML, /value="job-1::asset-1" selected>Plating payoff/);
  assert.match(target.innerHTML, /value="template-fast" selected>Fast hook · TikTok/);
  assert.match(target.innerHTML, /value="template-clean" selected>Clean caption · Shorts/);
  assert.match(target.innerHTML, /href="https:\/\/cdn\.example\/plating-payoff\.mp4"/);
  assert.match(target.innerHTML, /Styles: Fast hook · TikTok \/ Clean caption · Shorts/);
  assert.match(target.innerHTML, /Lead with the plating shot\./);
  assert.match(accountLabel.textContent, /chef-clips/);
  assert.equal(app.calendarStorageKey("owner-browser", "chef-clips"), "grandWizard.hourlyCalendar.owner-browser.chef-clips");
  const openedClip = app.buildCalendarClipItems(els.calendarClipPackages)[0];
  app.addClipToHourlyCalendarSlot(storage, "owner-browser", "chef-clips", slotId, "job-1::asset-1", openedClip);
  const persistedTarget = makeElement();
  app.renderHourlyCalendar(Object.assign({}, els, {
    calendarHours: persistedTarget,
    calendarClipTray: makeElement(),
    calendarClipPackages: {}
  }));
  assert.match(persistedTarget.innerHTML, /value="job-1::asset-1" selected>Plating payoff/);
  assert.match(persistedTarget.innerHTML, /href="https:\/\/cdn\.example\/plating-payoff\.mp4"/);
  const hydrationStorageData = {};
  const hydrationStorage = {
    getItem: (key) => Object.prototype.hasOwnProperty.call(hydrationStorageData, key) ? hydrationStorageData[key] : "",
    setItem: (key, value) => { hydrationStorageData[key] = String(value); },
    removeItem: (key) => { delete hydrationStorageData[key]; }
  };
  app.saveHourlyCalendar(hydrationStorage, "owner-browser", "chef-clips", {
    slots: {
      [slotId]: {
        clipIds: ["job-1::asset-1"],
        templateIds: ["template-fast"],
        caption: "Persist this clip without reopening the job."
      }
    }
  });
  const hydrationTarget = makeElement();
  const hydrateEls = Object.assign({}, els, {
    storage: hydrationStorage,
    calendarHours: hydrationTarget,
    calendarClipTray: makeElement(),
    calendarClipPackages: {},
    fetchImpl: async () => response(200, els.calendarClipPackages["job-1"])
  });
  app.renderHourlyCalendar(hydrateEls);
  await hydrateEls.calendarHydrationPromise;
  const hydratedPlan = app.loadHourlyCalendar(hydrationStorage, "owner-browser", "chef-clips");
  assert.equal(hydratedPlan.slots[slotId].clipDetails["job-1::asset-1"].download_url, "https://cdn.example/plating-payoff.mp4");
  assert.match(hydrationTarget.innerHTML, /href="https:\/\/cdn\.example\/plating-payoff\.mp4"/);
  app.addClipToHourlyCalendarSlot(storage, "owner-browser", "chef-clips", slotId, "job-1::asset-2");
  app.addClipToHourlyCalendarSlot(storage, "owner-browser", "chef-clips", slotId, "job-1::asset-2");
  const saved = app.loadHourlyCalendar(storage, "owner-browser", "chef-clips");
  assert.deepEqual(saved.slots[slotId].clipIds, ["job-1::asset-1", "job-1::asset-2"]);
}

async function runNamedTest(name, testFn) {
  try {
    await testFn();
  } catch (err) {
    console.error("failed test:", name);
    throw err;
  }
}

async function testPresetSelectionIntentSurvivesRefresh() {
  let catalog = presetCatalog();
  let fail = false;
  const storageData = {};
  let unexpectedRequests = 0;
  const options = {
    storageData,
    catalogFetch: async () => fail ? response(503, { error: "catalog offline" }) : response(200, catalog)
  };
  let fixture = makeUiFixture(async () => { unexpectedRequests += 1; return response(500); }, options);
  try {
    await fixture.loadPresets();
    const list = fixture.elements["job-preset-list"];
    const inputs = () => list.querySelectorAll("input[name=\"publishing-preset\"]");
    assert.deepEqual(app.selectedPublishingPresetIds(inputs()), ["instagram-clean-insight", "tiktok-fast-insight"]);
    inputs().forEach((input) => { input.checked = false; });
    list.dispatch("change");
    catalog = presetCatalog();
    catalog.presets.push(Object.assign({}, catalog.presets[0], { preset_id: "custom-extra", display_name: "Extra", is_builtin: false }));
    catalog.default_preset_ids.push("custom-extra");
    await fixture.loadPresets();
    assert.deepEqual(app.selectedPublishingPresetIds(inputs()), []);
    fixture.elements["clip-form"].dispatch("submit", { preventDefault() {} });
    assert.equal(fixture.elements["job-preset-error"].hidden, false);
    assert.equal(unexpectedRequests, 0);

    fixture.restore();
    fixture = makeUiFixture(async () => { unexpectedRequests += 1; return response(500); }, options);
    await fixture.loadPresets();
    const refreshedList = fixture.elements["job-preset-list"];
    const refreshedInputs = () => refreshedList.querySelectorAll("input[name=\"publishing-preset\"]");
    assert.deepEqual(app.selectedPublishingPresetIds(refreshedInputs()), []);
    refreshedInputs().find((input) => input.value === "custom-extra").checked = true;
    refreshedList.dispatch("change");
    catalog.presets = catalog.presets.filter((preset) => preset.preset_id !== "custom-extra");
    await fixture.loadPresets();
    assert.deepEqual(app.selectedPublishingPresetIds(refreshedInputs()), ["custom-extra"]);
    assert.equal(fixture.elements["job-preset-error"].hidden, false);
    fixture.elements["clip-form"].dispatch("submit", { preventDefault() {} });
    assert.equal(unexpectedRequests, 0);

    fail = true;
    fixture.elements["reload-job-presets"].dispatch("click");
    await waitFor("catalog failure", () => fixture.elements["job-preset-error"].textContent.includes("catalog offline"));
    fixture.elements["clip-form"].dispatch("submit", { preventDefault() {} });
    assert.equal(unexpectedRequests, 0);
    assert.equal(fixture.submit.disabled, false);
  } finally {
    fixture.restore();
  }
}

async function testPresetOwnerRaceDoesNotLeakCatalog() {
  const pending = {};
  const originalFetch = global.fetch;
  global.fetch = (url) => new Promise((resolve) => { pending[new URL(url).searchParams.get("owner_id")] = resolve; });
  const els = {
    backendUrl: makeElement({ value: "https://backend.example" }),
    ownerId: makeElement({ value: "owner-first" }),
    ownerToken: makeElement({ value: "token-first" }),
    jobPresetList: makePresetListElement(),
    publishingPresetList: makeElement(),
    jobPresetError: makeElement(),
    publishingPresetError: makeElement()
  };
  try {
    const first = app.loadAndRenderPublishingPresets(els);
    await waitFor("first owner request", () => pending["owner-first"]);
    els.ownerId.value = "owner-second";
    els.ownerToken.value = "token-second";
    const second = app.loadAndRenderPublishingPresets(els);
    await waitFor("second owner request", () => pending["owner-second"]);
    const secondCatalog = presetCatalog();
    secondCatalog.presets[0].display_name = "Second owner private preset";
    pending["owner-second"](response(200, secondCatalog));
    await second;
    const firstCatalog = presetCatalog();
    firstCatalog.presets[0].display_name = "First owner secret preset";
    pending["owner-first"](response(200, firstCatalog));
    await first;
    assert.match(els.jobPresetList.innerHTML, /Second owner private preset/);
    assert.doesNotMatch(els.jobPresetList.innerHTML + els.publishingPresetList.innerHTML, /First owner secret preset/);
    assert.equal(els.presetOwnerId, "owner-second");
  } finally {
    global.fetch = originalFetch;
  }
}

async function testPublishingVariantCaptionPairing() {
  const presets = presetCatalog().presets;
  const highlights = presets.map((preset, index) => ({
    highlight_id: preset.preset_id + ":shared", publishing_preset_id: preset.preset_id,
    title: "Shared topic " + index, source_range: { start_ms: 1000, end_ms: 31000 }
  }));
  const target = makeElement();
  const payload = {
    job: { job_id: "variants", highlights, selected_publishing_presets: presets },
    delivery: {
      clip_assets: highlights.map((highlight, index) => Object.assign({}, highlight, {
        filename: "variant-" + index + ".mp4", download_url: "https://storage.example/variant-" + index + ".mp4",
        subtitle_download_url: index === 0 ? "https://storage.example/ig.srt" : "javascript:alert(1)"
      })),
      highlight_text_outputs: [
        { highlight_id: highlights[1].highlight_id, by_platform: { tiktok: { caption: "TikTok only" }, instagram_reels: { caption: "Wrong extra Instagram caption" } } },
        { highlight_id: highlights[0].highlight_id, by_platform: { instagram_reels: { caption: "Instagram only" } }, by_caption_template: { unrelated: { caption: "Wrong extra template caption" } } }
      ]
    }
  };
  app.renderResults(target, payload);
  const cards = target.innerHTML.split("<section class=\"delivery-card\">").slice(1);
  assert.equal(cards.length, 3);
  assert.match(cards[0], /IG Clean Insight/);
  assert.match(cards[0], /Instagram Reels/);
  assert.match(cards[0], /data-copy="Instagram only"/);
  assert.doesNotMatch(cards[0], /TikTok only|Wrong extra/);
  assert.match(cards[0], /href="https:\/\/storage.example\/ig.srt"/);
  assert.match(cards[1], /TikTok Fast Insight/);
  assert.match(cards[1], /data-copy="TikTok only"/);
  assert.doesNotMatch(cards[1], /Instagram only|Wrong extra|javascript:/);
  const download = cards[1].match(/href="data:text\/plain;charset=utf-8,([^"]+)"/);
  assert.equal(decodeURIComponent(download[1]), "TikTok only");
  assert.match(cards[2], /X \/ Twitter/);
  assert.doesNotMatch(cards[2], /data-copy=|Instagram only|TikTok only/);
  const calendarClips = app.buildCalendarClipItems({ variants: payload });
  assert.match(calendarClips[0].label, /IG Clean Insight/);
  assert.deepEqual(calendarClips[0].styles.map((style) => style.style_id), ["instagram-clean-insight"]);
  assert.deepEqual(calendarClips[1].styles.map((style) => style.style_id), ["tiktok-fast-insight"]);
  assert.deepEqual(calendarClips[2].styles, []);
  const storageData = {};
  const storage = {
    getItem: (key) => storageData[key] || "",
    setItem: (key, value) => { storageData[key] = value; }
  };
  const slotTime = new Date("2026-09-01T12:00:00Z");
  app.saveHourlyCalendar(storage, "owner-browser", "default", { slots: {
    [slotTime.toISOString()]: {
      clipIds: calendarClips.map((clip) => clip.clip_id),
      clipDetails: Object.fromEntries(calendarClips.map((clip) => [clip.clip_id, clip])),
      templateIds: ["legacy-instagram"], caption: ""
    }
  } });
  const calendar = makeElement();
  app.renderHourlyCalendar({
    ownerId: makeElement({ value: "owner-browser" }), accountId: makeElement({ value: "default" }), storage,
    calendarStart: slotTime, calendarHours: calendar,
    captionTemplates: [{ template_id: "legacy-instagram", display_name: "Unrelated IG prompt", platform_label: "Instagram" }]
  });
  const scheduled = calendar.innerHTML.split("calendar-slot__clip-list\">")[1].split("<button")[0];
  assert.match(scheduled, /IG Clean Insight/);
  assert.match(scheduled, /TikTok Fast Insight/);
  assert.doesNotMatch(scheduled, /Unrelated IG prompt/);
  assert.match(calendar.innerHTML, /value="legacy-instagram" selected/);
}

async function testReviewedPresetWithoutClipsIsExplainedAlongsideApprovedDelivery() {
  const approved = Object.assign({}, presetCatalog().presets[0], { display_name: "Approved explanation" });
  const rejected = Object.assign({}, presetCatalog().presets[1], { display_name: "Skipped <interview>" });
  const clip = {
    highlight_id: "approved", publishing_preset_id: approved.preset_id, title: "A complete answer",
    source_range: { start_ms: 1000, end_ms: 31000 }, download_url: "https://storage.example/approved.mp4"
  };
  const target = makeElement();
  app.renderResults(target, {
    job: { job_id: "reviewed", highlights: [clip], selected_publishing_presets: [approved, rejected] },
    delivery: { clip_assets: [clip], highlight_text_outputs: [] }
  });
  const notice = target.innerHTML.match(/<p class="card-note" role="status">([^]*?)<\/p>/)[1];
  assert.match(notice, /Skipped &lt;interview&gt;/);
  assert.doesNotMatch(notice, /Approved explanation|<interview>/);
  assert.equal(target.innerHTML.split('<section class="delivery-card">').length - 1, 1);
  assert.match(target.innerHTML, /href="https:\/\/storage.example\/approved.mp4"/);
}

async function testMissingLinkedCaptionStyleBlocksPreset() {
  const catalog = presetCatalog();
  catalog.presets.push(Object.assign({}, catalog.presets[0], {
    preset_id: "linked-custom", display_name: "Linked pairing", is_builtin: false, caption_template_id: "template-linked"
  }));
  let templates = [{ template_id: "template-linked", display_name: "Linked prompt", platform_label: "Instagram", caption_style_prompt: "Write linked copy." }];
  let otherRequests = 0;
  const fixture = makeUiFixture(async (url) => {
    if (url.includes("/caption-templates?")) { return response(200, { templates }); }
    otherRequests += 1;
    return response(500);
  }, { catalogFetch: async () => response(200, catalog) });
  try {
    await fixture.loadPresets();
    fixture.elements["load-caption-templates"].dispatch("click");
    await waitFor("linked style loaded", () => fixture.elements["publishing-preset-template"].innerHTML.includes("template-linked"));
    const list = fixture.elements["job-preset-list"];
    list.querySelectorAll("input[name=\"publishing-preset\"]").forEach((input) => { input.checked = input.value === "linked-custom"; });
    list.dispatch("change");
    assert.equal(fixture.elements["job-preset-error"].hidden, true);

    templates = [];
    fixture.elements["load-caption-templates"].dispatch("click");
    await waitFor("missing link error", () => !fixture.elements["job-preset-error"].hidden);
    fixture.elements["clip-form"].dispatch("submit", { preventDefault() {} });
    assert.equal(otherRequests, 0);
    assert.equal(fixture.submit.disabled, false);
    assert.deepEqual(app.selectedPublishingPresetIds(list.querySelectorAll("input[name=\"publishing-preset\"]")), ["linked-custom"]);
  } finally {
    fixture.restore();
  }
}

async function main() {
  const tests = [
    ["view navigation", testViewNavigationContract],
    ["settings persistence", testSettingsPersistenceAndAccessPrompts],
    ["payload builders", testPayloadBuilders],
    ["workflow contract", testWorkflowContract],
    ["source link workflow", testSourceLinkWorkflowContract],
    ["youtube source link workflow", testYoutubeSourceLinkWorkflowContract],
    ["source selection metadata race", testSourceSelectionIgnoresStaleFileMetadata],
    ["youtube import failure", testYoutubeImportFailureDoesNotCreateJob],
    ["direct upload xhr", testDirectUploadUsesXhrProgressAndTimeout],
    ["failed advance", testFailedAdvanceIsTerminal],
    ["failed created job", testFailedCreatedJobIsTerminal],
    ["blank failure reason", testBlankFailureReasonUsesGenericMessage],
    ["ui processing failure", testUiProcessingFailureRendering],
    ["ui delivered workflow", testUiDeliveredWorkflowRendering],
    ["preset selection persistence", testPresetSelectionIntentSurvivesRefresh],
    ["preset owner race", testPresetOwnerRaceDoesNotLeakCatalog],
    ["missing linked caption style", testMissingLinkedCaptionStyleBlocksPreset],
    ["publishing variant caption pairing", testPublishingVariantCaptionPairing],
    ["reviewed preset without clips", testReviewedPresetWithoutClipsIsExplainedAlongsideApprovedDelivery],
    ["download links", testRenderDownloadLinks],
    ["caption pairing", testClipDownloadCaptionPairing],
    ["caption api", testCaptionTemplateApiContracts],
    ["settings template crud", testSettingsTemplateCrudUx],
    ["caption result pairing", testCaptionTemplateResultPairing],
    ["previous results", testPreviousResultsStaySeparateFromCurrentOutput],
    ["library unavailable source", testLibraryFetchRenderAndUnavailableSource],
    ["unavailable full text", testRenderUnavailableFullTextDownload],
    ["admin session api", testAdminSessionApiContract],
    ["empty account count", testEmptyAccountLibraryCountSettles],
    ["account library error", testAccountLibraryErrorReplacesLoadingState],
    ["account api", testAccountPackageApiAndSelectionContracts],
    ["inline account selection", testInlineAccountSelectionPreloadsLibrary],
    ["inline account creation", testInlineAccountCreationOpensCreatedFolder],
    ["safe error stages", testSafeErrorStages],
    ["hourly calendar attachments", testHourlyCalendarRendersAccountScopedAttachments]
  ];
  for (const [name, testFn] of tests) {
    await runNamedTest(name, testFn);
  }
  console.log("web console contract smoke passed");
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
