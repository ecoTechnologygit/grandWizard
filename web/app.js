(function (root) {
  "use strict";

  var DEFAULT_ACCOUNT_ID = "default";
  var STORAGE_KEYS = {
    ownerId: "grandWizard.ownerId",
    accountId: "grandWizard.accountId"
  };
  var DEFAULT_API_BASE_URL = "https://us-central1-grand-wizard-ai-clipper.cloudfunctions.net/api";

  var STEP_ORDER = ["upload-session", "direct-upload", "job-create", "job-process", "delivery-fetch"];
  var VIEW_NAMES = ["accounts", "current-job", "previous-clips", "settings"];
  var CALENDAR_SLOT_COUNT = 12;
  var CALENDAR_STEP_HOURS = 6;
  var CALENDAR_PAST_HOURS = 4;
  var DIRECT_UPLOAD_TIMEOUT_MS = 15 * 60 * 1000;
  var CALENDAR_STORAGE_PREFIX = "grandWizard.hourlyCalendar";
  var PROCESSING_FAILURE_LABEL = "Processing failed";
  var GENERIC_PROCESSING_FAILURE_REASON = "The job failed before delivery.";

  function ConsoleError(stage, message, status) {
    this.name = "ConsoleError";
    this.stage = stage;
    this.message = message;
    this.status = status || 0;
  }
  ConsoleError.prototype = Object.create(Error.prototype);
  ConsoleError.prototype.constructor = ConsoleError;

  function normalizeBackendUrl(value) {
    return String(value || "").trim().replace(/\/+$/, "");
  }

  function sanitizeText(value) {
    return String(value == null ? "" : value).replace(/[\u0000-\u001f\u007f]+/g, " ").trim();
  }

  function sanitizeTextArray(values) {
    return Array.prototype.slice.call(Array.isArray(values) ? values : [])
      .map(sanitizeText)
      .filter(Boolean);
  }

  function accountIdValue(value) {
    return sanitizeText(value) || DEFAULT_ACCOUNT_ID;
  }


  function ownerAccountQuery(ownerId, accountId) {
    return "owner_id=" + encodeURIComponent(sanitizeText(ownerId)) +
      "&account_id=" + encodeURIComponent(accountIdValue(accountId));
  }

  function withAccountScope(payload, accountId) {
    return Object.assign({}, payload, { account_id: accountIdValue(accountId) });
  }

  function safeApiMessage(payload, fallback) {
    if (!payload || typeof payload !== "object") {
      return fallback;
    }
    var error = sanitizeText(payload.error);
    var message = sanitizeText(payload.message);
    if (error && message) {
      return error + ": " + message;
    }
    return error || message || fallback;
  }

  function contentTypeFor(file, override) {
    var fromOverride = sanitizeText(override);
    if (fromOverride) {
      return fromOverride;
    }
    return sanitizeText(file && file.type) || "video/mp4";
  }

  function durationMsFromSeconds(value) {
    var seconds = Number(value);
    if (!Number.isFinite(seconds) || seconds <= 0) {
      throw new ConsoleError("metadata", "Enter a positive video duration before submitting.");
    }
    return Math.max(1, Math.round(seconds * 1000));
  }

  function selectedPublishingPresetIds(inputs) {
    return Array.prototype.slice.call(inputs || [])
      .filter(function (input) { return input.checked; })
      .map(function (input) { return input.value; });
  }

  function requirePublishingPresetIds(ids) {
    var selected = sanitizeTextArray(ids);
    if (!selected.length) {
      throw new ConsoleError("publishing-preset", "Select at least one available publishing preset before starting.");
    }
    return selected;
  }

  function assertConfigured(config) {
    if (!sanitizeText(config.ownerToken)) {
      throw new ConsoleError("auth", "Sign in with the Firebase admin account before continuing.");
    }
    if (!sanitizeText(config.ownerId)) {
      throw new ConsoleError("auth", "Admin session is missing an owner id. Sign out, sign in, and try again.");
    }
  }

  function assertVideoFile(file) {
    if (!file) {
      throw new ConsoleError("metadata", "Select a video file before submitting.");
    }
    var type = sanitizeText(file.type);
    if (type && type.toLowerCase().indexOf("video/") !== 0) {
      throw new ConsoleError("metadata", "Selected file must be a video media type.");
    }
  }

  function buildUploadPayload(input) {
    assertVideoFile(input.file);
    return withAccountScope({
      owner_id: sanitizeText(input.ownerId),
      filename: sanitizeText(input.file.name),
      content_type: contentTypeFor(input.file, input.contentType),
      byte_size: Number(input.file.size),
      duration_ms: Number(input.durationMs)
    }, input.accountId);
  }


  function sessionDurationMs(session, fallbackDurationMs) {
    var durationMs = Number(session && session.duration_ms);
    if (Number.isFinite(durationMs) && durationMs > 0) {
      return durationMs;
    }
    durationMs = Number(fallbackDurationMs);
    if (Number.isFinite(durationMs) && durationMs > 0) {
      return durationMs;
    }
    throw new ConsoleError("metadata", "Enter a positive video duration before submitting.");
  }

  function buildJobPayload(input) {
    var session = input.session || {};
    var file = input.file || null;
    var filename = sanitizeText(session.filename) || sanitizeText(file && file.name);
    if (!filename) {
      throw new ConsoleError("metadata", "Video source did not include a filename.");
    }
    var payload = withAccountScope({
      owner_id: sanitizeText(input.ownerId),
      source_uri: sanitizeText(session.source_uri),
      filename: filename,
      duration_ms: sessionDurationMs(session, input.durationMs),
      content_type: sanitizeText(session.content_type) || contentTypeFor(file, input.contentType),
      publishing_preset_ids: requirePublishingPresetIds(input.publishingPresetIds)
    }, input.accountId);
    var uploadSessionId = sanitizeText(input.session && input.session.upload_session_id);
    if (uploadSessionId) {
      payload.upload_session_id = uploadSessionId;
    }
    return payload;
  }

  function authHeaders(token) {
    return {
      "Authorization": "Bearer " + sanitizeText(token),
      "Content-Type": "application/json"
    };
  }

  function libraryUrl(backendUrl, ownerId, accountId) {
    return normalizeBackendUrl(backendUrl) + "/jobs?" + ownerAccountQuery(ownerId, accountId);
  }

  function jobResultUrl(backendUrl, jobId, ownerId, accountId) {
    return normalizeBackendUrl(backendUrl) + "/jobs/" + encodeURIComponent(sanitizeText(jobId)) + "/result?" + ownerAccountQuery(ownerId, accountId);
  }

  function captionTemplatesUrl(backendUrl, ownerId) {
    return normalizeBackendUrl(backendUrl) + "/caption-templates?owner_id=" + encodeURIComponent(sanitizeText(ownerId));
  }

  function accountPackagesUrl(backendUrl, ownerId) {
    return normalizeBackendUrl(backendUrl) + "/accounts?owner_id=" + encodeURIComponent(sanitizeText(ownerId));
  }

  function captionTemplateUrl(backendUrl, templateId, ownerId) {
    return normalizeBackendUrl(backendUrl) + "/caption-templates/" + encodeURIComponent(sanitizeText(templateId)) + "?owner_id=" + encodeURIComponent(sanitizeText(ownerId));
  }

  function publishingPresetsUrl(backendUrl, ownerId) {
    return normalizeBackendUrl(backendUrl) + "/publishing-presets?owner_id=" + encodeURIComponent(sanitizeText(ownerId));
  }

  function publishingPresetUrl(backendUrl, presetId, ownerId) {
    return normalizeBackendUrl(backendUrl) + "/publishing-presets/" + encodeURIComponent(sanitizeText(presetId)) + "?owner_id=" + encodeURIComponent(sanitizeText(ownerId));
  }

  function sessionUrl(backendUrl) {
    return normalizeBackendUrl(backendUrl || DEFAULT_API_BASE_URL) + "/session";
  }


  function stageFromStatus(stage, status) {
    if (status === 401 || status === 403) {
      return "auth";
    }
    return stage;
  }

  function failureMessage(stage, status, payload) {
    if (status === 401 || status === 403) {
      return "Admin login failed. Sign in again with the Firebase account allowed by this backend.";
    }
    var defaults = {
      "upload-session": "Upload session creation failed.",
      "source-import": "YouTube video import failed.",
      "job-create": "Clip job creation failed.",
      "job-process": "Clip job processing failed.",
      "delivery-fetch": "Delivery fetch failed.",
      "library-fetch": "Library fetch failed.",
      "caption-template": "Caption template request failed."
    };
    return safeApiMessage(payload, defaults[stage] || "Request failed.");
  }

  function processingFailureMessage(job) {
    var reason = sanitizeText(job && job.failure_reason);
    return PROCESSING_FAILURE_LABEL + ": " + (reason || GENERIC_PROCESSING_FAILURE_REASON);
  }

  function parseJsonResponse(response) {
    return response.text().then(function (text) {
      if (!text) {
        return null;
      }
      try {
        return JSON.parse(text);
      } catch (_err) {
        return null;
      }
    });
  }

  function callJson(fetchImpl, url, options, stage) {
    return fetchImpl(url, options).then(function (response) {
      return parseJsonResponse(response).then(function (payload) {
        if (!response.ok) {
          throw new ConsoleError(stageFromStatus(stage, response.status), failureMessage(stage, response.status, payload), response.status);
        }
        return payload;
      });
    }).catch(function (err) {
      if (err instanceof ConsoleError) {
        throw err;
      }
      throw new ConsoleError(stage, "Network request failed during " + humanStage(stage) + ".", 0);
    });
  }

  function uploadProgressLabel(loaded, total) {
    var loadedBytes = Math.max(0, Number(loaded || 0));
    var totalBytes = Math.max(0, Number(total || 0));
    if (totalBytes > 0) {
      return Math.min(99, Math.max(1, Math.round((loadedBytes / totalBytes) * 100))) + "%";
    }
    return formatBytes(loadedBytes);
  }

  function uploadBytesWithXhr(instructions, file, progress) {
    var headers = Object.assign({}, instructions.headers || {});
    return new Promise(function (resolve, reject) {
      var xhr = new root.XMLHttpRequest();
      xhr.open(instructions.method, instructions.url, true);
      xhr.timeout = DIRECT_UPLOAD_TIMEOUT_MS;
      Object.keys(headers).forEach(function (name) {
        xhr.setRequestHeader(name, headers[name]);
      });
      if (xhr.upload) {
        xhr.upload.onprogress = function (event) {
          if (event && event.loaded) {
            progress("direct-upload", "active", uploadProgressLabel(event.loaded, event.lengthComputable ? event.total : file.size));
          }
        };
      }
      xhr.onload = function () {
        if (xhr.status >= 200 && xhr.status < 300) {
          progress("direct-upload", "active", "100%");
          resolve({ ok: true, status: xhr.status });
          return;
        }
        reject(new ConsoleError("direct-upload", "Storage rejected the direct upload (HTTP " + xhr.status + ").", xhr.status));
      };
      xhr.onerror = function () {
        reject(new ConsoleError("direct-upload", "Direct video upload failed before the clip job was created.", 0));
      };
      xhr.onabort = function () {
        reject(new ConsoleError("direct-upload", "Direct video upload was cancelled before the clip job was created.", 0));
      };
      xhr.ontimeout = function () {
        reject(new ConsoleError("direct-upload", "Direct video upload timed out. Check the video size and connection, then try again.", 0));
      };
      xhr.send(blobBody(file));
    });
  }

  function uploadBytesDirectly(fetchImpl, instructions, file, progress) {
    if (!instructions || !sanitizeText(instructions.url) || !sanitizeText(instructions.method)) {
      throw new ConsoleError("direct-upload", "Upload session did not include direct storage instructions.");
    }
    var report = typeof progress === "function" ? progress : function () {};
    if (fetchImpl === root.fetch && typeof root.XMLHttpRequest === "function") {
      return uploadBytesWithXhr(instructions, file, report);
    }
    var headers = Object.assign({}, instructions.headers || {});
    return fetchImpl(instructions.url, {
      method: instructions.method,
      headers: headers,
      body: blobBody(file)
    }).then(function (response) {
      if (!response.ok) {
        throw new ConsoleError("direct-upload", "Storage rejected the direct upload (HTTP " + response.status + ").", response.status);
      }
      return response;
    }).catch(function (err) {
      if (err instanceof ConsoleError) {
        throw err;
      }
      throw new ConsoleError("direct-upload", "Direct video upload failed before the clip job was created.", 0);
    });
  }

  function isYouTubeSourceUrl(value) {
    try {
      var url = new URL(sanitizeText(value));
      var host = url.hostname.replace(/^www\./, "").toLowerCase();
      return host === "youtube.com" || host.endsWith(".youtube.com") || host === "youtu.be";
    } catch (_err) {
      return false;
    }
  }

  function extensionForContentType(contentType) {
    var normalized = sanitizeText(contentType).split(";")[0].trim().toLowerCase();
    if (normalized === "video/quicktime") {
      return ".mov";
    }
    if (normalized === "video/webm") {
      return ".webm";
    }
    if (normalized === "video/x-matroska") {
      return ".mkv";
    }
    return ".mp4";
  }

  function filenameFromSourceUrl(sourceUrl, contentType) {
    try {
      var url = new URL(sourceUrl);
      var leaf = decodeURIComponent(url.pathname.split("/").filter(Boolean).pop() || "");
      if (leaf && /\.[a-z0-9]{2,5}$/i.test(leaf)) {
        return leaf.replace(/[\\/:*?"<>|\u0000-\u001f\u007f]+/g, "-");
      }
    } catch (_err) {}
    return "source-download" + extensionForContentType(contentType);
  }

  function namedBlobFile(blob, filename, contentType) {
    var type = sanitizeText(contentType) || sanitizeText(blob && blob.type) || "video/mp4";
    if (typeof root.File === "function") {
      return new root.File([blob], filename, { type: type });
    }
    return {
      name: filename,
      type: type,
      size: Number(blob && blob.size) || 0,
      blob: blob
    };
  }

  function blobBody(file) {
    return file && file.blob ? file.blob : file;
  }

  function responseHeader(response, name) {
    var headers = response && response.headers;
    if (!headers || typeof headers.get !== "function") {
      return "";
    }
    return sanitizeText(headers.get(name));
  }

  function downloadSourceLinkFile(fetchImpl, sourceUrl, progress) {
    var url = sanitizeText(sourceUrl);
    var report = typeof progress === "function" ? progress : function () {};
    if (!url) {
      throw new ConsoleError("metadata", "Paste a direct video URL or select a video file before submitting.");
    }
    report("upload-session", "active", "Downloading source in browser");
    return fetchImpl(url, { method: "GET" }).then(function (response) {
      if (!response.ok) {
        throw new ConsoleError("upload-session", "Browser source download failed (HTTP " + response.status + "). Use a direct video file URL with CORS enabled, or upload the file manually.", response.status);
      }
      var contentType = responseHeader(response, "Content-Type").split(";")[0].trim() || "video/mp4";
      if (contentType && contentType !== "application/octet-stream" && !contentType.toLowerCase().startsWith("video/")) {
        throw new ConsoleError("upload-session", "That link did not return a browser-readable video file. Download the video locally, choose the file, then start clipping.");
      }
      var readBody;
      if (typeof response.blob === "function") {
        readBody = response.blob();
      } else if (typeof response.arrayBuffer === "function") {
        readBody = response.arrayBuffer().then(function (buffer) { return new Blob([buffer], { type: contentType }); });
      } else {
        throw new ConsoleError("upload-session", "Browser source download did not expose video bytes. Use a direct video file URL with CORS enabled, or upload the file manually.");
      }
      return readBody.then(function (blob) {
        if (!blob || !(Number(blob.size) > 0)) {
          throw new ConsoleError("upload-session", "The browser downloaded an empty source file.");
        }
        return namedBlobFile(blob, filenameFromSourceUrl(url, contentType), contentType);
      });
    }).catch(function (err) {
      if (err instanceof ConsoleError) {
        throw err;
      }
      throw new ConsoleError("upload-session", "Browser source download failed before upload. Use a direct video file URL with CORS enabled, or upload the file manually.", 0);
    });
  }

  function resolveVideoDurationMs(file, fallbackDurationMs) {
    var fallback = Number(fallbackDurationMs);
    if (Number.isFinite(fallback) && fallback > 0) {
      return Promise.resolve(Math.max(1, Math.round(fallback)));
    }
    if (!root.document || !root.URL || typeof root.URL.createObjectURL !== "function") {
      return Promise.reject(new ConsoleError("metadata", "Enter a positive video duration before submitting."));
    }
    return new Promise(function (resolve, reject) {
      var video = root.document.createElement("video");
      var objectUrl = root.URL.createObjectURL(blobBody(file));
      var settled = false;
      var timeout = root.setTimeout(function () {
        finish(new ConsoleError("metadata", "Enter the video duration manually before submitting this source link."));
      }, 10000);
      function cleanup() {
        root.clearTimeout(timeout);
        root.URL.revokeObjectURL(objectUrl);
      }
      function finish(value) {
        if (settled) {
          return;
        }
        settled = true;
        cleanup();
        if (value instanceof ConsoleError) {
          reject(value);
          return;
        }
        resolve(value);
      }
      video.preload = "metadata";
      video.onloadedmetadata = function () {
        if (Number.isFinite(video.duration) && video.duration > 0) {
          finish(Math.max(1, Math.round(video.duration * 1000)));
          return;
        }
        finish(new ConsoleError("metadata", "Enter the video duration manually before submitting this source link."));
      };
      video.onerror = function () {
        finish(new ConsoleError("metadata", "Enter the video duration manually before submitting this source link."));
      };
      video.src = objectUrl;
    });
  }

  function advanceJobUntilDelivered(fetchImpl, backendUrl, headers, job, advancePayload, progress) {
    function advance(currentJob) {
      if (currentJob && currentJob.state === "delivered") {
        return currentJob;
      }
      if (currentJob && currentJob.state === "failed") {
        throw new ConsoleError("job-process", processingFailureMessage(currentJob), 200);
      }
      progress("job-process", "active");
      return callJson(fetchImpl, backendUrl + "/jobs/" + encodeURIComponent(currentJob.job_id) + "/advance", {
        method: "POST",
        headers: headers,
        body: JSON.stringify(advancePayload)
      }, "job-process").then(advance);
    }
    return advance(job);
  }



  function runWorkflow(options) {
    assertConfigured(options);
    var publishingPresetIds = requirePublishingPresetIds(options.publishingPresetIds);
    var sourceUrl = sanitizeText(options.sourceUrl);
    var isYouTube = sourceUrl && isYouTubeSourceUrl(sourceUrl);
    var hasFile = !!options.file && !sourceUrl;
    if (!hasFile && !sourceUrl) {
      throw new ConsoleError("metadata", "Paste a YouTube or direct video link, or select a video file before submitting.");
    }
    if (hasFile) {
      assertVideoFile(options.file);
    }
    var backendUrl = normalizeBackendUrl(options.backendUrl);
    var durationMs = isYouTube ? 0 : Number(options.durationMs);
    if (hasFile && (!Number.isFinite(durationMs) || durationMs <= 0)) {
      throw new ConsoleError("metadata", "Enter a positive video duration before submitting.");
    }
    var fetchImpl = options.fetchImpl || root.fetch;
    var progress = typeof options.progress === "function" ? options.progress : function () {};
    var headers = authHeaders(options.ownerToken);
    var sourceFile = hasFile ? options.file : null;
    var session;
    var job;

    function uploadPreparedSource(fileForUpload, resolvedDurationMs) {
      sourceFile = fileForUpload;
      durationMs = resolvedDurationMs;
      progress("upload-session", "active", "Creating upload session");
      return callJson(fetchImpl, backendUrl + "/uploads", {
        method: "POST",
        headers: headers,
        body: JSON.stringify(buildUploadPayload({
          ownerId: options.ownerId,
          accountId: options.accountId,
          file: fileForUpload,
          contentType: fileForUpload.type || options.contentType,
          durationMs: resolvedDurationMs
        }))
      }, "upload-session").then(function (payload) {
        session = payload;
        progress("upload-session", "done");
        progress("direct-upload", "active");
        return uploadBytesDirectly(fetchImpl, session.upload, fileForUpload, progress);
      }).then(function () {
        progress("direct-upload", "done");
      });
    }

    function prepareSource() {
      if (isYouTube) {
        progress("upload-session", "active", "Importing and saving YouTube video");
        return callJson(fetchImpl, backendUrl + "/imports/youtube", {
          method: "POST",
          headers: headers,
          body: JSON.stringify(withAccountScope({
            owner_id: sanitizeText(options.ownerId),
            source_url: sourceUrl
          }, options.accountId))
        }, "source-import").then(function (payload) {
          session = payload;
          progress("upload-session", "done");
          progress("direct-upload", "done");
        });
      }
      if (sourceUrl) {
        return downloadSourceLinkFile(fetchImpl, sourceUrl, progress)
          .then(function (downloadedFile) {
            return resolveVideoDurationMs(downloadedFile, durationMs).then(function (resolvedDurationMs) {
              return uploadPreparedSource(downloadedFile, resolvedDurationMs);
            });
          });
      }
      return uploadPreparedSource(options.file, durationMs);
    }

    return Promise.resolve().then(prepareSource)
      .then(function () {
        if (job) {
          return job;
        }
        progress("job-create", "active");
        return callJson(fetchImpl, backendUrl + "/jobs", {
          method: "POST",
          headers: headers,
          body: JSON.stringify(buildJobPayload({
            ownerId: options.ownerId,
            accountId: options.accountId,
            file: sourceFile,
            contentType: sourceFile && sourceFile.type || options.contentType,
            durationMs: durationMs,
            publishingPresetIds: publishingPresetIds,
            session: session
          }))
        }, "job-create");
      })
      .then(function (payload) {
        job = payload;
        if (typeof options.onJobCreated === "function") {
          options.onJobCreated(job);
        }
        progress("job-create", "done");
        var advancePayload = withAccountScope({
          auto_advance: true
        }, options.accountId);
        return advanceJobUntilDelivered(fetchImpl, backendUrl, headers, job, advancePayload, progress);
      })
      .then(function (payload) {
        job = payload;
        progress("job-process", "done");
        progress("delivery-fetch", "active");
        return fetchJobResult({
          fetchImpl: fetchImpl,
          backendUrl: backendUrl,
          jobId: job.job_id,
          ownerId: options.ownerId,
          ownerToken: options.ownerToken,
          accountId: options.accountId
        });
      })
      .then(function (result) {
        progress("delivery-fetch", "done");
        return result;
      })
      .finally(function () {
        sourceFile = null;
      });
  }

  function fetchSession(options) {
    var token = sanitizeText(options && options.ownerToken);
    if (!token) {
      return Promise.reject(new ConsoleError("auth", "Sign in with the Firebase admin account before continuing."));
    }
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, sessionUrl(options.backendUrl), {
      method: "GET",
      headers: authHeaders(token)
    }, "auth");
  }

  function fetchLibrary(options) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, libraryUrl(options.backendUrl, options.ownerId, options.accountId), {
      method: "GET",
      headers: authHeaders(options.ownerToken)
    }, "library-fetch");
  }

  function fetchJobResult(options) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, jobResultUrl(options.backendUrl, options.jobId, options.ownerId, options.accountId), {
      method: "GET",
      headers: authHeaders(options.ownerToken)
    }, "delivery-fetch");
  }

  function fetchCaptionTemplates(options) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, captionTemplatesUrl(options.backendUrl, options.ownerId), {
      method: "GET",
      headers: authHeaders(options.ownerToken)
    }, "caption-template");
  }

  function fetchPublishingPresets(options) {
    assertConfigured(options);
    return callJson(options.fetchImpl || root.fetch, publishingPresetsUrl(options.backendUrl, options.ownerId), {
      method: "GET",
      headers: authHeaders(options.ownerToken)
    }, "publishing-preset");
  }

  function publishingPresetPayload(ownerId, preset) {
    return {
      owner_id: sanitizeText(ownerId),
      display_name: sanitizeText(preset.display_name),
      platform_id: sanitizeText(preset.platform_id),
      video_style_id: sanitizeText(preset.video_style_id),
      subtitle_style: sanitizeText(preset.subtitle_style),
      caption_style_prompt: sanitizeText(preset.caption_style_prompt),
      max_caption_chars: Number(preset.max_caption_chars),
      caption_template_id: sanitizeText(preset.caption_template_id) || null
    };
  }

  function createPublishingPreset(options, preset) {
    assertConfigured(options);
    return callJson(options.fetchImpl || root.fetch, normalizeBackendUrl(options.backendUrl) + "/publishing-presets", {
      method: "POST",
      headers: authHeaders(options.ownerToken),
      body: JSON.stringify(publishingPresetPayload(options.ownerId, preset))
    }, "publishing-preset");
  }

  function updatePublishingPreset(options, presetId, preset) {
    assertConfigured(options);
    return callJson(options.fetchImpl || root.fetch, publishingPresetUrl(options.backendUrl, presetId, options.ownerId), {
      method: "PUT",
      headers: authHeaders(options.ownerToken),
      body: JSON.stringify(publishingPresetPayload(options.ownerId, preset))
    }, "publishing-preset");
  }

  function deletePublishingPreset(options, presetId) {
    assertConfigured(options);
    return callJson(options.fetchImpl || root.fetch, publishingPresetUrl(options.backendUrl, presetId, options.ownerId), {
      method: "DELETE",
      headers: authHeaders(options.ownerToken)
    }, "publishing-preset");
  }

  function fetchAccountPackages(options) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, accountPackagesUrl(options.backendUrl, options.ownerId), {
      method: "GET",
      headers: authHeaders(options.ownerToken)
    }, "account-package");
  }

  function createAccountPackage(options, account) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, normalizeBackendUrl(options.backendUrl) + "/accounts", {
      method: "POST",
      headers: authHeaders(options.ownerToken),
      body: JSON.stringify(accountPackagePayload(options.ownerId, account))
    }, "account-package");
  }

  function accountPackagePayload(ownerId, account) {
    return {
      owner_id: sanitizeText(ownerId),
      display_name: sanitizeText(account && account.display_name),
      niche: sanitizeText(account && account.niche)
    };
  }

  function createCaptionTemplate(options, template) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, normalizeBackendUrl(options.backendUrl) + "/caption-templates", {
      method: "POST",
      headers: authHeaders(options.ownerToken),
      body: JSON.stringify(captionTemplatePayload(options.ownerId, template))
    }, "caption-template");
  }

  function updateCaptionTemplate(options, templateId, template) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, captionTemplateUrl(options.backendUrl, templateId, options.ownerId), {
      method: "PUT",
      headers: authHeaders(options.ownerToken),
      body: JSON.stringify(captionTemplatePayload(options.ownerId, template))
    }, "caption-template");
  }

  function deleteCaptionTemplate(options, templateId) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, captionTemplateUrl(options.backendUrl, templateId, options.ownerId), {
      method: "DELETE",
      headers: authHeaders(options.ownerToken)
    }, "caption-template");
  }

  function captionTemplatePayload(ownerId, template) {
    return {
      owner_id: sanitizeText(ownerId),
      display_name: sanitizeText(template && template.display_name),
      platform_label: sanitizeText(template && template.platform_label),
      display_label: sanitizeText(template && template.display_label),
      caption_style_prompt: sanitizeText(template && template.caption_style_prompt)
    };
  }

  function humanStage(stage) {
    var labels = {
      auth: "owner authentication",
      metadata: "video metadata",
      "upload-session": "upload session creation",
      "source-import": "YouTube video import",
      "direct-upload": "direct Storage upload",
      "job-create": "clip job creation",
      "job-process": "clip job processing",
      "delivery-fetch": "delivery fetch",
      "library-fetch": "previous results fetch",
      "caption-template": "caption template request",
      "publishing-preset": "publishing preset request",
      "account-package": "account package request"
    };
    return labels[stage] || "request";
  }

  function formatMs(ms) {
    var totalSeconds = Math.max(0, Math.round(Number(ms || 0) / 1000));
    var hours = Math.floor(totalSeconds / 3600);
    var minutes = Math.floor((totalSeconds % 3600) / 60);
    var seconds = totalSeconds % 60;
    var prefix = hours > 0 ? hours + ":" + pad2(minutes) + ":" : minutes + ":";
    return prefix + pad2(seconds);
  }

  function pad2(value) {
    return String(value).padStart(2, "0");
  }

  function rangeLabel(range) {
    if (!range) {
      return "0:00–0:00";
    }
    return formatMs(range.start_ms) + "–" + formatMs(range.end_ms);
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function renderMetric(label, value) {
    return "<div class=\"metric-row\"><span>" + escapeHtml(label) + "</span><span>" + escapeHtml(value) + "</span></div>";
  }

  function formatStageLabel(value) {
    var labels = {
      created: "Create job",
      video_ingested: "Extract audio",
      audio_extracted: "Transcribe audio",
      transcribed: "Select highlights",
      highlights_selected: "Render clips",
      clips_rendered: "Attach narration",
      narration_attached: "Generate captions",
      text_outputs_generated: "Deliver package"
    };
    return labels[value] || formatState(value).replace(/_/g, " ");
  }

  function renderStageTimings(timings) {
    if (!Array.isArray(timings) || !timings.length) {
      return renderMetric("Stage timings", "Not measured yet");
    }
    return timings.map(function (timing) {
      var label = formatStageLabel(timing && timing.stage);
      var status = timing && timing.status === "failed" ? "failed" : "done";
      var suffix = timing && timing.error ? " · " + sanitizeText(timing.error) : "";
      return renderMetric(label, formatMs(timing && timing.duration_ms) + " · " + status + suffix);
    }).join("");
  }


  function formatState(value) {
    if (value === "narration_attached") {
      return "clips_ready";
    }
    return value || "unknown";
  }

  function renderResults(target, payload) {
    var job = payload.job || {};
    var delivery = payload.delivery || {};
    var source = job.source || {};
    var highlights = Array.isArray(job.highlights) ? job.highlights : [];
    var clips = Array.isArray(delivery.clip_assets) ? delivery.clip_assets : [];
    var fullText = delivery.full_text_output || job.full_text_output || {};
    var highlightText = Array.isArray(delivery.highlight_text_outputs) ? delivery.highlight_text_outputs : [];
    var sourceVideo = payload.source_video || null;

    target.className = "results-grid";
    target.innerHTML = [
      "<article class=\"result-card result-card--telemetry\"><h3>Job telemetry</h3>",
      renderMetric("Job id", job.job_id || "unknown"),
      renderMetric("State", formatState(job.state)),
      renderMetric("Filename", source.filename || "unknown"),
      renderMetric("Duration", formatMs(source.duration_ms)),
      renderMetric("Content type", source.content_type || "unknown"),
      renderStageTimings(job.stage_timings),
      "</article>",
      renderSourceVideo(sourceVideo, source),
      renderDeliveryPackage(clips, highlights, highlightText, publishingPresetsForResult(job, delivery)),
      "<article class=\"result-card result-card--wide\"><div class=\"result-card__head\"><div><p class=\"section-kicker\">Full text</p><h3>Transcript and summary</h3></div>" +
      renderFullTextDownload(fullText, job) + "</div>",
      "<p>" + escapeHtml(fullText.summary || "No summary returned.") + "</p>",
      "<div class=\"transcript-box\">" + escapeHtml(fullText.transcript_text || "No transcript returned.") + "</div>",
      "</article>"
    ].join("");
    bindCopyButtons(target);
  }

  function renderSourceVideo(sourceVideo, source) {
    var filename = (sourceVideo && sourceVideo.filename) || source.filename || "original source";
    var contentType = (sourceVideo && sourceVideo.content_type) || source.content_type || "unknown";
    var downloadUrl = sourceVideo && sourceVideo.download_url;
    var access = isBrowserReadableUrl(downloadUrl)
      ? "<a class=\"download-link\" href=\"" + escapeHtml(String(downloadUrl).trim()) + "\" target=\"_blank\" rel=\"noopener\">Open source video</a>"
      : "<span class=\"download-link download-link--disabled\">" + escapeHtml((sourceVideo && sourceVideo.unavailable_reason) || "Original source video access is unavailable.") + "</span>";
    return "<article class=\"result-card result-card--source\"><div class=\"result-card__head\"><div><p class=\"section-kicker\">Source</p><h3>Original source</h3></div>" + access + "</div>" +
      "<p class=\"card-note\">Long-form source used to create this delivery. Clip-specific captions remain paired with each rendered clip below.</p>" +
      renderMetric("Filename", filename) +
      renderMetric("Content type", contentType) +
      "</article>";
  }

  function renderFullTextDownload(fullText, job) {
    var downloadUrl = fullText && fullText.download_url;
    if (isBrowserReadableUrl(downloadUrl)) {
      var safeUrl = String(downloadUrl).trim();
      return "<a class=\"download-link\" href=\"" + escapeHtml(safeUrl) + "\" download=\"" + escapeHtml(transcriptMetadataFilename(job)) + "\">Download transcript/metadata</a>";
    }
    return "<span class=\"download-link download-link--disabled\">Transcript/metadata download unavailable</span>";
  }

  function isBrowserReadableUrl(value) {
    return typeof value === "string" && /^(https?:|file:|local:)/.test(value.trim());
  }

  function transcriptMetadataFilename(job) {
    var rawJobId = String((job && job.job_id) || "grand-wizard");
    var safeJobId = rawJobId.replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "") || "grand-wizard";
    return safeJobId + "-transcript-metadata.json";
  }

  function renderLibrary(target, payload, onSelect) {
    var jobs = payload && Array.isArray(payload.jobs) ? payload.jobs : [];
    target.className = jobs.length ? "library-list" : "library-empty";
    if (!jobs.length) {
      target.innerHTML = "<p>No finished clip packages for this account yet.</p>";
      return;
    }
    target.innerHTML = jobs.map(function (job) {
      var completedAt = job.completed_at || "Completion time unavailable";
      var searchText = [job.filename, job.job_id, completedAt, job.duration_ms, job.clip_count].map(function (item) {
        return sanitizeText(item);
      }).join(" ").toLowerCase();
      return "<details class=\"library-job\" data-library-job data-search=\"" + escapeHtml(searchText) + "\" open><summary><div><h3>" +
        escapeHtml(job.filename || job.job_id || "Delivered job") + "</h3><p class=\"library-job__meta\">" + escapeHtml(completedAt) + " · " +
        escapeHtml(formatMs(job.duration_ms)) + " · " + escapeHtml(String(job.clip_count || 0)) + " clip(s)</p></div><span aria-hidden=\"true\">⌄</span></summary>" +
        "<div class=\"library-job__actions\"><button class=\"ghost-button\" type=\"button\" data-job-id=\"" + escapeHtml(job.job_id) + "\">Open results</button></div></details>";
    }).join("");
    Array.prototype.forEach.call(target.querySelectorAll("[data-job-id]"), function (button) {
      button.addEventListener("click", function () {
        if (typeof onSelect === "function") {
          onSelect(button.getAttribute("data-job-id"));
        }
      });
    });
  }

  function renderRecentWork(els, payload, onSelect) {
    if (!els || !els.recentWorkList) {
      return;
    }
    var jobs = payload && Array.isArray(payload.jobs) ? payload.jobs.slice(0, 5) : [];
    if (!jobs.length) {
      els.recentWorkList.innerHTML = "<p>No finished clip packages for this account yet.</p>";
      return;
    }
    els.recentWorkList.innerHTML = jobs.map(function (job) {
      var label = job.filename || job.job_id || "Finished clip package";
      var meta = (job.completed_at || "Completion time unavailable") + " · " + String(job.clip_count || 0) + " clip(s)";
      return "<button type=\"button\" data-recent-job-id=\"" + escapeHtml(job.job_id) + "\"><strong>" + escapeHtml(label) + "</strong><span>" + escapeHtml(meta) + "</span></button>";
    }).join("");
    Array.prototype.forEach.call(els.recentWorkList.querySelectorAll("[data-recent-job-id]"), function (button) {
      button.addEventListener("click", function () {
        if (typeof onSelect === "function") {
          onSelect(button.getAttribute("data-recent-job-id"));
        }
      });
    });
  }

  function applyLibrarySearch(els) {
    if (!els || !els.library || !els.globalSearch) {
      return;
    }
    var query = sanitizeText(els.globalSearch.value).toLowerCase();
    var items = els.library.querySelectorAll("[data-library-job]");
    if (!items.length) {
      if (els.libraryCount) {
        els.libraryCount.textContent = "0 finished package(s)";
      }
      return;
    }
    var visible = 0;
    Array.prototype.forEach.call(items, function (item) {
      var matches = !query || sanitizeText(item.getAttribute("data-search")).indexOf(query) >= 0;
      item.hidden = !matches;
      if (matches) {
        visible += 1;
      }
    });
    if (els.libraryCount) {
      els.libraryCount.textContent = query ? String(visible) + " of " + String(items.length) + " shown" : String(items.length) + " finished package(s)";
    }
  }

  function openLibraryJob(els, jobId) {
    hideError(els.libraryErrorCard);
    var session = templateRequestOptions(els);
    var accountId = accountIdValue(els.accountId && els.accountId.value);
    return fetchJobResult({
      backendUrl: els.backendUrl.value,
      ownerToken: els.ownerToken.value,
      ownerId: els.ownerId.value,
      jobId: jobId,
      accountId: els.accountId && els.accountId.value
    }).then(function (result) {
      if (!requestOwnerIsCurrent(els, session) || accountId !== accountIdValue(els.accountId && els.accountId.value)) { return; }
      renderResults(els.previousResults || els.results, result);
      els.calendarClipPackages = els.calendarClipPackages || {};
      els.calendarClipPackages[sanitizeText(result && result.job && result.job.job_id) || sanitizeText(jobId)] = result;
      renderHourlyCalendar(els);
    }).catch(function (err) {
      if (requestOwnerIsCurrent(els, session)) { showLibraryError(els, err); }
    });
  }

  function toCalendarHourStart(date) {
    var start = new Date(date && typeof date.getTime === "function" ? date.getTime() : Date.now());
    start.setMinutes(0, 0, 0);
    return start;
  }

  function addCalendarHours(date, hours) {
    var shifted = new Date(date.getTime());
    shifted.setHours(shifted.getHours() + hours);
    return shifted;
  }

  function defaultCalendarStart(date) {
    return addCalendarHours(toCalendarHourStart(date), -CALENDAR_PAST_HOURS);
  }

  function requestFrame(callback) {
    if (root && typeof root.requestAnimationFrame === "function") {
      return root.requestAnimationFrame(callback);
    }
    return root.setTimeout(callback, 16);
  }

  function resetCalendarRailScroll(els) {
    var rail = els && els.calendarHours;
    if (!rail) {
      return;
    }
    requestFrame(function () {
      if (typeof rail.scrollTo === "function") {
        rail.scrollTo({ left: 0, behavior: "smooth" });
      } else {
        rail.scrollLeft = 0;
      }
    });
  }

  function bindSmoothCalendarWheel(els) {
    var rail = els && els.calendarHours;
    if (!rail || rail.__grandWizardSmoothWheelBound || typeof rail.addEventListener !== "function") {
      return;
    }
    rail.__grandWizardSmoothWheelBound = true;
    var targetLeft = Number(rail.scrollLeft || 0);
    var velocity = 0;
    var animating = false;

    function maxScrollLeft() {
      return Math.max(0, Number(rail.scrollWidth || 0) - Number(rail.clientWidth || 0));
    }

    function clampScroll(left) {
      return Math.max(0, Math.min(maxScrollLeft(), left));
    }

    function normalizedWheelDelta(event) {
      var dominant = Math.abs(event.deltaX || 0) > Math.abs(event.deltaY || 0) ? event.deltaX : event.deltaY;
      if (event.deltaMode === 1) {
        dominant *= 18;
      } else if (event.deltaMode === 2) {
        dominant *= Number(rail.clientWidth || 1);
      }
      if (dominant > 520) {
        return 520;
      }
      if (dominant < -520) {
        return -520;
      }
      return dominant;
    }

    function animateScroll() {
      var current = Number(rail.scrollLeft || 0);
      var distance = targetLeft - current;
      velocity = (velocity + distance * 0.16) * 0.72;
      var next = clampScroll(current + velocity);
      rail.scrollLeft = next;
      if ((next === 0 || next === maxScrollLeft()) && Math.abs(distance) < 1) {
        velocity = 0;
      }
      if (Math.abs(targetLeft - next) < 0.5 && Math.abs(velocity) < 0.35) {
        rail.scrollLeft = targetLeft;
        velocity = 0;
        animating = false;
        return;
      }
      requestFrame(animateScroll);
    }

    rail.addEventListener("wheel", function (event) {
      if (!event) {
        return;
      }
      var delta = normalizedWheelDelta(event);
      if (!delta || maxScrollLeft() <= 0) {
        return;
      }
      event.preventDefault();
      targetLeft = clampScroll((animating ? targetLeft : Number(rail.scrollLeft || 0)) + delta * 1.15);
      velocity += delta * 0.045;
      if (!animating) {
        animating = true;
        requestFrame(animateScroll);
      }
    }, { passive: false });
  }

  function calendarSlotId(date) {
    return date.toISOString();
  }

  function calendarStorageKey(ownerId, accountId) {
    var owner = sanitizeText(ownerId) || "owner-browser";
    var account = sanitizeText(accountId) || DEFAULT_ACCOUNT_ID;
    return CALENDAR_STORAGE_PREFIX + "." + owner + "." + account;
  }

  function normalizeCalendarSlot(slot) {
    if (!slot || typeof slot !== "object") {
      return { clipIds: [], clipDetails: {}, templateIds: [], caption: "" };
    }
    var details = {};
    var sourceDetails = slot.clipDetails && typeof slot.clipDetails === "object" ? slot.clipDetails : {};
    Object.keys(sourceDetails).forEach(function (clipId) {
      var snapshot = sanitizeCalendarClipSnapshot(sourceDetails[clipId]);
      if (snapshot.clip_id) {
        details[snapshot.clip_id] = snapshot;
      }
    });
    return {
      clipIds: sanitizeTextArray(slot.clipIds).concat(sanitizeTextArray(slot.jobIds)),
      clipDetails: details,
      templateIds: sanitizeTextArray(slot.templateIds),
      caption: sanitizeText(slot.caption)
    };
  }

  function loadHourlyCalendar(storage, ownerId, accountId) {
    var empty = { slots: {} };
    if (!storage || typeof storage.getItem !== "function") {
      return empty;
    }
    try {
      var parsed = JSON.parse(storage.getItem(calendarStorageKey(ownerId, accountId)) || "{}");
      var sourceSlots = parsed && typeof parsed === "object" && parsed.slots && typeof parsed.slots === "object" ? parsed.slots : {};
      var slots = {};
      Object.keys(sourceSlots).forEach(function (slotId) {
        slots[slotId] = normalizeCalendarSlot(sourceSlots[slotId]);
      });
      return { slots: slots };
    } catch (err) {
      return empty;
    }
  }

  function saveHourlyCalendar(storage, ownerId, accountId, plan) {
    if (!storage || typeof storage.setItem !== "function") {
      return;
    }
    storage.setItem(calendarStorageKey(ownerId, accountId), JSON.stringify(plan || { slots: {} }));
  }

  function addClipToHourlyCalendarSlot(storage, ownerId, accountId, slotId, clipId, clipSnapshot) {
    var cleanSlotId = sanitizeText(slotId);
    var cleanClipId = sanitizeText(clipId);
    if (!cleanSlotId || !cleanClipId) {
      return null;
    }
    var plan = loadHourlyCalendar(storage, ownerId, accountId);
    var slot = normalizeCalendarSlot(plan.slots[cleanSlotId]);
    if (slot.clipIds.indexOf(cleanClipId) === -1) {
      slot.clipIds = slot.clipIds.concat(cleanClipId);
    }
    var snapshot = sanitizeCalendarClipSnapshot(clipSnapshot);
    if (snapshot.clip_id) {
      slot.clipDetails[snapshot.clip_id] = snapshot;
    }
    plan.slots[cleanSlotId] = slot;
    saveHourlyCalendar(storage, ownerId, accountId, plan);
    return slot;
  }

  function addJobToHourlyCalendarSlot(storage, ownerId, accountId, slotId, jobId) {
    return addClipToHourlyCalendarSlot(storage, ownerId, accountId, slotId, jobId);
  }

  function selectedValues(select) {
    return Array.prototype.map.call(select.selectedOptions || [], function (option) {
      return sanitizeText(option.value);
    }).filter(Boolean);
  }

  function selectedLabels(items, ids, idKey, labelKey) {
    var labels = [];
    var selected = {};
    sanitizeTextArray(ids).forEach(function (id) { selected[id] = true; });
    items.forEach(function (item) {
      var id = sanitizeText(item && item[idKey]);
      if (id && selected[id]) {
        labels.push(sanitizeText(item[labelKey] || id));
      }
    });
    return labels;
  }

  function selectedItems(items, ids, idKey) {
    var selected = {};
    sanitizeTextArray(ids).forEach(function (id) { selected[id] = true; });
    return items.filter(function (item) {
      var id = sanitizeText(item && item[idKey]);
      return id && selected[id];
    });
  }

  function calendarClipId(jobId, clip, index) {
    var raw = sanitizeText((clip && (clip.asset_id || clip.highlight_id || clip.filename || clip.uri || clip.download_url)) || "clip-" + String(index + 1));
    return sanitizeText(jobId) + "::" + raw;
  }

  function captionStyleItemsForTextOutput(textOutput, preset) {
    if (preset) {
      return textOutput && textOutput.by_platform && textOutput.by_platform[preset.platform_id]
        ? [{ style_id: preset.preset_id, label: preset.display_name + " · " + platformLabel(preset.platform_id) }] : [];
    }
    var styles = [];
    var templates = textOutput && textOutput.by_caption_template ? textOutput.by_caption_template : {};
    Object.keys(templates).forEach(function (templateId) {
      var copy = templates[templateId] || {};
      styles.push({
        style_id: sanitizeText(templateId),
        label: sanitizeText(copy.display_label || copy.template_name || templateId) + (copy.platform_label ? " · " + sanitizeText(copy.platform_label) : "")
      });
    });
    var platforms = textOutput && textOutput.by_platform ? textOutput.by_platform : {};
    Object.keys(platforms).forEach(function (platformId) {
      var copy = platforms[platformId] || {};
      styles.push({
        style_id: sanitizeText(platformId),
        label: sanitizeText(copy.headline || platformId)
      });
    });
    return styles.filter(function (style) { return style.style_id && style.label; });
  }

  function sanitizeCalendarClipSnapshot(clip) {
    if (!clip || typeof clip !== "object") {
      return {
        clip_id: "",
        job_id: "",
        publishing_preset_id: "",
        label: "",
        filename: "",
        range: "",
        download_url: "",
        styles: []
      };
    }
    return {
      clip_id: sanitizeText(clip.clip_id),
      job_id: sanitizeText(clip.job_id),
      publishing_preset_id: sanitizeText(clip.publishing_preset_id),
      label: sanitizeText(clip.label),
      filename: sanitizeText(clip.filename),
      range: sanitizeText(clip.range),
      download_url: isBrowserReadableUrl(clip.download_url) ? String(clip.download_url).trim() : "",
      styles: Array.isArray(clip.styles) ? clip.styles.map(function (style) {
        return {
          style_id: sanitizeText(style && style.style_id),
          label: sanitizeText(style && style.label)
        };
      }).filter(function (style) { return style.style_id && style.label; }) : []
    };
  }

  function clipDetailsForIds(clips, clipIds) {
    var byId = {};
    clips.forEach(function (clip) {
      byId[clip.clip_id] = sanitizeCalendarClipSnapshot(clip);
    });
    var details = {};
    sanitizeTextArray(clipIds).forEach(function (clipId) {
      if (byId[clipId]) {
        details[clipId] = byId[clipId];
      }
    });
    return details;
  }

  function buildCalendarClipItems(packagesByJobId) {
    var packages = packagesByJobId && typeof packagesByJobId === "object" ? packagesByJobId : {};
    var clips = [];
    Object.keys(packages).forEach(function (jobId) {
      var payload = packages[jobId] || {};
      var job = payload.job || {};
      var delivery = payload.delivery || {};
      var highlights = Array.isArray(job.highlights) ? job.highlights : [];
      var clipAssets = Array.isArray(delivery.clip_assets) ? delivery.clip_assets : [];
      var highlightText = Array.isArray(delivery.highlight_text_outputs) ? delivery.highlight_text_outputs : [];
      clipAssets.forEach(function (clip, index) {
        var highlight = findHighlightForClip(clip, index, highlights);
        var textOutput = findTextForHighlight(highlight, clip, index, highlightText);
        var preset = presetForVariant(clip, highlight, publishingPresetsForResult(job, delivery));
        textOutput = textForPreset(textOutput, preset);
        var filename = sanitizeText(clip && (clip.filename || clip.asset_id)) || "clip-" + String(index + 1) + ".mp4";
        clips.push({
          clip_id: calendarClipId(job.job_id || jobId, clip, index),
          job_id: sanitizeText(job.job_id || jobId),
          publishing_preset_id: preset ? preset.preset_id : "",
          label: (preset ? preset.display_name + " · " + platformLabel(preset.platform_id) + " · " : "") + sanitizeText((highlight && highlight.title) || filename),
          filename: filename,
          range: rangeLabel((clip && clip.source_range) || (highlight && highlight.source_range)),
          download_url: clipDownloadUrl(clip),
          styles: captionStyleItemsForTextOutput(textOutput, preset)
        });
      });
    });
    return clips;
  }

  function clipJobIdFromCalendarClipId(clipId) {
    var value = sanitizeText(clipId);
    var separator = value.indexOf("::");
    return separator > 0 ? value.slice(0, separator) : "";
  }

  function missingScheduledClipJobIds(plan, knownClipIds) {
    var missing = {};
    var slots = plan && plan.slots ? plan.slots : {};
    Object.keys(slots).forEach(function (slotId) {
      var slot = normalizeCalendarSlot(slots[slotId]);
      slot.clipIds.forEach(function (clipId) {
        if (knownClipIds[clipId] || slot.clipDetails[clipId]) {
          return;
        }
        var jobId = clipJobIdFromCalendarClipId(clipId);
        if (jobId) {
          missing[jobId] = true;
        }
      });
    });
    return Object.keys(missing);
  }

  function persistHydratedClipDetails(storage, ownerId, accountId, payload) {
    var job = payload && payload.job ? payload.job : {};
    var jobId = sanitizeText(job.job_id);
    if (!jobId) {
      return;
    }
    var packages = {};
    packages[jobId] = payload;
    var hydratedClips = buildCalendarClipItems(packages).map(sanitizeCalendarClipSnapshot);
    var hydratedById = {};
    hydratedClips.forEach(function (clip) {
      hydratedById[clip.clip_id] = clip;
    });
    var plan = loadHourlyCalendar(storage, ownerId, accountId);
    Object.keys(plan.slots).forEach(function (slotId) {
      var slot = normalizeCalendarSlot(plan.slots[slotId]);
      var changed = false;
      slot.clipIds.forEach(function (clipId) {
        if (hydratedById[clipId]) {
          slot.clipDetails[clipId] = hydratedById[clipId];
          changed = true;
        }
      });
      if (changed) {
        plan.slots[slotId] = slot;
      }
    });
    saveHourlyCalendar(storage, ownerId, accountId, plan);
  }

  function hydrateScheduledClipDetails(els, storage, ownerId, accountId, plan, missingJobIds) {
    if (!missingJobIds.length || !els || !els.backendUrl || !els.ownerToken || !els.ownerId) {
      return Promise.resolve();
    }
    var backendUrl = sanitizeText(els.backendUrl.value);
    var ownerToken = sanitizeText(els.ownerToken.value);
    if (!backendUrl || !ownerToken || !ownerId) {
      return Promise.resolve();
    }
    var session = templateRequestOptions(els);
    els.calendarHydratingClipJobs = els.calendarHydratingClipJobs || {};
    var fetches = missingJobIds.filter(function (jobId) {
      if (els.calendarHydratingClipJobs[jobId]) {
        return false;
      }
      els.calendarHydratingClipJobs[jobId] = true;
      return true;
    }).map(function (jobId) {
      return fetchJobResult({
        backendUrl: backendUrl,
        ownerToken: ownerToken,
        ownerId: ownerId,
        accountId: accountId,
        jobId: jobId,
        fetchImpl: els.fetchImpl
      }).then(function (payload) {
        if (!requestOwnerIsCurrent(els, session) || accountId !== accountIdValue(els.accountId && els.accountId.value)) { return; }
        els.calendarClipPackages = els.calendarClipPackages || {};
        els.calendarClipPackages[jobId] = payload;
        persistHydratedClipDetails(storage, ownerId, accountId, payload);
      }).catch(function () {}).finally(function () {
        delete els.calendarHydratingClipJobs[jobId];
      });
    });
    if (!fetches.length) {
      return Promise.resolve();
    }
    return Promise.all(fetches).then(function () {
      if (requestOwnerIsCurrent(els, session)) { renderHourlyCalendar(els); }
    });
  }
  function renderScheduledClip(clip, selectedTemplateLabels) {
    var styleLabels = [];
    clip.styles.map(function (style) { return style.label; }).concat(clip.publishing_preset_id ? [] : selectedTemplateLabels).forEach(function (label) {
      if (label && styleLabels.indexOf(label) === -1) {
        styleLabels.push(label);
      }
    });
    var styleText = styleLabels.length ? styleLabels.join(" / ") : "No caption styles attached yet";
    var download = clip.download_url
      ? "<a class=\"calendar-download\" href=\"" + escapeHtml(clip.download_url) + "\" download=\"" + escapeHtml(clip.filename) + "\">Download</a>"
      : "<span class=\"calendar-download calendar-download--disabled\">No download</span>";
    return "<div class=\"calendar-scheduled-clip\"><div><strong>" + escapeHtml(clip.label) + "</strong><span>" + escapeHtml(clip.range) + " · " + escapeHtml(clip.filename) + "</span><p>Styles: " + escapeHtml(styleText) + "</p></div>" + download + "</div>";
  }

  function calendarTimeLabel(date) {
    return date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }

  function calendarDateLabel(date) {
    return date.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
  }

  function renderCalendarOptions(items, idKey, labelKey, selectedIds, emptyLabel) {
    if (!items.length) {
      return "<option value=\"\" disabled>" + escapeHtml(emptyLabel) + "</option>";
    }
    var selected = {};
    sanitizeTextArray(selectedIds).forEach(function (id) { selected[id] = true; });
    return items.map(function (item) {
      var id = sanitizeText(item && item[idKey]);
      var label = sanitizeText(item && item[labelKey]) || id;
      if (!id) {
        return "";
      }
      return "<option value=\"" + escapeHtml(id) + "\"" + (selected[id] ? " selected" : "") + ">" + escapeHtml(label) + "</option>";
    }).join("");
  }

  function renderHourlyCalendar(els) {
    if (!els || !els.calendarHours) {
      return;
    }
    var settings = readSettings(els);
    var accountId = accountIdValue(els.accountId && els.accountId.value);
    var calendarStorage = els.storage || root.localStorage;
    var ownerId = settings.ownerId;
    var nowHour = toCalendarHourStart(new Date());
    if (!els.calendarStart) {
      els.calendarStart = defaultCalendarStart(new Date());
    }
    var jobs = (els.libraryPayload && Array.isArray(els.libraryPayload.jobs)) ? els.libraryPayload.jobs : [];
    var templates = Array.isArray(els.captionTemplates) ? els.captionTemplates : [];
    var plan = loadHourlyCalendar(calendarStorage, ownerId, accountId);
    var templateItems = templates.map(function (template) {
      var templateId = sanitizeText(template && template.template_id);
      return {
        template_id: templateId,
        label: sanitizeText(template.display_name || templateId || "Caption style") + (template.platform_label ? " · " + sanitizeText(template.platform_label) : "")
      };
    }).filter(function (template) { return template.template_id; });
    var clipItems = buildCalendarClipItems(els.calendarClipPackages).map(sanitizeCalendarClipSnapshot);
    var clipIdsByValue = {};
    var clipById = {};
    clipItems.forEach(function (clip) { clipIdsByValue[clip.clip_id] = true; clipById[clip.clip_id] = clip; });
    var missingClipJobIds = missingScheduledClipJobIds(plan, clipIdsByValue);
    if (missingClipJobIds.length) {
      els.calendarHydrationPromise = hydrateScheduledClipDetails(els, calendarStorage, ownerId, accountId, plan, missingClipJobIds);
    }
    Object.keys(plan.slots).forEach(function (slotId) {
      var slot = normalizeCalendarSlot(plan.slots[slotId]);
      Object.keys(slot.clipDetails).forEach(function (clipId) {
        if (!clipIdsByValue[clipId]) {
          clipItems.push(slot.clipDetails[clipId]);
          clipIdsByValue[clipId] = true;
          clipById[clipId] = slot.clipDetails[clipId];
        }
      });
    });
    if (els.calendarAccountLabel) {
      els.calendarAccountLabel.textContent = "Showing past and upcoming slots from " + calendarDateLabel(els.calendarStart) + " for " + accountId + ". Open a finished job, then drag individual clips onto the rail.";
    }
    if (els.calendarPrev) {
      els.calendarPrev.disabled = false;
    }
    if (els.calendarClipTray) {
      els.calendarClipTray.innerHTML = clipItems.length ? clipItems.map(function (clip) {
        var styleCount = clip.styles.length ? String(clip.styles.length) + " caption style(s)" : "No generated caption styles";
        return "<button class=\"calendar-clip\" type=\"button\" draggable=\"true\" data-calendar-drag-clip=\"" + escapeHtml(clip.clip_id) + "\"><strong>" + escapeHtml(clip.label) + "</strong><span>" + escapeHtml(clip.range) + " · " + escapeHtml(styleCount) + "</span></button>";
      }).join("") : (jobs.length
        ? "<p class=\"library-empty\">Open a job from Delivered jobs to load its individual clips here.</p>"
        : "<p class=\"library-empty\">Load finished work, then open a job to drag individual clips into the schedule.</p>");
    }
    var slots = [];
    for (var i = 0; i < CALENDAR_SLOT_COUNT; i += 1) {
      var slotTime = addCalendarHours(els.calendarStart, i);
      var slotId = calendarSlotId(slotTime);
      var slot = normalizeCalendarSlot(plan.slots[slotId]);
      var selectedClips = selectedItems(clipItems, slot.clipIds, "clip_id");
      var attachedTemplates = selectedLabels(templateItems, slot.templateIds, "template_id", "label");
      var planned = selectedClips.length || attachedTemplates.length || slot.caption;
      var slotClass = "calendar-slot" + (planned ? " is-planned" : "");
      if (slotTime.getTime() < nowHour.getTime()) {
        slotClass += " is-past";
      } else if (slotTime.getTime() === nowHour.getTime()) {
        slotClass += " is-current";
      }
      slots.push(
        "<article class=\"" + slotClass + "\" data-calendar-slot=\"" + escapeHtml(slotId) + "\" tabindex=\"0\">" +
          "<div class=\"calendar-slot__time\"><div><strong>" + escapeHtml(calendarTimeLabel(slotTime)) + "</strong><span>" + escapeHtml(calendarDateLabel(slotTime)) + "</span></div><span>" + escapeHtml(String(i + 1).padStart(2, "0")) + "</span></div>" +
          "<div class=\"calendar-drop-zone\" data-calendar-drop>Drop individual clips here</div>" +
          "<label><span>Assign or edit clips</span><select multiple data-calendar-clips " + (clipItems.length ? "" : "disabled") + ">" + renderCalendarOptions(clipItems, "clip_id", "label", slot.clipIds, "Open a job to load individual clips first") + "</select></label>" +
          "<label><span>Reusable prompt notes for legacy clips</span><select multiple data-calendar-styles " + (templateItems.length ? "" : "disabled") + ">" + renderCalendarOptions(templateItems, "template_id", "label", slot.templateIds, "Load or create caption styles first") + "</select><small>Publishing-preset clips keep their own matched post caption. These notes do not change that pairing.</small></label>" +
          "<label><span>Caption / notes for this hour</span><textarea data-calendar-caption placeholder=\"Hook, caption angle, CTA, hashtags...\">" + escapeHtml(slot.caption) + "</textarea></label>" +
          "<div class=\"calendar-slot__clip-list\">" + (selectedClips.length ? selectedClips.map(function (clip) { return renderScheduledClip(clip, attachedTemplates); }).join("") : "<p class=\"calendar-slot__summary\">No clips scheduled yet.</p>") + "</div>" +
          "<button class=\"ghost-button ghost-button--strong\" type=\"button\" data-calendar-save>Save assignment</button>" +
        "</article>"
      );
    }
    els.calendarHours.innerHTML = slots.join("");

    Array.prototype.forEach.call((els.calendarClipTray && els.calendarClipTray.querySelectorAll ? els.calendarClipTray.querySelectorAll("[data-calendar-drag-clip]") : []), function (clip) {
      clip.addEventListener("dragstart", function (event) {
        var clipId = clip.getAttribute("data-calendar-drag-clip");
        if (event.dataTransfer) {
          event.dataTransfer.effectAllowed = "copy";
          event.dataTransfer.setData("application/x-grandwizard-clip", clipId);
          event.dataTransfer.setData("text/plain", clipId);
        }
      });
    });

    function saveCard(card) {
      var slotId = card.getAttribute("data-calendar-slot");
      var clipSelect = card.querySelector("[data-calendar-clips]");
      var styleSelect = card.querySelector("[data-calendar-styles]");
      var captionInput = card.querySelector("[data-calendar-caption]");
      var selectedClipIds = clipSelect ? selectedValues(clipSelect) : [];
      plan.slots[slotId] = normalizeCalendarSlot({
        clipIds: selectedClipIds,
        clipDetails: clipDetailsForIds(clipItems, selectedClipIds),
        templateIds: styleSelect ? selectedValues(styleSelect) : [],
        caption: captionInput ? captionInput.value : ""
      });
      saveHourlyCalendar(calendarStorage, ownerId, accountId, plan);
      renderHourlyCalendar(els);
    }

    Array.prototype.forEach.call(els.calendarHours.querySelectorAll("[data-calendar-save]"), function (button) {
      button.addEventListener("click", function () {
        var card = button.closest("[data-calendar-slot]");
        if (card) {
          saveCard(card);
        }
      });
    });

    Array.prototype.forEach.call(els.calendarHours.querySelectorAll("[data-calendar-slot]"), function (card) {
      card.addEventListener("dragover", function (event) {
        event.preventDefault();
        if (event.dataTransfer) {
          event.dataTransfer.dropEffect = "copy";
        }
        card.classList.add("is-drop-target");
      });
      card.addEventListener("dragleave", function () {
        card.classList.remove("is-drop-target");
      });
      card.addEventListener("drop", function (event) {
        event.preventDefault();
        card.classList.remove("is-drop-target");
        var clipId = event.dataTransfer && (event.dataTransfer.getData("application/x-grandwizard-clip") || event.dataTransfer.getData("text/plain"));
        clipId = sanitizeText(clipId);
        if (!clipIdsByValue[clipId]) {
          return;
        }
        var slotId = card.getAttribute("data-calendar-slot");
        addClipToHourlyCalendarSlot(calendarStorage, ownerId, accountId, slotId, clipId, clipById[clipId]);
        renderHourlyCalendar(els);
      });
    });
  }

  function loadLibraryForActiveAccount(els) {
    if (!els || !els.library) {
      return Promise.resolve({ jobs: [] });
    }
    hideError(els.libraryErrorCard);
    var session = templateRequestOptions(els);
    var accountId = accountIdValue(els.accountId && els.accountId.value);
    if (els.libraryCount) {
      els.libraryCount.textContent = "Loading account clips";
    }
    if (els.loadLibrary) {
      els.loadLibrary.disabled = true;
    }
    return fetchLibrary({
      backendUrl: els.backendUrl.value,
      ownerToken: els.ownerToken.value,
      ownerId: els.ownerId.value,
      accountId: els.accountId && els.accountId.value
    }).then(function (payload) {
      if (!requestOwnerIsCurrent(els, session) || accountId !== accountIdValue(els.accountId && els.accountId.value)) { return payload; }
      renderLibrary(els.library, payload, function (jobId) {
        openLibraryJob(els, jobId);
      });
      els.libraryPayload = payload;
      renderHourlyCalendar(els);
      renderRecentWork(els, payload, function (jobId) {
        if (root.document) {
          showView(root.document, "previous-clips", true);
        }
        if (root.location) {
          root.location.hash = "#previous-clips";
        }
        openLibraryJob(els, jobId);
      });
      applyLibrarySearch(els);
      return payload;
    }).catch(function (err) {
      if (requestOwnerIsCurrent(els, session)) { showLibraryError(els, err); }
      throw err;
    }).finally(function () {
      if (!requestOwnerIsCurrent(els, session)) { return; }
      if (els.loadLibrary) {
        els.loadLibrary.disabled = false;
      }
    });
  }

  function refreshAccountWorkspace(els, storage) {
    saveSettings(storage, readSettings(els));
    updateSetupPrompts(els);
    var accounts = loadAndRenderAccountPackages(els).catch(function (err) {
      showAccountError(els, err);
      return { accounts: [] };
    });
    var library = loadLibraryForActiveAccount(els).catch(function () {
      return { jobs: [] };
    });
    return Promise.all([accounts, library]);
  }

  function selectAccountFolder(els, storage, accountId, destination) {
    if (els && els.accountId) {
      els.accountId.value = accountIdValue(accountId);
    }
    if (storage) {
      saveSettings(storage, readSettings(els));
    }
    if (els) {
      els.calendarClipPackages = {};
    }
    updateSetupPrompts(els);
    loadLibraryForActiveAccount(els).catch(function () {});
    if (els && els.captionTemplateList) {
      loadAndRenderCaptionTemplates(els).catch(function () {});
    }
    if (root.location) {
      root.location.hash = "#" + (destination || "current-job");
    }
    if (root.document) {
      showView(root.document, destination || "current-job", true);
    }
  }

  function createAccountFromInputs(els, storage, nameInput, nicheInput, button) {
    saveSettings(storage, readSettings(els));
    updateSetupPrompts(els);
    hideError(els.accountError);
    hideError(els.homeAccountError);
    if (button) {
      button.disabled = true;
    }
    return createAccountPackage(accountRequestOptions(els), {
      display_name: nameInput && nameInput.value,
      niche: nicheInput && nicheInput.value
    }).then(function (payload) {
      var account = payload && payload.account ? payload.account : payload;
      if (els.accountId && account && account.account_id) {
        els.accountId.value = account.account_id;
        saveSettings(storage, readSettings(els));
      }
      if (nameInput) {
        nameInput.value = "";
      }
      if (nicheInput) {
        nicheInput.value = "";
      }
      return loadAndRenderAccountPackages(els).then(function () {
        return loadLibraryForActiveAccount(els);
      }).then(function () {
        if (root.location) {
          root.location.hash = "#current-job";
        }
        if (root.document) {
          showView(root.document, "current-job", true);
        }
      });
    }).catch(function (err) {
      showAccountError(els, err);
      throw err;
    }).finally(function () {
      if (button) {
        button.disabled = false;
      }
    });
  }

  function publishingPresetsForResult(job, delivery) {
    return Array.isArray(delivery.publishing_presets) && delivery.publishing_presets.length
      ? delivery.publishing_presets : (job.selected_publishing_presets || []);
  }

  function presetForVariant(clip, highlight, presets) {
    var id = sanitizeText((clip && clip.publishing_preset_id) || (highlight && highlight.publishing_preset_id));
    if (!id) { return null; }
    return presets.filter(function (preset) { return preset.preset_id === id; })[0] ||
      { preset_id: id, display_name: "Unavailable preset: " + id, platform_id: "" };
  }

  function renderVariantLabel(preset) {
    if (!preset) { return ""; }
    return "<div class=\"variant-label\"><strong>" + escapeHtml(preset.display_name) + "</strong><span>" +
      escapeHtml(platformLabel(preset.platform_id)) + "</span></div><p class=\"card-note\">" +
      escapeHtml(videoStyleDescription(preset.video_style)) + (preset.subtitle_style ? " · Subtitles: " + escapeHtml(preset.subtitle_style) : "") + "</p>";
  }

  function textForPreset(textOutput, preset) {
    if (!preset || !textOutput) { return textOutput; }
    var platforms = textOutput.by_platform || {};
    var matched = {};
    if (preset.platform_id && platforms[preset.platform_id]) { matched[preset.platform_id] = platforms[preset.platform_id]; }
    return { highlight_id: textOutput.highlight_id, by_platform: matched };
  }

  function captionDownload(caption, name) {
    return "<a class=\"download-link\" href=\"data:text/plain;charset=utf-8," + escapeHtml(encodeURIComponent(caption)) +
      "\" download=\"" + escapeHtml(String(name).replace(/[^A-Za-z0-9._-]+/g, "-") + "-caption.txt") + "\">Download caption</a>";
  }

  function renderDeliveryPackage(clips, highlights, highlightText, presets) {
    if (!clips.length && !highlights.length && !highlightText.length) {
      return "<article class=\"result-card result-card--wide\"><h3>Clip delivery</h3><p>No clips, highlights, or platform copy returned.</p></article>";
    }

    var usedTextIds = {};
    var cards = clips.map(function (clip, index) {
      var highlight = findHighlightForClip(clip, index, highlights);
      var textOutput = findTextForHighlight(highlight, clip, index, highlightText);
      if (textOutput && textOutput.highlight_id) {
        usedTextIds[textOutput.highlight_id] = true;
      }
      return renderClipDeliveryCard(clip, highlight, textOutput, index, presetForVariant(clip, highlight, presets));
    });

    highlightText.forEach(function (textOutput, index) {
      var textId = sanitizeText(textOutput && textOutput.highlight_id);
      if (textId && usedTextIds[textId]) {
        return;
      }
      var highlight = textId ? findHighlightById(highlights, textId) : (presets.length ? null : highlights[index] || null);
      cards.push(renderCaptionOnlyCard(highlight, textOutput, index, presetForVariant(null, highlight, presets)));
    });

    if (!cards.length) {
      cards = highlights.map(function (highlight, index) {
        return renderCaptionOnlyCard(highlight, null, index, presetForVariant(null, highlight, presets));
      });
    }
    var representedPresetIds = Object.create(null);
    clips.forEach(function (clip) { representedPresetIds[clip.publishing_preset_id] = true; });
    highlights.forEach(function (highlight) { representedPresetIds[highlight.publishing_preset_id] = true; });
    var unrepresentedPresets = presets.filter(function (preset) { return !representedPresetIds[preset.preset_id]; });
    var selectionNotice = unrepresentedPresets.length
      ? "<p class=\"card-note\" role=\"status\">No complete clips passed editorial review for " +
        unrepresentedPresets.map(function (preset) { return escapeHtml(preset.display_name); }).join(", ") +
        ". The approved clips from your other presets are included below.</p>"
      : "";

    return "<article class=\"result-card result-card--wide\"><div class=\"result-card__head\"><div><p class=\"section-kicker\">Delivery</p><h3>Clip downloads with matching copy</h3></div></div>" +
      "<p class=\"card-note\">On iPhone, confirm Safari's Download prompt. Files save to Files &rarr; Downloads. To add a video to Photos, open it in Files and choose Share &rarr; Save Video.</p>" +
      selectionNotice + "<div class=\"delivery-list\">" + cards.join("") + "</div></article>";
  }

  function renderClipDeliveryCard(clip, highlight, textOutput, index, preset) {
    var filename = clip.filename || clip.asset_id || "clip-" + String(index + 1) + ".mp4";
    var title = (highlight && highlight.title) || filename;
    var reason = (highlight && highlight.reason) || "No highlight description returned.";
    var downloadUrl = clipDownloadUrl(clip);
    var action = downloadUrl
      ? "<a class=\"download-link\" href=\"" + escapeHtml(downloadUrl) + "\" download=\"" + escapeHtml(filename) + "\">Download clip</a>"
      : "<span class=\"download-link download-link--disabled\">Download unavailable</span>";
    if (isBrowserReadableUrl(clip.subtitle_download_url)) {
      action += "<a class=\"download-link\" href=\"" + escapeHtml(clip.subtitle_download_url.trim()) + "\" download=\"" +
        escapeHtml(filename.replace(/\.[^.]+$/, "") + ".srt") + "\">Download SRT</a>";
    }
    return "<section class=\"delivery-card\"><div class=\"delivery-card__top\"><div><p class=\"section-kicker\">Clip " + escapeHtml(String(index + 1)) + "</p><h4>" +
      escapeHtml(title) + "</h4><p>" + escapeHtml(reason) + "</p></div><span class=\"timecode\">" + escapeHtml(rangeLabel(clip.source_range || (highlight && highlight.source_range))) + "</span></div>" +
      renderVariantLabel(preset) +
      (downloadUrl ? "<video class=\"clip-preview\" controls preload=\"none\" src=\"" + escapeHtml(downloadUrl) + "\" aria-label=\"" + escapeHtml(title + (preset ? " · " + preset.display_name : "")) + "\"></video>" : "") +
      "<div class=\"asset-row\"><div><strong>" + escapeHtml(filename) + "</strong><p>" +
      escapeHtml((clip.video_codec || "video") + " / " + (clip.audio_codec || "audio")) + " · " + escapeHtml(String(clip.byte_size || 0)) + " bytes</p></div><div class=\"settings-actions\">" + action + "</div></div>" +
      renderPlatformCopy(textForPreset(textOutput, preset)) + "</section>";
  }

  function renderCaptionOnlyCard(highlight, textOutput, index, preset) {
    var title = (highlight && highlight.title) || "Highlight copy";
    var reason = (highlight && highlight.reason) || "Caption output without a downloadable clip in this delivery.";
    return "<section class=\"delivery-card delivery-card--caption-only\"><div class=\"delivery-card__top\"><div><p class=\"section-kicker\">Caption " + escapeHtml(String(index + 1)) + "</p><h4>" +
      escapeHtml(title) + "</h4><p>" + escapeHtml(reason) + "</p></div><span class=\"timecode\">" + escapeHtml(rangeLabel(highlight && highlight.source_range)) + "</span></div>" +
      renderVariantLabel(preset) + renderPlatformCopy(textForPreset(textOutput, preset)) + "</section>";
  }

  function renderPlatformCopy(textOutput) {
    var platforms = textOutput && textOutput.by_platform ? textOutput.by_platform : {};
    var templates = textOutput && textOutput.by_caption_template ? textOutput.by_caption_template : {};
    var platformIds = Object.keys(platforms);
    var templateIds = Object.keys(templates);
    if (!platformIds.length && !templateIds.length) {
      return "<p class=\"card-note\">No captions returned for this clip.</p>";
    }
    var platformMarkup = platformIds.map(function (platformId) {
      var copy = platforms[platformId] || {};
      var caption = copy.caption || "";
      var tags = Array.isArray(copy.tags) ? copy.tags : [];
      return "<section class=\"platform-copy\"><div class=\"copy-head\"><div><p class=\"section-kicker\">" + escapeHtml(platformId) + "</p><h5>" +
        escapeHtml(copy.headline || "Platform caption") + "</h5></div><div class=\"settings-actions\"><button class=\"copy-button\" type=\"button\" data-copy=\"" +
        escapeHtml(caption) + "\">Copy caption</button>" + captionDownload(caption, (textOutput.highlight_id || "clip") + "-" + platformId) + "</div></div>" +
        "<div class=\"caption-box\">" + escapeHtml(caption) + "</div><div class=\"tag-row\">" + tags.map(function (tag) {
          return "<span>" + escapeHtml(tag) + "</span>";
        }).join("") + "</div></section>";
    });
    var templateMarkup = templateIds.map(function (templateId) {
      var copy = templates[templateId] || {};
      var caption = copy.caption || "";
      return "<section class=\"platform-copy platform-copy--template\"><div class=\"copy-head\"><div><p class=\"section-kicker\">" +
        escapeHtml(copy.platform_label || "Caption template") + "</p><h5>" + escapeHtml(copy.display_label || copy.template_name || templateId) +
        "</h5></div><div class=\"settings-actions\"><button class=\"copy-button\" type=\"button\" data-copy=\"" + escapeHtml(caption) + "\">Copy caption</button>" +
        captionDownload(caption, (textOutput.highlight_id || "clip") + "-" + templateId) + "</div></div>" +
        "<div class=\"caption-box\">" + escapeHtml(caption) + "</div><p class=\"card-note\">Template: " +
        escapeHtml(copy.template_name || templateId) + "</p></section>";
    });
    return "<div class=\"platform-copy-list\">" + platformMarkup.concat(templateMarkup).join("") + "</div>";
  }

  function clipDownloadUrl(clip) {
    var direct = clip && clip.download_url;
    if (isBrowserReadableUrl(direct)) {
      return String(direct).trim();
    }
    var uri = clip && clip.uri;
    if (isBrowserReadableUrl(uri)) {
      return String(uri).trim();
    }
    return "";
  }

  function findHighlightForClip(clip, index, highlights) {
    var highlightId = sanitizeText(clip && clip.highlight_id);
    if (highlightId) { return findHighlightById(highlights, highlightId); }
    if ((clip && clip.publishing_preset_id) || highlights.some(function (highlight) { return !!highlight.publishing_preset_id; })) { return null; }
    return findHighlightByRange(highlights, clip && clip.source_range) || highlights[index] || null;
  }

  function findTextForHighlight(highlight, clip, index, highlightText) {
    var highlightId = sanitizeText((clip && clip.highlight_id) || (highlight && highlight.highlight_id));
    if (highlightId) {
      return highlightText.filter(function (item) { return sanitizeText(item && item.highlight_id) === highlightId; })[0] || null;
    }
    if ((clip && clip.publishing_preset_id) || (highlight && highlight.publishing_preset_id)) { return null; }
    return highlightText[index] || null;
  }

  function findHighlightById(highlights, highlightId) {
    if (!highlightId) {
      return null;
    }
    return highlights.filter(function (highlight) {
      return sanitizeText(highlight && highlight.highlight_id) === highlightId;
    })[0] || null;
  }

  function findHighlightByRange(highlights, range) {
    var key = rangeKey(range);
    if (!key) {
      return null;
    }
    return highlights.filter(function (highlight) {
      return rangeKey(highlight && highlight.source_range) === key;
    })[0] || null;
  }

  function rangeKey(range) {
    if (!range) {
      return "";
    }
    return String(Number(range.start_ms || 0)) + ":" + String(Number(range.end_ms || 0));
  }

  function bindCopyButtons(target) {
    Array.prototype.forEach.call(target.querySelectorAll("[data-copy]"), function (button) {
      button.addEventListener("click", function () {
        if (!root.navigator || !root.navigator.clipboard) {
          return;
        }
        root.navigator.clipboard.writeText(button.getAttribute("data-copy") || "").then(function () {
          button.textContent = "Copied";
          root.setTimeout(function () { button.textContent = "Copy caption"; }, 1200);
        });
      });
    });
  }

  function progressPercent(detail) {
    var match = sanitizeText(detail).match(/^(\d+(?:\.\d+)?)%$/);
    if (!match) {
      return null;
    }
    var percent = Number(match[1]);
    if (!Number.isFinite(percent)) {
      return null;
    }
    return Math.max(0, Math.min(100, percent));
  }

  function setStepMeter(item, state, detail) {
    var meter = item.querySelector("[role=\"progressbar\"]");
    if (!meter) {
      return;
    }
    var fill = meter.querySelector("span");
    var exactPercent = progressPercent(detail);
    var percent = 0;
    meter.removeAttribute("data-progress-mode");
    if (state === "done") {
      percent = 100;
      meter.setAttribute("aria-valuenow", "100");
      meter.setAttribute("aria-valuetext", "Complete");
    } else if (state === "active" && exactPercent !== null) {
      percent = exactPercent;
      meter.setAttribute("aria-valuenow", String(Math.round(exactPercent)));
      meter.setAttribute("aria-valuetext", sanitizeText(detail));
    } else if (state === "active") {
      percent = 42;
      meter.removeAttribute("aria-valuenow");
      meter.setAttribute("aria-valuetext", "In progress");
      meter.setAttribute("data-progress-mode", "indeterminate");
    } else if (state === "error") {
      percent = exactPercent === null ? 100 : exactPercent;
      meter.setAttribute("aria-valuenow", String(Math.round(percent)));
      meter.setAttribute("aria-valuetext", "Stopped");
    } else {
      meter.setAttribute("aria-valuenow", "0");
      meter.setAttribute("aria-valuetext", "Not started");
    }
    if (fill) {
      fill.style.width = percent + "%";
    }
  }

  function resetSteps(container) {
    Array.prototype.forEach.call(container.querySelectorAll("li"), function (item) {
      item.classList.remove("is-active", "is-done", "is-error");
      item.removeAttribute("data-progress");
      setStepMeter(item, "pending");
    });
  }

  function markStep(container, step, state, detail) {
    var item = container.querySelector("[data-step=\"" + step + "\"]");
    if (!item) {
      return;
    }
    item.classList.remove("is-active", "is-done", "is-error");
    item.classList.add("is-" + state);
    var cleanDetail = sanitizeText(detail);
    setStepMeter(item, state, cleanDetail);
    if (cleanDetail && state === "active") {
      item.setAttribute("data-progress", cleanDetail);
    } else {
      item.removeAttribute("data-progress");
    }
  }

  function markErrorStep(container, stage) {
    var step = STEP_ORDER.indexOf(stage) >= 0 ? stage : "upload-session";
    markStep(container, step, "error");
  }

  function loadSettings(storage) {
    return {
      backendUrl: DEFAULT_API_BASE_URL,
      ownerToken: "",
      ownerId: storage.getItem(STORAGE_KEYS.ownerId) || "owner-browser",
      accountId: accountIdValue(storage.getItem(STORAGE_KEYS.accountId))
    };
  }

  function saveSettings(storage, settings) {
    storage.setItem(STORAGE_KEYS.ownerId, sanitizeText(settings.ownerId) || "owner-browser");
    storage.setItem(STORAGE_KEYS.accountId, accountIdValue(settings.accountId));
  }

  function clearSettings(storage) {
    Object.keys(STORAGE_KEYS).forEach(function (key) {
      if (typeof storage.removeItem === "function") {
        storage.removeItem(STORAGE_KEYS[key]);
      } else {
        storage.setItem(STORAGE_KEYS[key], "");
      }
    });
  }

  function currentViewFromHash(hash) {
    var view = String(hash || "").replace(/^#\/?/, "");
    return VIEW_NAMES.indexOf(view) >= 0 ? view : "accounts";
  }

  function showView(document, viewName, focusPanel) {
    var activeView = VIEW_NAMES.indexOf(viewName) >= 0 ? viewName : "accounts";
    var shell = typeof document.getElementById === "function" ? document.getElementById("app-shell") : null;
    if (shell && shell.classList) {
      shell.classList.remove("is-account-home");
      if (activeView === "accounts") {
        shell.classList.add("is-account-home");
      }
    }
    Array.prototype.forEach.call(document.querySelectorAll("[data-view-panel]"), function (panel) {
      var isActive = panel.getAttribute("data-view-panel") === activeView;
      panel.hidden = !isActive;
      panel.classList.remove("is-active");
      if (isActive) {
        panel.classList.add("is-active");
        if (focusPanel && typeof panel.focus === "function") {
          panel.focus();
        }
      }
    });
    Array.prototype.forEach.call(document.querySelectorAll("[data-view-link]"), function (link) {
      var isActive = link.getAttribute("data-view-link") === activeView;
      link.classList.remove("is-active");
      if (isActive) {
        link.classList.add("is-active");
      }
      if (typeof link.setAttribute === "function") {
        if (isActive) {
          link.setAttribute("aria-current", "page");
        } else if (typeof link.removeAttribute === "function") {
          link.removeAttribute("aria-current");
        }
      }
    });
    return activeView;
  }



  function accountRequestOptions(els) {
    return {
      backendUrl: els.backendUrl.value,
      ownerToken: els.ownerToken.value,
      ownerId: els.ownerId.value
    };
  }

  function loadAndRenderAccountPackages(els) {
    if (!els.accountId) {
      return Promise.resolve({ accounts: [] });
    }
    hideError(els.accountError);
    hideError(els.homeAccountError);
    return fetchAccountPackages(accountRequestOptions(els)).then(function (payload) {
      var accounts = payload && Array.isArray(payload.accounts) ? payload.accounts : [];
      renderAccountPackages(els.accountId, accounts);
      renderAccountFolders(els.accountFolderList, accounts, accountIdValue(els.accountId.value), function (accountId) {
        selectAccountFolder(els, els.storage, accountId, "current-job");
      });
      updateAccountFolderCount(els, payload);
      return payload;
    });
  }

  function renderAccountPackages(select, accounts) {
    if (!select) {
      return;
    }
    var current = accountIdValue(select.value);
    var fallback = [{ account_id: DEFAULT_ACCOUNT_ID, display_name: "Default account", niche: "Legacy/default workspace" }];
    var items = Array.isArray(accounts) && accounts.length ? accounts : fallback;
    var seen = {};
    select.innerHTML = items.filter(function (account) {
      var accountId = accountIdValue(account && account.account_id);
      if (seen[accountId]) {
        return false;
      }
      seen[accountId] = true;
      return true;
    }).map(function (account) {
      var accountId = accountIdValue(account && account.account_id);
      var label = sanitizeText(account && account.display_name) || accountId;
      var selected = accountId === current ? " selected" : "";
      return "<option value=\"" + escapeHtml(accountId) + "\"" + selected + ">" + escapeHtml(label) + "</option>";
    }).join("");
    if (!seen[current] && typeof select.insertAdjacentHTML === "function") {
      select.insertAdjacentHTML("beforeend", "<option value=\"" + escapeHtml(current) + "\" selected>" + escapeHtml(current) + "</option>");
    }
  }

  function renderAccountFolders(target, accounts, currentAccountId, onSelect) {
    if (!target) {
      return;
    }
    var fallback = [{ account_id: DEFAULT_ACCOUNT_ID, display_name: "Default account", niche: "Legacy/default workspace" }];
    var items = Array.isArray(accounts) && accounts.length ? accounts : fallback;
    var current = accountIdValue(currentAccountId);
    target.className = items.length ? "account-folder-grid" : "account-folder-grid account-folder-grid--empty";
    target.innerHTML = items.map(function (account) {
      var accountId = accountIdValue(account && account.account_id);
      var label = sanitizeText(account && account.display_name) || accountId;
      var niche = sanitizeText(account && account.niche) || "No niche note yet";
      var selected = accountId === current ? " is-selected" : "";
      return "<button class=\"account-folder" + selected + "\" type=\"button\" data-account-folder=\"" + escapeHtml(accountId) + "\"><span class=\"account-folder__icon\" aria-hidden=\"true\"></span><span><strong>" +
        escapeHtml(label) + "</strong><small>" + escapeHtml(niche) + "</small></span></button>";
    }).join("");
    Array.prototype.forEach.call(target.querySelectorAll("[data-account-folder]"), function (button) {
      button.addEventListener("click", function () {
        if (typeof onSelect === "function") {
          onSelect(button.getAttribute("data-account-folder"));
        }
      });
    });
  }

  function updateAccountFolderCount(els, payload) {
    if (!els || !els.accountFolderCount) {
      return;
    }
    var accounts = payload && Array.isArray(payload.accounts) ? payload.accounts : [];
    els.accountFolderCount.textContent = accounts.length ? String(accounts.length) + " account folder(s)" : "No accounts yet";
  }
  function templateRequestOptions(els) {
    return {
      backendUrl: els.backendUrl.value,
      ownerToken: els.ownerToken.value,
      ownerId: els.ownerId.value,
      sessionEpoch: els.sessionEpoch
    };
  }

  function loadAndRenderCaptionTemplates(els) {
    if (!els.captionTemplateList) {
      return Promise.resolve({ templates: [] });
    }
    var options = templateRequestOptions(els);
    var version = els.templateRequestVersion = (els.templateRequestVersion || 0) + 1;
    function current() {
      return version === els.templateRequestVersion && requestOwnerIsCurrent(els, options);
    }
    hideError(els.captionTemplateError);
    return fetchCaptionTemplates(options).then(function (payload) {
      if (!current()) { return payload; }
      var templates = payload && Array.isArray(payload.templates) ? payload.templates : [];
      els.captionTemplates = templates;
      els.templatesReady = true;
      renderCaptionTemplates(els, templates);
      renderPresetTemplateOptions(els);
      renderPublishingPresets(els);
      renderHourlyCalendar(els);
      return payload;
    }).catch(function (err) {
      if (current()) {
        els.templatesReady = false;
        showTemplateError(els, err);
        renderPresetTemplateOptions(els);
        renderPublishingPresets(els);
      }
      throw err;
    });
  }

  function readCaptionTemplateForm(els) {
    return {
      display_name: els.captionTemplateName.value,
      platform_label: els.captionTemplatePlatform.value,
      display_label: els.captionTemplateDisplayLabel.value,
      caption_style_prompt: els.captionTemplatePrompt.value
    };
  }

  function resetCaptionTemplateForm(els) {
    if (!els.captionTemplateId) {
      return;
    }
    els.captionTemplateId.value = "";
    els.captionTemplateName.value = "";
    els.captionTemplatePlatform.value = "";
    els.captionTemplateDisplayLabel.value = "";
    els.captionTemplatePrompt.value = "";
    els.saveCaptionTemplate.textContent = "Create template";
    if (els.cancelCaptionTemplateEdit) {
      els.cancelCaptionTemplateEdit.hidden = true;
    }
  }

  function editCaptionTemplateForm(els, template) {
    els.captionTemplateId.value = sanitizeText(template && template.template_id);
    els.captionTemplateName.value = sanitizeText(template && template.display_name);
    els.captionTemplatePlatform.value = sanitizeText(template && template.platform_label);
    els.captionTemplateDisplayLabel.value = sanitizeText(template && template.display_label);
    els.captionTemplatePrompt.value = sanitizeText(template && template.caption_style_prompt);
    els.saveCaptionTemplate.textContent = "Update template";
    if (els.cancelCaptionTemplateEdit) {
      els.cancelCaptionTemplateEdit.hidden = false;
    }
  }

  function renderCaptionTemplates(els, templates) {
    var items = Array.isArray(templates) ? templates : [];
    renderCaptionTemplateManager(els.captionTemplateList, items, function (template) {
      editCaptionTemplateForm(els, template);
    }, function (templateId) {
      var options = templateRequestOptions(els);
      deleteCaptionTemplate(options, templateId).then(function () {
        if (!requestOwnerIsCurrent(els, options)) { return; }
        return loadAndRenderCaptionTemplates(els);
      }).catch(function (err) {
        if (requestOwnerIsCurrent(els, options)) { showTemplateError(els, err); }
      });
    });
  }

  function renderCaptionTemplateManager(target, templates, onEdit, onDelete) {
    if (!target) {
      return;
    }
    target.className = templates.length ? "template-list" : "template-list template-list--empty";
    if (!templates.length) {
      target.innerHTML = "<p>No backend caption templates for this owner yet.</p>";
      return;
    }
    target.innerHTML = templates.map(function (template) {
      return "<article class=\"template-card\"><div><p class=\"section-kicker\">" + escapeHtml(template.platform_label) + "</p><h4>" +
        escapeHtml(template.display_name) + "</h4><p>" + escapeHtml(template.display_label) + "</p></div><div class=\"settings-actions\">" +
        "<button class=\"ghost-button\" type=\"button\" data-edit-template=\"" + escapeHtml(template.template_id) + "\">Edit</button>" +
        "<button class=\"ghost-button\" type=\"button\" data-delete-template=\"" + escapeHtml(template.template_id) + "\">Delete</button></div></article>";
    }).join("");
    Array.prototype.forEach.call(target.querySelectorAll("[data-edit-template]"), function (button) {
      button.addEventListener("click", function () {
        var templateId = button.getAttribute("data-edit-template");
        var template = templates.filter(function (item) { return sanitizeText(item.template_id) === templateId; })[0];
        if (template && typeof onEdit === "function") {
          onEdit(template);
        }
      });
    });
    Array.prototype.forEach.call(target.querySelectorAll("[data-delete-template]"), function (button) {
      button.addEventListener("click", function () {
        if (typeof onDelete === "function") {
          onDelete(button.getAttribute("data-delete-template"));
        }
      });
    });
  }

  function platformLabel(platformId) {
    return { instagram_reels: "Instagram Reels", tiktok: "TikTok", x: "X / Twitter" }[platformId] || sanitizeText(platformId);
  }

  function videoStyleDescription(style) {
    if (!style) { return "Video style unavailable"; }
    var layouts = { source: "Original framing", speaker: "Speaker-focused vertical", fit: "Full-frame vertical fit" };
    var duration = Number(style.min_duration_ms) / 1000 + "–" + Number(style.max_duration_ms) / 1000 + "s";
    return duration + " · " + (layouts[style.layout] || style.layout) + " · " + style.pacing + " pacing";
  }

  function requestOwnerIsCurrent(els, options) {
    return els.ownerId.value === options.ownerId && els.sessionEpoch === options.sessionEpoch && !!els.ownerToken.value;
  }

  function presetSelectionKey(ownerId) {
    return "grandWizard.publishingPresetSelection." + encodeURIComponent(ownerId);
  }

  function savePresetSelection(els) {
    try {
      if (els.storage && els.presetOwnerId) {
        els.storage.setItem(presetSelectionKey(els.presetOwnerId), JSON.stringify(els.selectedPresetIds || []));
      }
    } catch (err) { /* Selection remains usable when device storage is unavailable. */ }
  }

  function clearPublishingPresets(els) {
    els.presetRequestVersion = (els.presetRequestVersion || 0) + 1;
    els.presetOwnerId = "";
    els.presetCatalog = null;
    els.presetsReady = false;
    els.selectedPresetIds = null;
    [els.jobPresetList, els.publishingPresetList].forEach(function (target) {
      if (target) { target.innerHTML = "<p>Sign in to load publishing presets.</p>"; }
    });
    hideError(els.jobPresetError);
    hideError(els.publishingPresetError);
    resetPublishingPresetForm(els);
    renderPresetStyleOptions(els);
  }

  function showPresetError(els, err, jobOnly) {
    var message = sanitizeText(err && err.message ? err.message : err);
    (jobOnly ? [els.jobPresetError] : [els.publishingPresetError, els.jobPresetError]).forEach(function (card) {
      if (card) { card.hidden = false; card.textContent = message; }
    });
  }

  function loadAndRenderPublishingPresets(els) {
    if (!els.jobPresetList) { return Promise.resolve(null); }
    var options = templateRequestOptions(els);
    options.fetchImpl = root.fetch;
    if (els.presetOwnerId !== options.ownerId) {
      clearPublishingPresets(els);
      els.presetOwnerId = options.ownerId;
      try {
        var saved = JSON.parse(els.storage && els.storage.getItem(presetSelectionKey(options.ownerId)) || "null");
        if (Array.isArray(saved)) { els.selectedPresetIds = sanitizeTextArray(saved); }
      } catch (err) { /* Invalid device preferences do not override catalog defaults. */ }
    }
    var version = els.presetRequestVersion = (els.presetRequestVersion || 0) + 1;
    function current() { return version === els.presetRequestVersion && requestOwnerIsCurrent(els, options); }
    els.presetsReady = false;
    renderPublishingPresets(els);
    showPresetError(els, "Loading publishing presets. Wait before starting.", true);
    return Promise.resolve().then(function () { return fetchPublishingPresets(options); }).then(function (payload) {
      if (!current()) { return payload; }
      if (!payload || !Array.isArray(payload.presets) || !payload.presets.length ||
          !Array.isArray(payload.video_styles) || !payload.video_styles.length ||
          !Array.isArray(payload.subtitle_styles) || !payload.subtitle_styles.length ||
          !Array.isArray(payload.default_preset_ids)) {
        throw new ConsoleError("publishing-preset", "Publishing preset catalog is unavailable. Reload presets before starting.");
      }
      els.presetCatalog = payload;
      els.presetsReady = true;
      if (els.selectedPresetIds === null) {
        els.selectedPresetIds = sanitizeTextArray(payload.default_preset_ids);
        savePresetSelection(els);
      }
      hideError(els.publishingPresetError);
      renderPresetStyleOptions(els);
      renderPublishingPresets(els);
      return payload;
    }).catch(function (err) {
      if (current()) {
        els.presetsReady = false;
        renderPublishingPresets(els);
        showPresetError(els, "Publishing presets unavailable: " + sanitizeText(err.message) + " Reload presets to retry; no legacy format will be used.");
      }
      throw err;
    });
  }

  function presetAvailability(els, preset) {
    var catalog = els.presetCatalog || {};
    if (!(catalog.video_styles || []).some(function (style) { return style.style_id === (preset.video_style || {}).style_id; })) {
      return "Video style unavailable";
    }
    if (!(catalog.subtitle_styles || []).some(function (style) { return style.style_id === preset.subtitle_style; })) {
      return "Subtitle style unavailable";
    }
    if (preset.caption_template_id) {
      if (!els.templatesReady) { return "Linked caption styles unavailable; reload caption styles in Settings"; }
      if (!(els.captionTemplates || []).some(function (template) { return template.template_id === preset.caption_template_id; })) {
        return "Linked caption style was removed; edit this preset in Settings";
      }
    }
    return "";
  }

  function renderPublishingPresetSelection(target, presets, selectedIds, disabled, availability) {
    if (!target) { return; }
    var ids = selectedIds || [];
    var groups = [];
    presets.forEach(function (preset) { if (groups.indexOf(preset.platform_id) < 0) { groups.push(preset.platform_id); } });
    target.className = "preset-selection-list";
    target.innerHTML = groups.map(function (platformId) {
      return "<fieldset class=\"preset-group\"><legend>" + escapeHtml(platformLabel(platformId)) + "</legend>" +
        presets.filter(function (preset) { return preset.platform_id === platformId; }).map(function (preset) {
          var issue = availability ? availability(preset) : "";
          var captionPrompt = sanitizeText(preset.caption_style_prompt);
          return "<label class=\"preset-option\"><input type=\"checkbox\" name=\"publishing-preset\" value=\"" + escapeHtml(preset.preset_id) + "\"" +
            (ids.indexOf(preset.preset_id) >= 0 ? " checked" : "") + (disabled ? " disabled" : "") + "><span class=\"preset-option__body\"><strong>" +
            escapeHtml(preset.display_name) + "</strong><small>" + escapeHtml(videoStyleDescription(preset.video_style)) + "</small><small>Subtitles: " +
            escapeHtml(preset.subtitle_style) + " · " + escapeHtml(preset.max_caption_chars) + " caption characters max</small><small class=\"preset-copy-preview\" title=\"" +
            escapeHtml(captionPrompt) + "\">" + (preset.caption_template_id ? "Linked caption style: " : "Post caption: ") +
            escapeHtml(captionPrompt.length > 130 ? captionPrompt.slice(0, 127) + "…" : captionPrompt) + "</small>" +
            (issue ? "<small class=\"preset-unavailable\">" + escapeHtml(issue) + "</small>" : "") + "</span></label>";
        }).join("") + "</fieldset>";
    }).join("");
    ids.filter(function (id) { return !presets.some(function (preset) { return preset.preset_id === id; }); }).forEach(function (id) {
      target.innerHTML += "<label class=\"preset-option\"><input type=\"checkbox\" name=\"publishing-preset\" value=\"" + escapeHtml(id) + "\" checked" +
        (disabled ? " disabled" : "") + "><span class=\"preset-unavailable\">Unavailable preset: " + escapeHtml(id) + ". Uncheck it or restore it in Settings.</span></label>";
    });
    if (!presets.length && !ids.length) { target.innerHTML = "<p>Publishing presets are not loaded. Reload before starting.</p>"; }
  }

  function selectedPresetError(els) {
    if (!els.presetsReady || els.presetOwnerId !== els.ownerId.value) { return "Publishing presets are not loaded for this session. Reload presets before starting."; }
    var ids = els.selectedPresetIds || [];
    if (!ids.length) { return "Select at least one publishing preset before starting."; }
    var presets = els.presetCatalog.presets;
    for (var index = 0; index < ids.length; index += 1) {
      var preset = presets.filter(function (item) { return item.preset_id === ids[index]; })[0];
      if (!preset) { return "Selected preset " + ids[index] + " is unavailable. Uncheck it or restore it in Settings."; }
      var issue = presetAvailability(els, preset);
      if (issue) { return preset.display_name + ": " + issue; }
    }
    return "";
  }

  function renderPublishingPresets(els) {
    var presets = els.presetCatalog ? els.presetCatalog.presets : [];
    renderPublishingPresetSelection(els.jobPresetList, presets, els.selectedPresetIds, !els.presetsReady || els.presetJobRunning, function (preset) { return presetAvailability(els, preset); });
    if (els.presetsReady) {
      hideError(els.jobPresetError);
      var issue = selectedPresetError(els);
      if (issue) { showPresetError(els, issue, true); }
    }
    if (!els.publishingPresetList) { return; }
    els.publishingPresetList.innerHTML = presets.map(function (preset) {
      var issue = presetAvailability(els, preset);
      return "<article class=\"template-card\"><div><p class=\"section-kicker\">" + escapeHtml(platformLabel(preset.platform_id)) +
        (preset.is_builtin ? " · Built-in" : " · Custom") + "</p><h4>" + escapeHtml(preset.display_name) + "</h4><p>" +
        escapeHtml(videoStyleDescription(preset.video_style)) + " · Subtitles: " + escapeHtml(preset.subtitle_style) +
        "</p><p>" + escapeHtml(preset.caption_style_prompt) + "</p><p class=\"card-note\">" + escapeHtml(preset.max_caption_chars) +
        " characters max" + (preset.caption_template_id ? " · Linked caption style: " + escapeHtml(preset.caption_template_id) : "") + "</p>" +
        (issue ? "<p class=\"preset-unavailable\">" + escapeHtml(issue) + "</p>" : "") + "</div><div class=\"settings-actions\">" +
        "<button class=\"ghost-button\" type=\"button\" data-duplicate-preset=\"" + escapeHtml(preset.preset_id) + "\">Use as basis</button>" +
        (preset.is_builtin ? "" : "<button class=\"ghost-button\" type=\"button\" data-edit-preset=\"" + escapeHtml(preset.preset_id) + "\">Edit</button>" +
          "<button class=\"ghost-button\" type=\"button\" data-delete-preset=\"" + escapeHtml(preset.preset_id) + "\">Delete</button>") + "</div></article>";
    }).join("") || "<p>Publishing presets are not loaded.</p>";
  }

  function renderSelectOptions(target, items, selected, placeholder) {
    if (!target) { return; }
    target.innerHTML = (placeholder ? "<option value=\"\">" + escapeHtml(placeholder) + "</option>" : "") +
      items.map(function (item) { return "<option value=\"" + escapeHtml(item.id) + "\">" + escapeHtml(item.label) + "</option>"; }).join("");
    if (selected && !items.some(function (item) { return item.id === selected; })) {
      target.innerHTML += "<option value=\"" + escapeHtml(selected) + "\">Unavailable: " + escapeHtml(selected) + "</option>";
    }
    if (selected || placeholder) { target.value = selected || ""; }
  }

  function renderPresetStyleOptions(els) {
    var catalog = els.presetCatalog || {};
    [ [els.publishingPresetVideoStyle, catalog.video_styles], [els.publishingPresetSubtitleStyle, catalog.subtitle_styles] ].forEach(function (pair) {
      renderSelectOptions(pair[0], (pair[1] || []).map(function (style) { return { id: style.style_id, label: style.display_name }; }), pair[0] && pair[0].value);
    });
    renderPresetTemplateOptions(els);
    updatePresetStyleDescription(els);
  }

  function updatePresetStyleDescription(els) {
    if (!els.publishingPresetStyleDescription) { return; }
    var catalog = els.presetCatalog || {};
    var style = (catalog.video_styles || []).filter(function (item) { return item.style_id === els.publishingPresetVideoStyle.value; })[0];
    var subtitle = (catalog.subtitle_styles || []).filter(function (item) { return item.style_id === els.publishingPresetSubtitleStyle.value; })[0];
    els.publishingPresetStyleDescription.textContent = videoStyleDescription(style) + (style ? " · " + style.description : "") +
      " · " + (subtitle ? subtitle.description : "Subtitle style unavailable");
  }

  function renderPresetTemplateOptions(els) {
    if (!els.publishingPresetTemplate) { return; }
    renderSelectOptions(els.publishingPresetTemplate, (els.templatesReady ? els.captionTemplates || [] : []).map(function (template) {
      return { id: template.template_id, label: template.display_name + " · " + template.platform_label };
    }), els.publishingPresetTemplate.value, "Write a prompt for this preset");
    updatePresetTemplatePrompt(els);
  }

  function updatePresetTemplatePrompt(els) {
    if (!els.publishingPresetTemplate || !els.publishingPresetPrompt) { return; }
    var id = els.publishingPresetTemplate.value;
    els.publishingPresetPrompt.readOnly = !!id;
    if (id) {
      var template = (els.templatesReady ? els.captionTemplates || [] : []).filter(function (item) { return item.template_id === id; })[0];
      if (template) { els.publishingPresetPrompt.value = template.caption_style_prompt; }
    }
  }

  function resetPublishingPresetForm(els) {
    if (!els.publishingPresetForm) { return; }
    els.publishingPresetForm.reset();
    els.publishingPresetId.value = "";
    els.publishingPresetTemplate.value = "";
    els.publishingPresetPrompt.readOnly = false;
    els.savePublishingPreset.textContent = "Create preset";
    els.cancelPublishingPresetEdit.hidden = true;
    updatePresetStyleDescription(els);
  }

  function editPublishingPresetForm(els, preset, duplicate) {
    hideError(els.publishingPresetError);
    els.publishingPresetId.value = duplicate ? "" : preset.preset_id;
    els.publishingPresetName.value = preset.display_name + (duplicate ? " copy" : "");
    els.publishingPresetPlatform.value = preset.platform_id;
    renderSelectOptions(els.publishingPresetVideoStyle, (els.presetCatalog.video_styles || []).map(function (style) { return { id: style.style_id, label: style.display_name }; }), (preset.video_style || {}).style_id);
    renderSelectOptions(els.publishingPresetSubtitleStyle, (els.presetCatalog.subtitle_styles || []).map(function (style) { return { id: style.style_id, label: style.display_name }; }), preset.subtitle_style);
    renderSelectOptions(els.publishingPresetTemplate, (els.captionTemplates || []).map(function (template) { return { id: template.template_id, label: template.display_name }; }), preset.caption_template_id, "Write a prompt for this preset");
    els.publishingPresetPrompt.value = preset.caption_style_prompt;
    els.publishingPresetMaxChars.value = preset.max_caption_chars;
    els.savePublishingPreset.textContent = duplicate ? "Create preset" : "Update preset";
    els.cancelPublishingPresetEdit.hidden = false;
    updatePresetTemplatePrompt(els);
    updatePresetStyleDescription(els);
    var issue = presetAvailability(els, preset);
    if (issue) { els.publishingPresetError.hidden = false; els.publishingPresetError.textContent = issue; }
    els.publishingPresetName.focus();
  }

  function readPublishingPresetForm(els) {
    if (!els.presetsReady || els.presetOwnerId !== els.ownerId.value) { throw new ConsoleError("publishing-preset", "Reload publishing presets before saving."); }
    var preset = {
      display_name: els.publishingPresetName.value,
      platform_id: els.publishingPresetPlatform.value,
      video_style_id: els.publishingPresetVideoStyle.value,
      subtitle_style: els.publishingPresetSubtitleStyle.value,
      caption_template_id: els.publishingPresetTemplate.value || null,
      caption_style_prompt: els.publishingPresetPrompt.value,
      max_caption_chars: Number(els.publishingPresetMaxChars.value)
    };
    var issue = presetAvailability(els, Object.assign({}, preset, { video_style: { style_id: preset.video_style_id } }));
    if (issue) { throw new ConsoleError("publishing-preset", issue); }
    return preset;
  }

  function initAdminAuth(els, storage) {
    if (!els.authScreen || !els.appShell || !els.loginForm) {
      return false;
    }
    var auth = firebaseAuthClient();
    showSignedOut(els);
    if (!auth) {
      els.loginForm.addEventListener("submit", function (event) {
        event.preventDefault();
        showLoginError(els, "Firebase Auth is not available. Open the deployed Firebase Hosting app and try again.");
      });
      return true;
    }
    els.loginForm.addEventListener("submit", function (event) {
      event.preventDefault();
      hideError(els.loginError);
      var email = sanitizeText(els.loginEmail && els.loginEmail.value);
      var password = els.loginPassword && els.loginPassword.value;
      if (!email || !password) {
        showLoginError(els, "Enter the admin email and password.");
        return;
      }
      var submit = els.loginForm.querySelector && els.loginForm.querySelector(".submit-button");
      if (submit) {
        submit.disabled = true;
      }
      auth.signInWithEmailAndPassword(email, password).catch(function () {
        showLoginError(els, "Sign-in failed. Use the Firebase admin account created for this app.");
      }).finally(function () {
        if (submit) {
          submit.disabled = false;
        }
      });
    });
    if (els.signOut) {
      els.signOut.addEventListener("click", function () {
        auth.signOut();
      });
    }
    var onAuthChanged = auth.onIdTokenChanged || auth.onAuthStateChanged;
    if (typeof onAuthChanged === "function") {
      onAuthChanged.call(auth, function (user) {
        var authVersion = els.authVersion = (els.authVersion || 0) + 1;
        if (els.authUid !== (user && user.uid)) { showSignedOut(els); }
        els.authUid = user && user.uid;
        if (!user) {
          showSignedOut(els);
          return;
        }
        user.getIdToken().then(function (token) {
          if (authVersion !== els.authVersion) { return null; }
          els.ownerToken.value = token;
          return fetchSession({ backendUrl: DEFAULT_API_BASE_URL, ownerToken: token });
        }).then(function (session) {
          if (authVersion !== els.authVersion) { return; }
          els.ownerId.value = sanitizeText(session && session.owner_id) || "owner-browser";
          if (els.accountId && session && session.account_id && !els.accountId.value) {
            els.accountId.value = accountIdValue(session.account_id);
          }
          saveSettings(storage, readSettings(els));
          showSignedIn(els, user);
          updateSetupPrompts(els);
          refreshAccountWorkspace(els, storage).catch(function () {});
          loadAndRenderCaptionTemplates(els).catch(function () {});
          loadAndRenderPublishingPresets(els).catch(function () {});
          setSettingsState(els, "Signed in", "is-good");
        }).catch(function (err) {
          if (authVersion !== els.authVersion) { return; }
          showSignedOut(els);
          showLoginError(els, safeApiMessage(err, err && err.message ? err.message : "This Firebase account is not allowed to access the backend."));
        });
      });
    }
    return true;
  }

  function firebaseAuthClient() {
    var firebase = root.firebase;
    if (!firebase || typeof firebase.auth !== "function") {
      return null;
    }
    try {
      return firebase.auth();
    } catch (err) {
      return null;
    }
  }

  function showSignedOut(els) {
    els.sessionEpoch = (els.sessionEpoch || 0) + 1;
    els.appShell.hidden = true;
    els.authScreen.hidden = false;
    if (els.ownerToken) {
      els.ownerToken.value = "";
    }
    if (els.loginPassword) {
      els.loginPassword.value = "";
    }
    els.templateRequestVersion = (els.templateRequestVersion || 0) + 1;
    els.captionTemplates = [];
    els.templatesReady = false;
    renderCaptionTemplates(els, []);
    resetCaptionTemplateForm(els);
    clearPublishingPresets(els);
    els.libraryPayload = { jobs: [] };
    els.calendarClipPackages = {};
    els.calendarHydratingClipJobs = {};
    [els.library, els.recentWorkList, els.calendarHours, els.calendarClipTray].forEach(function (target) {
      if (target) { target.innerHTML = ""; }
    });
    if (els.loadLibrary) { els.loadLibrary.disabled = false; }
    els.presetJobRunning = false;
    if (els.submit) { els.submit.disabled = false; }
    if (els.savePublishingPreset) { els.savePublishingPreset.disabled = false; }
    if (els.saveCaptionTemplate) { els.saveCaptionTemplate.disabled = false; }
    [els.results, els.previousResults].forEach(function (target) { if (target) { target.innerHTML = ""; } });
    setSettingsState(els, "Signed out", "is-warn");
    updateSetupPrompts(els);
  }

  function showSignedIn(els, user) {
    els.authScreen.hidden = true;
    els.appShell.hidden = false;
    if (els.signedInEmail) {
      els.signedInEmail.textContent = sanitizeText(user && user.email) || "admin";
    }
  }

  function showLoginError(els, message) {
    if (!els.loginError) {
      return;
    }
    els.loginError.hidden = false;
    els.loginError.textContent = sanitizeText(message);
  }

  function init(document) {
    var storage = root.localStorage;
    var authStarted;
    var els = {
      authScreen: document.getElementById("auth-screen"),
      appShell: document.getElementById("app-shell"),
      loginForm: document.getElementById("login-form"),
      loginEmail: document.getElementById("login-email"),
      loginPassword: document.getElementById("login-password"),
      loginError: document.getElementById("login-error"),
      signedInEmail: document.getElementById("signed-in-email"),
      signOut: document.getElementById("sign-out"),
      backendUrl: document.getElementById("backend-url"),
      ownerToken: document.getElementById("owner-token"),
      ownerId: document.getElementById("owner-id"),
      accountId: document.getElementById("account-id"),
      accountName: document.getElementById("account-name"),
      accountNiche: document.getElementById("account-niche"),
      loadAccounts: document.getElementById("load-accounts"),
      createAccount: document.getElementById("create-account"),
      accountError: document.getElementById("account-error"),
      homeAccountName: document.getElementById("home-account-name"),
      homeAccountNiche: document.getElementById("home-account-niche"),
      homeCreateAccount: document.getElementById("home-create-account"),
      homeAccountError: document.getElementById("home-account-error"),
      accountFolderList: document.getElementById("account-folder-list"),
      accountFolderCount: document.getElementById("account-folder-count"),
      saveSettings: document.getElementById("save-settings"),
      clearSettings: document.getElementById("clear-settings"),
      settingsState: document.getElementById("settings-state"),
      currentSetupPrompt: document.getElementById("current-setup-prompt"),
      librarySetupPrompt: document.getElementById("library-setup-prompt"),
      activeJobId: document.getElementById("active-job-id"),
      form: document.getElementById("clip-form"),
      file: document.getElementById("video-file"),
      sourceUrl: document.getElementById("source-url"),
      durationSeconds: document.getElementById("duration-seconds"),
      contentType: document.getElementById("content-type"),
      fileSummary: document.getElementById("file-summary"),
      metadataState: document.getElementById("metadata-state"),
      runSteps: document.getElementById("run-steps"),
      errorCard: document.getElementById("error-card"),
      libraryErrorCard: document.getElementById("library-error-card"),
      loadLibrary: document.getElementById("load-library"),
      library: document.getElementById("library"),
      globalSearch: document.getElementById("global-search"),
      recentWorkList: document.getElementById("recent-work-list"),
      libraryCount: document.getElementById("library-count"),
      calendarAccountLabel: document.getElementById("calendar-account-label"),
      calendarClipTray: document.getElementById("calendar-clip-tray"),
      calendarHours: document.getElementById("calendar-hours"),
      calendarPrev: document.getElementById("calendar-prev"),
      calendarToday: document.getElementById("calendar-today"),
      calendarNext: document.getElementById("calendar-next"),
      results: document.getElementById("results"),
      previousResults: document.getElementById("previous-results"),
      captionTemplateId: document.getElementById("caption-template-id"),
      captionTemplateName: document.getElementById("caption-template-name"),
      captionTemplatePlatform: document.getElementById("caption-template-platform"),
      captionTemplateDisplayLabel: document.getElementById("caption-template-display-label"),
      captionTemplatePrompt: document.getElementById("caption-template-prompt"),
      saveCaptionTemplate: document.getElementById("save-caption-template"),
      cancelCaptionTemplateEdit: document.getElementById("cancel-caption-template-edit"),
      loadCaptionTemplates: document.getElementById("load-caption-templates"),
      captionTemplateError: document.getElementById("caption-template-error"),
      captionTemplateList: document.getElementById("caption-template-list"),
      jobPresetList: document.getElementById("job-preset-list"),
      jobPresetError: document.getElementById("job-preset-error"),
      reloadJobPresets: document.getElementById("reload-job-presets"),
      publishingPresetList: document.getElementById("publishing-preset-list"),
      publishingPresetForm: document.getElementById("publishing-preset-form"),
      publishingPresetId: document.getElementById("publishing-preset-id"),
      publishingPresetName: document.getElementById("publishing-preset-name"),
      publishingPresetPlatform: document.getElementById("publishing-preset-platform"),
      publishingPresetVideoStyle: document.getElementById("publishing-preset-video-style"),
      publishingPresetSubtitleStyle: document.getElementById("publishing-preset-subtitle-style"),
      publishingPresetStyleDescription: document.getElementById("publishing-preset-style-description"),
      publishingPresetTemplate: document.getElementById("publishing-preset-template"),
      publishingPresetPrompt: document.getElementById("publishing-preset-prompt"),
      publishingPresetMaxChars: document.getElementById("publishing-preset-max-chars"),
      publishingPresetError: document.getElementById("publishing-preset-error"),
      savePublishingPreset: document.getElementById("save-publishing-preset"),
      cancelPublishingPresetEdit: document.getElementById("cancel-publishing-preset-edit"),
      loadPublishingPresets: document.getElementById("load-publishing-presets"),
      submit: document.querySelector("#clip-form .submit-button")
    };
    els.storage = storage;

    var settings = loadSettings(storage);
    els.backendUrl.value = settings.backendUrl;
    els.ownerToken.value = settings.ownerToken;
    els.ownerId.value = settings.ownerId;
    if (els.accountId) {
      els.accountId.value = settings.accountId;
      renderAccountPackages(els.accountId, [{ account_id: settings.accountId, display_name: settings.accountId === DEFAULT_ACCOUNT_ID ? "Default account" : settings.accountId }]);
      renderAccountFolders(els.accountFolderList, [{ account_id: settings.accountId, display_name: settings.accountId === DEFAULT_ACCOUNT_ID ? "Default account" : settings.accountId }], settings.accountId, function (accountId) {
        selectAccountFolder(els, storage, accountId, "current-job");
      });
    }
    updateSetupPrompts(els);
    if (!settings.backendUrl || !settings.ownerToken || !settings.ownerId) {
      setSettingsState(els, "Not connected", "is-warn");
    }
    renderCaptionTemplates(els, []);
    els.captionTemplates = [];
    els.templatesReady = false;
    clearPublishingPresets(els);
    els.libraryPayload = { jobs: [] };
    els.calendarClipPackages = {};
    els.calendarStart = defaultCalendarStart(new Date());
    renderHourlyCalendar(els);
    bindSmoothCalendarWheel(els);
    showView(document, currentViewFromHash(root.location && root.location.hash), false);
    authStarted = initAdminAuth(els, storage);

    if (typeof root.addEventListener === "function") {
      root.addEventListener("hashchange", function () {
        var activeView = showView(document, currentViewFromHash(root.location && root.location.hash), true);
        if (activeView === "previous-clips" && sanitizeText(els.ownerToken && els.ownerToken.value)) {
          loadLibraryForActiveAccount(els).catch(function () {});
        }
      });
    }

    [els.accountId].forEach(function (input) {
      if (!input) {
        return;
      }
      input.addEventListener("input", function () {
        refreshAccountWorkspace(els, storage).catch(function () {});
      });
      input.addEventListener("change", function () {
        refreshAccountWorkspace(els, storage).catch(function () {});
      });
    });

    if (els.globalSearch) {
      els.globalSearch.addEventListener("input", function () {
        applyLibrarySearch(els);
        if (sanitizeText(els.globalSearch.value) && root.location) {
          root.location.hash = "#previous-clips";
        }
      });
    }
    if (els.calendarPrev) {
      els.calendarPrev.addEventListener("click", function () {
        els.calendarStart = addCalendarHours(els.calendarStart || defaultCalendarStart(new Date()), -CALENDAR_STEP_HOURS);
        renderHourlyCalendar(els);
        resetCalendarRailScroll(els);
      });
    }

    if (els.calendarToday) {
      els.calendarToday.addEventListener("click", function () {
        els.calendarStart = defaultCalendarStart(new Date());
        renderHourlyCalendar(els);
        resetCalendarRailScroll(els);
      });
    }

    if (els.calendarNext) {
      els.calendarNext.addEventListener("click", function () {
        els.calendarStart = addCalendarHours(els.calendarStart || defaultCalendarStart(new Date()), CALENDAR_STEP_HOURS);
        renderHourlyCalendar(els);
        resetCalendarRailScroll(els);
      });
    }

    els.saveSettings.addEventListener("click", function () {
      saveSettings(storage, readSettings(els));
      updateSetupPrompts(els);
      setSettingsState(els, "Saved locally", "is-good");
      els.saveSettings.textContent = "Saved";
      if (els.captionTemplateList) {
        loadAndRenderCaptionTemplates(els).catch(function () {});
      }
      loadAndRenderPublishingPresets(els).catch(function () {});
      root.setTimeout(function () {
        els.saveSettings.textContent = "Save settings";
        setSettingsState(els, "Ready", "");
      }, 1200);
    });

    if (els.clearSettings) {
      els.clearSettings.addEventListener("click", function () {
        if (typeof root.confirm === "function" && !root.confirm("Reset the selected account package on this device?")) {
          return;
        }
        clearSettings(storage);
        els.backendUrl.value = DEFAULT_API_BASE_URL;
        els.ownerToken.value = els.ownerToken.value || "";
        els.ownerId.value = els.ownerId.value || "owner-browser";
        if (els.accountId) {
          els.accountId.value = DEFAULT_ACCOUNT_ID;
          renderAccountPackages(els.accountId, []);
          renderAccountFolders(els.accountFolderList, [], DEFAULT_ACCOUNT_ID, function (accountId) {
            selectAccountFolder(els, storage, accountId, "current-job");
          });
        }
        if (els.accountName) {
          els.accountName.value = "";
        }
        if (els.accountNiche) {
          els.accountNiche.value = "";
        }
        updateSetupPrompts(els);
        els.libraryPayload = { jobs: [] };
        els.calendarClipPackages = {};
        els.calendarStart = toCalendarHourStart(new Date());
        renderHourlyCalendar(els);
        setSettingsState(els, "Account choice reset", "is-warn");
      });
    }

    if (els.loadCaptionTemplates) {
      els.loadCaptionTemplates.addEventListener("click", function () {
        saveSettings(storage, readSettings(els));
        updateSetupPrompts(els);
        els.loadCaptionTemplates.disabled = true;
        loadAndRenderCaptionTemplates(els).catch(function () {}).finally(function () {
          els.loadCaptionTemplates.disabled = false;
        });
      });
    }

    if (els.loadAccounts) {
      els.loadAccounts.addEventListener("click", function () {
        saveSettings(storage, readSettings(els));
        updateSetupPrompts(els);
        hideError(els.accountError);
        els.loadAccounts.disabled = true;
        refreshAccountWorkspace(els, storage).catch(function (err) {
          showAccountError(els, err);
        }).finally(function () {
          els.loadAccounts.disabled = false;
        });
      });
    }

    if (els.createAccount) {
      els.createAccount.addEventListener("click", function () {
        createAccountFromInputs(els, storage, els.accountName, els.accountNiche, els.createAccount).catch(function () {});
      });
    }

    if (els.homeCreateAccount) {
      els.homeCreateAccount.addEventListener("click", function () {
        createAccountFromInputs(els, storage, els.homeAccountName, els.homeAccountNiche, els.homeCreateAccount).catch(function () {});
      });
    }

    [els.reloadJobPresets, els.loadPublishingPresets].forEach(function (button) {
      if (!button) { return; }
      button.addEventListener("click", function () {
        loadAndRenderPublishingPresets(els).catch(function () {});
      });
    });
    if (els.jobPresetList) {
      els.jobPresetList.addEventListener("change", function () {
        if (els.presetJobRunning || !els.presetsReady || els.presetOwnerId !== els.ownerId.value) { return; }
        els.selectedPresetIds = selectedPublishingPresetIds(els.jobPresetList.querySelectorAll("input[name=\"publishing-preset\"]"));
        savePresetSelection(els);
        hideError(els.jobPresetError);
        var issue = selectedPresetError(els);
        if (issue) { showPresetError(els, issue, true); }
      });
    }
    [els.publishingPresetVideoStyle, els.publishingPresetSubtitleStyle].forEach(function (select) {
      if (select) { select.addEventListener("change", function () { updatePresetStyleDescription(els); }); }
    });
    if (els.publishingPresetTemplate) {
      els.publishingPresetTemplate.addEventListener("change", function () { updatePresetTemplatePrompt(els); });
    }
    if (els.cancelPublishingPresetEdit) {
      els.cancelPublishingPresetEdit.addEventListener("click", function () {
        resetPublishingPresetForm(els);
        hideError(els.publishingPresetError);
      });
    }
    if (els.publishingPresetList) {
      els.publishingPresetList.addEventListener("click", function (event) {
        var button = event.target.closest("button[data-edit-preset], button[data-duplicate-preset], button[data-delete-preset]");
        if (!button || !els.presetsReady || els.presetOwnerId !== els.ownerId.value) { return; }
        var editId = button.getAttribute("data-edit-preset");
        var duplicateId = button.getAttribute("data-duplicate-preset");
        var deleteId = button.getAttribute("data-delete-preset");
        var preset = els.presetCatalog.presets.filter(function (item) { return item.preset_id === (editId || duplicateId || deleteId); })[0];
        if (!preset || (preset.is_builtin && !duplicateId)) { return; }
        if (!deleteId) { editPublishingPresetForm(els, preset, !!duplicateId); return; }
        if (typeof root.confirm === "function" && !root.confirm("Delete publishing preset " + preset.display_name + "? Existing jobs keep their saved pairing.")) { return; }
        var options = templateRequestOptions(els);
        button.disabled = true;
        deletePublishingPreset(options, deleteId).then(function () {
          if (!requestOwnerIsCurrent(els, options)) { return; }
          if (els.publishingPresetId.value === deleteId) { resetPublishingPresetForm(els); }
          return loadAndRenderPublishingPresets(els);
        }).catch(function (err) {
          if (requestOwnerIsCurrent(els, options)) { showPresetError(els, err); }
        }).finally(function () { button.disabled = false; });
      });
    }
    if (els.publishingPresetForm) {
      els.publishingPresetForm.addEventListener("submit", function (event) {
        event.preventDefault();
        if (els.savePublishingPreset.disabled) { return; }
        hideError(els.publishingPresetError);
        var options = templateRequestOptions(els);
        var request;
        try {
          var preset = readPublishingPresetForm(els);
          var id = els.publishingPresetId.value;
          request = id ? updatePublishingPreset(options, id, preset) : createPublishingPreset(options, preset);
        } catch (err) { showPresetError(els, err); return; }
        els.savePublishingPreset.disabled = true;
        request.then(function () {
          if (!requestOwnerIsCurrent(els, options)) { return; }
          resetPublishingPresetForm(els);
          return loadAndRenderPublishingPresets(els);
        }).catch(function (err) {
          if (requestOwnerIsCurrent(els, options)) { showPresetError(els, err); }
        }).finally(function () {
          if (requestOwnerIsCurrent(els, options)) { els.savePublishingPreset.disabled = false; }
        });
      });
    }

    if (els.saveCaptionTemplate) {
      els.saveCaptionTemplate.addEventListener("click", function () {
        saveSettings(storage, readSettings(els));
        updateSetupPrompts(els);
        hideError(els.captionTemplateError);
        var templateId = sanitizeText(els.captionTemplateId && els.captionTemplateId.value);
        var options = templateRequestOptions(els);
        var request = templateId
          ? updateCaptionTemplate(options, templateId, readCaptionTemplateForm(els))
          : createCaptionTemplate(options, readCaptionTemplateForm(els));
        els.saveCaptionTemplate.disabled = true;
        request.then(function () {
          if (!requestOwnerIsCurrent(els, options)) { return; }
          resetCaptionTemplateForm(els);
          return loadAndRenderCaptionTemplates(els);
        }).catch(function (err) {
          if (requestOwnerIsCurrent(els, options)) { showTemplateError(els, err); }
        }).finally(function () {
          if (requestOwnerIsCurrent(els, options)) { els.saveCaptionTemplate.disabled = false; }
        });
      });
    }

    if (els.cancelCaptionTemplateEdit) {
      els.cancelCaptionTemplateEdit.addEventListener("click", function () {
        resetCaptionTemplateForm(els);
        hideError(els.captionTemplateError);
      });
    }

    els.loadLibrary.addEventListener("click", function () {
      loadLibraryForActiveAccount(els).catch(function () {});
    });

    els.file.addEventListener("change", function () {
      var file = els.file.files && els.file.files[0];
      if (file && els.sourceUrl) {
        els.sourceUrl.value = "";
      }
      updateFileMetadata(els, file);
    });
    if (els.sourceUrl) {
      els.sourceUrl.addEventListener("input", function () {
        updateSourceLinkMetadata(els);
      });
    }

    els.form.addEventListener("submit", function (event) {
      event.preventDefault();
      if (els.submit.disabled) {
        return;
      }
      hideError(els.errorCard);
      resetSteps(els.runSteps);
      saveSettings(storage, readSettings(els));
      updateSetupPrompts(els);
      if (els.activeJobId) {
        els.activeJobId.textContent = "Waiting for job id";
      }

      var file = els.file.files && els.file.files[0];
      var sourceUrl = sanitizeText(els.sourceUrl && els.sourceUrl.value);
      var durationMs = isYouTubeSourceUrl(sourceUrl) ? 0 : Number(els.durationSeconds.value) * 1000;
      if (file && !sourceUrl) {
        try {
          durationMs = durationMsFromSeconds(els.durationSeconds.value);
        } catch (err) {
          showError(els, err);
          return;
        }
      }

      var presetError = selectedPresetError(els);
      if (presetError) {
        showPresetError(els, presetError, true);
        return;
      }
      var publishingPresetIds = els.selectedPresetIds.slice();
      var jobOwner = templateRequestOptions(els);

      var workflow;
      els.submit.disabled = true;
      els.presetJobRunning = true;
      renderPublishingPresets(els);
      try {
        workflow = runWorkflow({
          backendUrl: els.backendUrl.value,
          ownerToken: els.ownerToken.value,
          ownerId: els.ownerId.value,
          accountId: els.accountId && els.accountId.value,
          file: file,
          sourceUrl: sourceUrl,
          contentType: els.contentType.value,
          durationMs: durationMs,
          publishingPresetIds: publishingPresetIds,
          progress: function (step, state, detail) { if (requestOwnerIsCurrent(els, jobOwner)) { markStep(els.runSteps, step, state, detail); } },
          onJobCreated: function (job) {
            if (!requestOwnerIsCurrent(els, jobOwner)) { return; }
            if (els.activeJobId) {
              els.activeJobId.textContent = sanitizeText(job && job.job_id) || "unknown";
            }
          }
        });
      } catch (err) {
        els.submit.disabled = false;
        els.presetJobRunning = false;
        renderPublishingPresets(els);
        showError(els, err);
        return;
      }
      workflow.then(function (payload) {
        if (!requestOwnerIsCurrent(els, jobOwner)) { return; }
        if (els.activeJobId) {
          els.activeJobId.textContent = sanitizeText(payload.job && payload.job.job_id) || "unknown";
        }
        els.calendarClipPackages = els.calendarClipPackages || {};
        els.calendarClipPackages[sanitizeText(payload && payload.job && payload.job.job_id) || "current-job"] = payload;
        renderHourlyCalendar(els);
        renderResults(els.results, payload);
      }).catch(function (err) {
        if (requestOwnerIsCurrent(els, jobOwner)) { showError(els, err); }
      }).finally(function () {
        if (!requestOwnerIsCurrent(els, jobOwner)) { return; }
        els.presetJobRunning = false;
        renderPublishingPresets(els);
        els.submit.disabled = false;
      });
    });
  }

  function readSettings(els) {
    return {
      backendUrl: normalizeBackendUrl(els.backendUrl && els.backendUrl.value) || DEFAULT_API_BASE_URL,
      ownerToken: sanitizeText(els.ownerToken && els.ownerToken.value),
      ownerId: sanitizeText(els.ownerId && els.ownerId.value) || "owner-browser",
      accountId: els.accountId && els.accountId.value
    };
  }

  function updateSetupPrompts(els) {
    var missing = !sanitizeText(els.ownerToken && els.ownerToken.value) || !sanitizeText(els.ownerId && els.ownerId.value);
    [els.currentSetupPrompt, els.librarySetupPrompt].forEach(function (prompt) {
      if (prompt) {
        prompt.hidden = !missing;
      }
    });
  }

  function setSettingsState(els, text, className) {
    if (!els.settingsState) {
      return;
    }
    els.settingsState.textContent = text;
    els.settingsState.classList.remove("is-good", "is-warn");
    if (className) {
      els.settingsState.classList.add(className);
    }
  }

  function hideError(card) {
    if (!card) {
      return;
    }
    card.hidden = true;
    card.textContent = "";
  }

  function updateFileMetadata(els, file) {
    var metadataVersion = els.sourceMetadataVersion = (els.sourceMetadataVersion || 0) + 1;
    els.durationSeconds.value = "";
    els.durationSeconds.disabled = false;
    els.contentType.value = "";
    els.contentType.disabled = false;
    els.metadataState.classList.remove("is-good", "is-warn");
    if (!file) {
      els.fileSummary.textContent = "MP4, MOV, or another browser-readable video file";
      updateSourceLinkMetadata(els);
      return;
    }
    els.fileSummary.textContent = file.name + " · " + formatBytes(file.size);
    els.contentType.value = contentTypeFor(file);
    els.metadataState.textContent = "Reading metadata";

    var video = document.createElement("video");
    var objectUrl = URL.createObjectURL(file);
    video.preload = "metadata";
    function isCurrentSource() {
      return els.sourceMetadataVersion === metadataVersion &&
        !sanitizeText(els.sourceUrl && els.sourceUrl.value) &&
        els.file.files && els.file.files[0] === file;
    }
    video.onloadedmetadata = function () {
      URL.revokeObjectURL(objectUrl);
      if (!isCurrentSource()) {
        return;
      }
      if (Number.isFinite(video.duration) && video.duration > 0) {
        els.durationSeconds.value = String(Math.round(video.duration * 1000) / 1000);
        els.metadataState.textContent = "Metadata loaded";
        els.metadataState.classList.add("is-good");
      } else {
        manualDurationNeeded(els);
      }
    };
    video.onerror = function () {
      URL.revokeObjectURL(objectUrl);
      if (isCurrentSource()) {
        manualDurationNeeded(els);
      }
    };
    video.src = objectUrl;
  }

  function updateSourceLinkMetadata(els) {
    els.sourceMetadataVersion = (els.sourceMetadataVersion || 0) + 1;
    var sourceUrl = sanitizeText(els.sourceUrl && els.sourceUrl.value);
    var isYouTube = sourceUrl && isYouTubeSourceUrl(sourceUrl);
    if (sourceUrl && els.file) {
      els.file.value = "";
    }
    els.durationSeconds.value = "";
    els.durationSeconds.disabled = !!isYouTube;
    els.contentType.value = "";
    els.contentType.disabled = !!isYouTube;
    els.fileSummary.textContent = "MP4, MOV, or another browser-readable video file";
    els.metadataState.classList.remove("is-good", "is-warn");
    if (sourceUrl) {
      els.metadataState.classList.add("is-good");
      els.metadataState.textContent = isYouTube ? "YouTube import ready · automatic duration" : "Browser download ready";
    } else {
      els.metadataState.textContent = "Waiting for source";
    }
  }

  function manualDurationNeeded(els) {
    els.metadataState.textContent = "Enter duration manually";
    els.metadataState.classList.add("is-warn");
    if (!els.durationSeconds.value) {
      els.durationSeconds.focus();
    }
  }

  function showError(els, err) {
    var stage = err && err.stage ? err.stage : "upload-session";
    markErrorStep(els.runSteps, stage);
    if (els.activeJobId) {
      els.activeJobId.textContent = "Not delivered";
    }
    els.errorCard.hidden = false;
    els.errorCard.textContent = humanStage(stage) + ": " + sanitizeText(err && err.message ? err.message : "The request failed safely. Check settings and try again.");
  }

  function showLibraryError(els, err) {
    var stage = err && err.stage ? err.stage : "library-fetch";
    var card = els.libraryErrorCard || els.errorCard;
    card.hidden = false;
    card.textContent = humanStage(stage) + ": " + sanitizeText(err && err.message ? err.message : "The request failed safely. Check settings and try again.");
    if (els.libraryCount) {
      els.libraryCount.textContent = "Library unavailable";
    }
  }

  function showTemplateError(els, err) {
    var card = els.captionTemplateError || els.errorCard;
    if (!card) {
      return;
    }
    card.hidden = false;
    card.textContent = humanStage("caption-template") + ": " + sanitizeText(err && err.message ? err.message : "The caption template request failed safely.");
  }

  function showAccountError(els, err) {
    var card = els.accountError || els.errorCard;
    if (!card) {
      return;
    }
    card.hidden = false;
    card.textContent = humanStage("account-package") + ": " + sanitizeText(err && err.message ? err.message : "The account package request failed safely.");
  }

  function formatBytes(bytes) {
    var value = Number(bytes || 0);
    if (value < 1024) {
      return value + " B";
    }
    var units = ["KB", "MB", "GB", "TB"];
    var unitIndex = -1;
    do {
      value = value / 1024;
      unitIndex += 1;
    } while (value >= 1024 && unitIndex < units.length - 1);
    return value.toFixed(value >= 100 ? 0 : 1) + " " + units[unitIndex];
  }

  var api = {
    ConsoleError: ConsoleError,
    authHeaders: authHeaders,
    buildJobPayload: buildJobPayload,
    buildUploadPayload: buildUploadPayload,
    uploadBytesDirectly: uploadBytesDirectly,
    downloadSourceLinkFile: downloadSourceLinkFile,
    isYouTubeSourceUrl: isYouTubeSourceUrl,
    contentTypeFor: contentTypeFor,
    clearSettings: clearSettings,
    currentViewFromHash: currentViewFromHash,
    durationMsFromSeconds: durationMsFromSeconds,
    createCaptionTemplate: createCaptionTemplate,
    createAccountPackage: createAccountPackage,
    deleteCaptionTemplate: deleteCaptionTemplate,
    fetchJobResult: fetchJobResult,
    fetchSession: fetchSession,
    fetchLibrary: fetchLibrary,
    fetchCaptionTemplates: fetchCaptionTemplates,
    fetchAccountPackages: fetchAccountPackages,
    init: init,
    formatMs: formatMs,
    jobResultUrl: jobResultUrl,
    libraryUrl: libraryUrl,
    captionTemplateUrl: captionTemplateUrl,
    captionTemplatesUrl: captionTemplatesUrl,
    accountPackagesUrl: accountPackagesUrl,
    sessionUrl: sessionUrl,
    renderAccountPackages: renderAccountPackages,
    addJobToHourlyCalendarSlot: addJobToHourlyCalendarSlot,
    addClipToHourlyCalendarSlot: addClipToHourlyCalendarSlot,
    buildCalendarClipItems: buildCalendarClipItems,
    renderAccountFolders: renderAccountFolders,
    loadSettings: loadSettings,
    normalizeBackendUrl: normalizeBackendUrl,
    runWorkflow: runWorkflow,
    renderLibrary: renderLibrary,
    renderResults: renderResults,
    renderCaptionTemplates: renderCaptionTemplates,
    renderHourlyCalendar: renderHourlyCalendar,
    loadHourlyCalendar: loadHourlyCalendar,
    saveHourlyCalendar: saveHourlyCalendar,
    calendarStorageKey: calendarStorageKey,
    showView: showView,
    safeApiMessage: safeApiMessage,
    saveSettings: saveSettings,
    selectedPublishingPresetIds: selectedPublishingPresetIds,
    fetchPublishingPresets: fetchPublishingPresets,
    createPublishingPreset: createPublishingPreset,
    updatePublishingPreset: updatePublishingPreset,
    deletePublishingPreset: deletePublishingPreset,
    loadAndRenderPublishingPresets: loadAndRenderPublishingPresets,
    renderPublishingPresetSelection: renderPublishingPresetSelection,
    uploadBytesDirectly: uploadBytesDirectly,
    updateCaptionTemplate: updateCaptionTemplate
  };

  root.GrandWizardConsole = api;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }

  if (root.document) {
    root.document.addEventListener("DOMContentLoaded", function () { init(root.document); });
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
