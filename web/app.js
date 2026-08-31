(function (root) {
  "use strict";

  var STORAGE_KEYS = {
    backendUrl: "grandWizard.backendUrl",
    ownerToken: "grandWizard.ownerToken",
    ownerId: "grandWizard.ownerId"
  };

  var STEP_ORDER = ["upload-session", "direct-upload", "job-create", "job-process", "delivery-fetch"];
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

  function selectedPlatformIds(inputs) {
    return Array.prototype.slice.call(inputs || [])
      .filter(function (input) { return input.checked; })
      .map(function (input) { return input.value; });
  }

  function assertConfigured(config) {
    if (!normalizeBackendUrl(config.backendUrl)) {
      throw new ConsoleError("auth", "Enter the live backend URL before submitting.");
    }
    if (!sanitizeText(config.ownerToken)) {
      throw new ConsoleError("auth", "Enter the owner token before submitting.");
    }
    if (!sanitizeText(config.ownerId)) {
      throw new ConsoleError("auth", "Enter the owner id before submitting.");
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
    return {
      owner_id: sanitizeText(input.ownerId),
      filename: sanitizeText(input.file.name),
      content_type: contentTypeFor(input.file, input.contentType),
      byte_size: Number(input.file.size),
      duration_ms: Number(input.durationMs)
    };
  }

  function buildJobPayload(input) {
    assertVideoFile(input.file);
    var payload = {
      owner_id: sanitizeText(input.ownerId),
      source_uri: sanitizeText(input.session && input.session.source_uri),
      filename: sanitizeText((input.session && input.session.filename) || input.file.name),
      duration_ms: Number(input.durationMs),
      content_type: contentTypeFor(input.file, (input.session && input.session.content_type) || input.contentType),
      platform_ids: Array.isArray(input.platformIds) ? input.platformIds.slice() : []
    };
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

  function libraryUrl(backendUrl, ownerId) {
    return normalizeBackendUrl(backendUrl) + "/jobs?owner_id=" + encodeURIComponent(sanitizeText(ownerId));
  }

  function jobResultUrl(backendUrl, jobId, ownerId) {
    return normalizeBackendUrl(backendUrl) + "/jobs/" + encodeURIComponent(sanitizeText(jobId)) + "/result?owner_id=" + encodeURIComponent(sanitizeText(ownerId));
  }


  function stageFromStatus(stage, status) {
    if (status === 401 || status === 403) {
      return "auth";
    }
    return stage;
  }

  function failureMessage(stage, status, payload) {
    if (status === 401 || status === 403) {
      return "Owner authentication failed. Check the saved backend URL and owner token.";
    }
    var defaults = {
      "upload-session": "Upload session creation failed.",
      "job-create": "Clip job creation failed.",
      "job-process": "Clip job processing failed.",
      "delivery-fetch": "Delivery fetch failed.",
      "library-fetch": "Library fetch failed."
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

  function uploadBytesDirectly(fetchImpl, instructions, file) {
    if (!instructions || !sanitizeText(instructions.url) || !sanitizeText(instructions.method)) {
      throw new ConsoleError("direct-upload", "Upload session did not include direct storage instructions.");
    }
    var headers = Object.assign({}, instructions.headers || {});
    return fetchImpl(instructions.url, {
      method: instructions.method,
      headers: headers,
      body: file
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
    assertVideoFile(options.file);
    var backendUrl = normalizeBackendUrl(options.backendUrl);
    var durationMs = Number(options.durationMs);
    if (!Number.isFinite(durationMs) || durationMs <= 0) {
      throw new ConsoleError("metadata", "Enter a positive video duration before submitting.");
    }
    var fetchImpl = options.fetchImpl || root.fetch;
    var progress = typeof options.progress === "function" ? options.progress : function () {};
    var headers = authHeaders(options.ownerToken);
    var session;
    var job;

    progress("upload-session", "active");
    return callJson(fetchImpl, backendUrl + "/uploads", {
      method: "POST",
      headers: headers,
      body: JSON.stringify(buildUploadPayload(options))
    }, "upload-session")
      .then(function (payload) {
        session = payload;
        progress("upload-session", "done");
        progress("direct-upload", "active");
        return uploadBytesDirectly(fetchImpl, session.upload, options.file);
      })
      .then(function () {
        progress("direct-upload", "done");
        progress("job-create", "active");
        return callJson(fetchImpl, backendUrl + "/jobs", {
          method: "POST",
          headers: headers,
          body: JSON.stringify(buildJobPayload({
            ownerId: options.ownerId,
            file: options.file,
            contentType: options.contentType,
            durationMs: durationMs,
            platformIds: options.platformIds,
            session: session
          }))
        }, "job-create");
      })
      .then(function (payload) {
        job = payload;
        progress("job-create", "done");
        return advanceJobUntilDelivered(fetchImpl, backendUrl, headers, job, {
          platform_ids: options.platformIds,
          platform_config_selection: "default"
        }, progress);
      })
      .then(function (payload) {
        job = payload;
        progress("job-process", "done");
        progress("delivery-fetch", "active");
        return callJson(fetchImpl, jobResultUrl(backendUrl, job.job_id, options.ownerId), {
          method: "GET",
          headers: headers
        }, "delivery-fetch");
      })
      .then(function (result) {
        progress("delivery-fetch", "done");
        return {
          session: session,
          job: result && result.job ? result.job : job,
          delivery: result && result.delivery ? result.delivery : result,
          source_video: result && result.source_video ? result.source_video : null
        };
      });
  }

  function fetchLibrary(options) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, libraryUrl(options.backendUrl, options.ownerId), {
      method: "GET",
      headers: authHeaders(options.ownerToken)
    }, "library-fetch");
  }

  function fetchJobResult(options) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, jobResultUrl(options.backendUrl, options.jobId, options.ownerId), {
      method: "GET",
      headers: authHeaders(options.ownerToken)
    }, "delivery-fetch");
  }

  function humanStage(stage) {
    var labels = {
      auth: "owner authentication",
      metadata: "video metadata",
      "upload-session": "upload session creation",
      "direct-upload": "direct Storage upload",
      "job-create": "clip job creation",
      "job-process": "clip job processing",
      "delivery-fetch": "delivery fetch",
      "library-fetch": "previous results fetch"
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
      "<article class=\"result-card\"><h3>Job telemetry</h3>",
      renderMetric("Job id", job.job_id || "unknown"),
      renderMetric("State", formatState(job.state)),
      renderMetric("Filename", source.filename || "unknown"),
      renderMetric("Duration", formatMs(source.duration_ms)),
      renderMetric("Content type", source.content_type || "unknown"),
      "</article>",
      renderSourceVideo(sourceVideo, source),
      "<article class=\"result-card\"><h3>Clip metadata</h3>",
      renderClips(clips, highlights),
      "</article>",
      "<article class=\"result-card result-card--wide\"><h3>Transcript and summary</h3>",
      renderFullTextDownload(fullText, job),
      "<p>" + escapeHtml(fullText.summary || "No summary returned.") + "</p>",
      "<div class=\"transcript-box\">" + escapeHtml(fullText.transcript_text || "No transcript returned.") + "</div>",
      "</article>",
      "<article class=\"result-card result-card--wide\"><h3>Platform highlight copy</h3>",
      renderHighlightText(highlightText),
      "</article>"
    ].join("");
    bindCopyButtons(target);
  }

  function renderSourceVideo(sourceVideo, source) {
    var filename = (sourceVideo && sourceVideo.filename) || source.filename || "original source";
    var contentType = (sourceVideo && sourceVideo.content_type) || source.content_type || "unknown";
    var downloadUrl = sourceVideo && sourceVideo.download_url;
    var access = downloadUrl
      ? "<a class=\"download-link\" href=\"" + escapeHtml(downloadUrl) + "\" download=\"" + escapeHtml(filename) + "\" target=\"_blank\" rel=\"noopener\">Open source video</a>"
      : "<span class=\"download-link download-link--disabled\">" + escapeHtml((sourceVideo && sourceVideo.unavailable_reason) || "Original source video access is unavailable.") + "</span>";
    return "<article class=\"result-card\"><h3>Original source</h3>" +
      renderMetric("Filename", filename) +
      renderMetric("Content type", contentType) +
      access +
      "</article>";
  }

  function renderFullTextDownload(fullText, job) {
    var downloadUrl = fullText && fullText.download_url;
    if (isBrowserReadableUrl(downloadUrl)) {
      var safeUrl = String(downloadUrl).trim();
      return "<a class=\"download-link\" href=\"" + escapeHtml(safeUrl) + "\" download=\"" + escapeHtml(transcriptMetadataFilename(job)) + "\" target=\"_blank\" rel=\"noopener\">Download transcript/metadata</a>";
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
      target.innerHTML = "<p>No delivered jobs for this owner id yet.</p>";
      return;
    }
    target.innerHTML = jobs.map(function (job) {
      var completedAt = job.completed_at || "Completion time unavailable";
      return "<article class=\"library-job\"><div><h3>" + escapeHtml(job.filename || job.job_id || "Delivered job") + "</h3>" +
        "<p>" + escapeHtml(completedAt) + " · " + escapeHtml(formatMs(job.duration_ms)) + " · " +
        escapeHtml(String(job.clip_count || 0)) + " clip(s)</p></div>" +
        "<button class=\"ghost-button\" type=\"button\" data-job-id=\"" + escapeHtml(job.job_id) + "\">Open results</button></article>";
    }).join("");
    Array.prototype.forEach.call(target.querySelectorAll("[data-job-id]"), function (button) {
      button.addEventListener("click", function () {
        if (typeof onSelect === "function") {
          onSelect(button.getAttribute("data-job-id"));
        }
      });
    });
  }

  function renderClips(clips, highlights) {
    if (!clips.length && !highlights.length) {
      return "<p>No clips or highlights returned.</p>";
    }
    var clipHtml = clips.map(function (clip) {
      var downloadUrl = clip.download_url || (/^(https?:|file:|local:)/.test(String(clip.uri || "")) ? clip.uri : "");
      var downloadLink = downloadUrl ? "<a class=\"download-link\" href=\"" + escapeHtml(downloadUrl) + "\" download=\"" + escapeHtml(clip.filename || "clip.mp4") + "\" target=\"_blank\" rel=\"noopener\">Download clip</a>" : "<span class=\"download-link download-link--disabled\">Download unavailable</span>";
      return "<li class=\"clip-row\"><div><strong>" + escapeHtml(clip.filename || clip.asset_id || "clip") + "</strong><p>" +
        escapeHtml((clip.video_codec || "video") + " / " + (clip.audio_codec || "audio")) + " · " + escapeHtml(String(clip.byte_size || 0)) + " bytes</p>" + downloadLink + "</div><span class=\"timecode\">" +
        escapeHtml(rangeLabel(clip.source_range)) + "</span></li>";
    }).join("");
    var highlightHtml = highlights.map(function (highlight) {
      return "<li><strong>" + escapeHtml(highlight.title || highlight.highlight_id || "highlight") + "</strong><p>" +
        escapeHtml(highlight.reason || "No reason returned.") + "</p><span class=\"timecode\">" + escapeHtml(rangeLabel(highlight.source_range)) + "</span></li>";
    }).join("");
    return "<ul class=\"clip-list\">" + clipHtml + "</ul><ul class=\"highlight-list\">" + highlightHtml + "</ul>";
  }

  function renderHighlightText(items) {
    if (!items.length) {
      return "<p>No platform copy returned.</p>";
    }
    return "<div class=\"copy-list\">" + items.map(function (item) {
      var platforms = item.by_platform || {};
      return Object.keys(platforms).map(function (platformId) {
        var copy = platforms[platformId] || {};
        var caption = copy.caption || "";
        var tags = Array.isArray(copy.tags) ? copy.tags : [];
        return "<section class=\"copy-item\"><div class=\"copy-head\"><div><p class=\"section-kicker\">" + escapeHtml(platformId) + "</p><h3>" +
          escapeHtml(copy.headline || "Highlight copy") + "</h3></div><button class=\"copy-button\" type=\"button\" data-copy=\"" + escapeHtml(caption) + "\">Copy caption</button></div>" +
          "<div class=\"caption-box\">" + escapeHtml(caption) + "</div><div class=\"tag-row\">" + tags.map(function (tag) {
            return "<span>" + escapeHtml(tag) + "</span>";
          }).join("") + "</div></section>";
      }).join("");
    }).join("") + "</div>";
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

  function resetSteps(container) {
    Array.prototype.forEach.call(container.querySelectorAll("li"), function (item) {
      item.classList.remove("is-active", "is-done", "is-error");
    });
  }

  function markStep(container, step, state) {
    var item = container.querySelector("[data-step=\"" + step + "\"]");
    if (!item) {
      return;
    }
    item.classList.remove("is-active", "is-done", "is-error");
    item.classList.add("is-" + state);
  }

  function markErrorStep(container, stage) {
    var step = STEP_ORDER.indexOf(stage) >= 0 ? stage : "upload-session";
    markStep(container, step, "error");
  }

  function loadSettings(storage) {
    return {
      backendUrl: storage.getItem(STORAGE_KEYS.backendUrl) || "",
      ownerToken: storage.getItem(STORAGE_KEYS.ownerToken) || "",
      ownerId: storage.getItem(STORAGE_KEYS.ownerId) || "owner-browser"
    };
  }

  function saveSettings(storage, settings) {
    storage.setItem(STORAGE_KEYS.backendUrl, normalizeBackendUrl(settings.backendUrl));
    storage.setItem(STORAGE_KEYS.ownerToken, sanitizeText(settings.ownerToken));
    storage.setItem(STORAGE_KEYS.ownerId, sanitizeText(settings.ownerId) || "owner-browser");
  }

  function init(document) {
    var storage = root.localStorage;
    var els = {
      backendUrl: document.getElementById("backend-url"),
      ownerToken: document.getElementById("owner-token"),
      ownerId: document.getElementById("owner-id"),
      saveSettings: document.getElementById("save-settings"),
      form: document.getElementById("clip-form"),
      file: document.getElementById("video-file"),
      durationSeconds: document.getElementById("duration-seconds"),
      contentType: document.getElementById("content-type"),
      fileSummary: document.getElementById("file-summary"),
      metadataState: document.getElementById("metadata-state"),
      runSteps: document.getElementById("run-steps"),
      errorCard: document.getElementById("error-card"),
      loadLibrary: document.getElementById("load-library"),
      library: document.getElementById("library"),
      results: document.getElementById("results"),
      submit: document.querySelector(".submit-button")
    };

    var settings = loadSettings(storage);
    els.backendUrl.value = settings.backendUrl;
    els.ownerToken.value = settings.ownerToken;
    els.ownerId.value = settings.ownerId;

    els.saveSettings.addEventListener("click", function () {
      saveSettings(storage, readSettings(els));
      els.saveSettings.textContent = "Saved";
      root.setTimeout(function () { els.saveSettings.textContent = "Save locally"; }, 1200);
    });

    els.loadLibrary.addEventListener("click", function () {
      els.errorCard.hidden = true;
      els.errorCard.textContent = "";
      saveSettings(storage, readSettings(els));
      els.loadLibrary.disabled = true;
      fetchLibrary({
        backendUrl: els.backendUrl.value,
        ownerToken: els.ownerToken.value,
        ownerId: els.ownerId.value
      }).then(function (payload) {
        renderLibrary(els.library, payload, function (jobId) {
          fetchJobResult({
            backendUrl: els.backendUrl.value,
            ownerToken: els.ownerToken.value,
            ownerId: els.ownerId.value,
            jobId: jobId
          }).then(function (result) {
            renderResults(els.results, result);
          }).catch(function (err) {
            showError(els, err);
          });
        });
      }).catch(function (err) {
        showError(els, err);
      }).finally(function () {
        els.loadLibrary.disabled = false;
      });
    });

    els.file.addEventListener("change", function () {
      var file = els.file.files && els.file.files[0];
      updateFileMetadata(els, file);
    });

    els.form.addEventListener("submit", function (event) {
      event.preventDefault();
      els.errorCard.hidden = true;
      els.errorCard.textContent = "";
      resetSteps(els.runSteps);
      saveSettings(storage, readSettings(els));

      var file = els.file.files && els.file.files[0];
      var durationMs;
      try {
        durationMs = durationMsFromSeconds(els.durationSeconds.value);
      } catch (err) {
        showError(els, err);
        return;
      }

      var workflow;
      els.submit.disabled = true;
      try {
        workflow = runWorkflow({
          backendUrl: els.backendUrl.value,
          ownerToken: els.ownerToken.value,
          ownerId: els.ownerId.value,
          file: file,
          contentType: els.contentType.value,
          durationMs: durationMs,
          platformIds: selectedPlatformIds(document.querySelectorAll("input[name=\"platform\"]")),
          progress: function (step, state) { markStep(els.runSteps, step, state); }
        });
      } catch (err) {
        els.submit.disabled = false;
        showError(els, err);
        return;
      }
      workflow.then(function (payload) {
        renderResults(els.results, payload);
      }).catch(function (err) {
        showError(els, err);
      }).finally(function () {
        els.submit.disabled = false;
      });
    });
  }

  function readSettings(els) {
    return {
      backendUrl: els.backendUrl.value,
      ownerToken: els.ownerToken.value,
      ownerId: els.ownerId.value
    };
  }

  function updateFileMetadata(els, file) {
    els.metadataState.classList.remove("is-good", "is-warn");
    if (!file) {
      els.fileSummary.textContent = "MP4, MOV, or another browser-readable video file";
      els.metadataState.textContent = "Waiting for file";
      return;
    }
    els.fileSummary.textContent = file.name + " · " + formatBytes(file.size);
    els.contentType.value = contentTypeFor(file, els.contentType.value);
    els.metadataState.textContent = "Reading metadata";

    var video = document.createElement("video");
    var objectUrl = URL.createObjectURL(file);
    video.preload = "metadata";
    video.onloadedmetadata = function () {
      URL.revokeObjectURL(objectUrl);
      if (Number.isFinite(video.duration) && video.duration > 0) {
        els.durationSeconds.value = String(Math.round(video.duration * 1000) / 1000);
        els.metadataState.textContent = "Metadata loaded";
        els.metadataState.classList.add("is-good");
      } else {
        manualDurationNeeded(els, objectUrl);
      }
    };
    video.onerror = function () {
      manualDurationNeeded(els, objectUrl);
    };
    video.src = objectUrl;
  }

  function manualDurationNeeded(els, objectUrl) {
    URL.revokeObjectURL(objectUrl);
    els.metadataState.textContent = "Enter duration manually";
    els.metadataState.classList.add("is-warn");
    if (!els.durationSeconds.value) {
      els.durationSeconds.focus();
    }
  }

  function showError(els, err) {
    var stage = err && err.stage ? err.stage : "upload-session";
    markErrorStep(els.runSteps, stage);
    els.errorCard.hidden = false;
    els.errorCard.textContent = humanStage(stage) + ": " + sanitizeText(err && err.message ? err.message : "The request failed safely. Check settings and try again.");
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
    contentTypeFor: contentTypeFor,
    durationMsFromSeconds: durationMsFromSeconds,
    fetchJobResult: fetchJobResult,
    fetchLibrary: fetchLibrary,
    init: init,
    formatMs: formatMs,
    jobResultUrl: jobResultUrl,
    libraryUrl: libraryUrl,
    loadSettings: loadSettings,
    normalizeBackendUrl: normalizeBackendUrl,
    runWorkflow: runWorkflow,
    renderLibrary: renderLibrary,
    renderResults: renderResults,
    safeApiMessage: safeApiMessage,
    saveSettings: saveSettings,
    selectedPlatformIds: selectedPlatformIds,
    uploadBytesDirectly: uploadBytesDirectly
  };

  root.GrandWizardConsole = api;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }

  if (root.document) {
    root.document.addEventListener("DOMContentLoaded", function () { init(root.document); });
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
