(function (root) {
  "use strict";

  var STORAGE_KEYS = {
    backendUrl: "grandWizard.backendUrl",
    ownerToken: "grandWizard.ownerToken",
    ownerId: "grandWizard.ownerId"
  };

  var STEP_ORDER = ["upload-session", "direct-upload", "job-create", "job-process", "delivery-fetch"];
  var VIEW_NAMES = ["current-job", "previous-clips", "settings"];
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

  function selectedCaptionTemplateIds(inputs) {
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
    if (Array.isArray(input.captionTemplateIds) && input.captionTemplateIds.length) {
      payload.caption_template_ids = input.captionTemplateIds.map(sanitizeText).filter(Boolean);
    }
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

  function captionTemplatesUrl(backendUrl, ownerId) {
    return normalizeBackendUrl(backendUrl) + "/caption-templates?owner_id=" + encodeURIComponent(sanitizeText(ownerId));
  }

  function captionTemplateUrl(backendUrl, templateId, ownerId) {
    return normalizeBackendUrl(backendUrl) + "/caption-templates/" + encodeURIComponent(sanitizeText(templateId)) + "?owner_id=" + encodeURIComponent(sanitizeText(ownerId));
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
            captionTemplateIds: options.captionTemplateIds,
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
        var advancePayload = {
          platform_ids: options.platformIds,
          platform_config_selection: "default"
        };
        if (Array.isArray(options.captionTemplateIds) && options.captionTemplateIds.length) {
          advancePayload.caption_template_ids = options.captionTemplateIds.map(sanitizeText).filter(Boolean);
        }
        return advanceJobUntilDelivered(fetchImpl, backendUrl, headers, job, advancePayload, progress);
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

  function fetchCaptionTemplates(options) {
    assertConfigured(options);
    var fetchImpl = options.fetchImpl || root.fetch;
    return callJson(fetchImpl, captionTemplatesUrl(options.backendUrl, options.ownerId), {
      method: "GET",
      headers: authHeaders(options.ownerToken)
    }, "caption-template");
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
      "direct-upload": "direct Storage upload",
      "job-create": "clip job creation",
      "job-process": "clip job processing",
      "delivery-fetch": "delivery fetch",
      "library-fetch": "previous results fetch",
      "caption-template": "caption template request"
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
      "<article class=\"result-card result-card--telemetry\"><h3>Job telemetry</h3>",
      renderMetric("Job id", job.job_id || "unknown"),
      renderMetric("State", formatState(job.state)),
      renderMetric("Filename", source.filename || "unknown"),
      renderMetric("Duration", formatMs(source.duration_ms)),
      renderMetric("Content type", source.content_type || "unknown"),
      "</article>",
      renderSourceVideo(sourceVideo, source),
      renderDeliveryPackage(clips, highlights, highlightText),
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
      ? "<a class=\"download-link\" href=\"" + escapeHtml(String(downloadUrl).trim()) + "\" download=\"" + escapeHtml(filename) + "\" target=\"_blank\" rel=\"noopener\">Open source video</a>"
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

  function renderDeliveryPackage(clips, highlights, highlightText) {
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
      return renderClipDeliveryCard(clip, highlight, textOutput, index);
    });

    highlightText.forEach(function (textOutput, index) {
      var textId = sanitizeText(textOutput && textOutput.highlight_id);
      if (textId && usedTextIds[textId]) {
        return;
      }
      var highlight = findHighlightById(highlights, textId) || highlights[index] || null;
      cards.push(renderCaptionOnlyCard(highlight, textOutput, index));
    });

    if (!cards.length) {
      cards = highlights.map(function (highlight, index) {
        return renderCaptionOnlyCard(highlight, null, index);
      });
    }

    return "<article class=\"result-card result-card--wide\"><div class=\"result-card__head\"><div><p class=\"section-kicker\">Delivery</p><h3>Clip downloads with matching copy</h3></div></div>" +
      "<div class=\"delivery-list\">" + cards.join("") + "</div></article>";
  }

  function renderClipDeliveryCard(clip, highlight, textOutput, index) {
    var filename = clip.filename || clip.asset_id || "clip-" + String(index + 1) + ".mp4";
    var title = (highlight && highlight.title) || filename;
    var reason = (highlight && highlight.reason) || "No highlight description returned.";
    var downloadUrl = clipDownloadUrl(clip);
    var action = downloadUrl
      ? "<a class=\"download-link\" href=\"" + escapeHtml(downloadUrl) + "\" download=\"" + escapeHtml(filename) + "\" target=\"_blank\" rel=\"noopener\">Download clip</a>"
      : "<span class=\"download-link download-link--disabled\">Download unavailable</span>";
    return "<section class=\"delivery-card\"><div class=\"delivery-card__top\"><div><p class=\"section-kicker\">Clip " + escapeHtml(String(index + 1)) + "</p><h4>" +
      escapeHtml(title) + "</h4><p>" + escapeHtml(reason) + "</p></div><span class=\"timecode\">" + escapeHtml(rangeLabel(clip.source_range || (highlight && highlight.source_range))) + "</span></div>" +
      "<div class=\"asset-row\"><div><strong>" + escapeHtml(filename) + "</strong><p>" +
      escapeHtml((clip.video_codec || "video") + " / " + (clip.audio_codec || "audio")) + " · " + escapeHtml(String(clip.byte_size || 0)) + " bytes</p></div>" + action + "</div>" +
      renderPlatformCopy(textOutput) + "</section>";
  }

  function renderCaptionOnlyCard(highlight, textOutput, index) {
    var title = (highlight && highlight.title) || "Highlight copy";
    var reason = (highlight && highlight.reason) || "Caption output without a downloadable clip in this delivery.";
    return "<section class=\"delivery-card delivery-card--caption-only\"><div class=\"delivery-card__top\"><div><p class=\"section-kicker\">Caption " + escapeHtml(String(index + 1)) + "</p><h4>" +
      escapeHtml(title) + "</h4><p>" + escapeHtml(reason) + "</p></div><span class=\"timecode\">" + escapeHtml(rangeLabel(highlight && highlight.source_range)) + "</span></div>" +
      renderPlatformCopy(textOutput) + "</section>";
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
        escapeHtml(copy.headline || "Platform caption") + "</h5></div><button class=\"copy-button\" type=\"button\" data-copy=\"" + escapeHtml(caption) + "\">Copy caption</button></div>" +
        "<div class=\"caption-box\">" + escapeHtml(caption) + "</div><div class=\"tag-row\">" + tags.map(function (tag) {
          return "<span>" + escapeHtml(tag) + "</span>";
        }).join("") + "</div></section>";
    });
    var templateMarkup = templateIds.map(function (templateId) {
      var copy = templates[templateId] || {};
      var caption = copy.caption || "";
      return "<section class=\"platform-copy platform-copy--template\"><div class=\"copy-head\"><div><p class=\"section-kicker\">" +
        escapeHtml(copy.platform_label || "Caption template") + "</p><h5>" + escapeHtml(copy.display_label || copy.template_name || templateId) +
        "</h5></div><button class=\"copy-button\" type=\"button\" data-copy=\"" + escapeHtml(caption) + "\">Copy caption</button></div>" +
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
    return findHighlightById(highlights, highlightId) || findHighlightByRange(highlights, clip && clip.source_range) || highlights[index] || null;
  }

  function findTextForHighlight(highlight, clip, index, highlightText) {
    var highlightId = sanitizeText((highlight && highlight.highlight_id) || (clip && clip.highlight_id));
    if (highlightId) {
      var found = highlightText.filter(function (item) { return sanitizeText(item && item.highlight_id) === highlightId; })[0];
      if (found) {
        return found;
      }
    }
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
    return VIEW_NAMES.indexOf(view) >= 0 ? view : "current-job";
  }

  function showView(document, viewName, focusPanel) {
    var activeView = VIEW_NAMES.indexOf(viewName) >= 0 ? viewName : "current-job";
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


  function templateRequestOptions(els) {
    return {
      backendUrl: els.backendUrl.value,
      ownerToken: els.ownerToken.value,
      ownerId: els.ownerId.value
    };
  }

  function loadAndRenderCaptionTemplates(els) {
    if (!els.captionTemplateList || !els.jobTemplateList) {
      return Promise.resolve({ templates: [] });
    }
    hideError(els.captionTemplateError);
    return fetchCaptionTemplates(templateRequestOptions(els)).then(function (payload) {
      var templates = payload && Array.isArray(payload.templates) ? payload.templates : [];
      renderCaptionTemplates(els, templates);
      return payload;
    }).catch(function (err) {
      showTemplateError(els, err);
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
      deleteCaptionTemplate(templateRequestOptions(els), templateId).then(function () {
        return loadAndRenderCaptionTemplates(els);
      }).catch(function (err) {
        showTemplateError(els, err);
      });
    });
    renderCaptionTemplateSelection(els.jobTemplateList, items);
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

  function renderCaptionTemplateSelection(target, templates) {
    if (!target) {
      return;
    }
    target.className = templates.length ? "template-selection-list" : "template-selection-empty";
    if (!templates.length) {
      target.innerHTML = "No backend caption templates selected. Default platform captions will be generated.";
      return;
    }
    target.innerHTML = templates.map(function (template) {
      return "<label><input type=\"checkbox\" name=\"caption-template\" value=\"" + escapeHtml(template.template_id) + "\"> <strong>" +
        escapeHtml(template.display_name) + "</strong><span>" + escapeHtml(template.platform_label) + " · " +
        escapeHtml(template.display_label) + "</span></label>";
    }).join("");
  }
  function init(document) {
    var storage = root.localStorage;
    var els = {
      backendUrl: document.getElementById("backend-url"),
      ownerToken: document.getElementById("owner-token"),
      ownerId: document.getElementById("owner-id"),
      saveSettings: document.getElementById("save-settings"),
      clearSettings: document.getElementById("clear-settings"),
      settingsState: document.getElementById("settings-state"),
      currentSetupPrompt: document.getElementById("current-setup-prompt"),
      librarySetupPrompt: document.getElementById("library-setup-prompt"),
      activeJobId: document.getElementById("active-job-id"),
      form: document.getElementById("clip-form"),
      file: document.getElementById("video-file"),
      durationSeconds: document.getElementById("duration-seconds"),
      contentType: document.getElementById("content-type"),
      fileSummary: document.getElementById("file-summary"),
      metadataState: document.getElementById("metadata-state"),
      runSteps: document.getElementById("run-steps"),
      errorCard: document.getElementById("error-card"),
      libraryErrorCard: document.getElementById("library-error-card"),
      loadLibrary: document.getElementById("load-library"),
      library: document.getElementById("library"),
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
      jobTemplateList: document.getElementById("job-template-list"),
      submit: document.querySelector(".submit-button")
    };

    var settings = loadSettings(storage);
    els.backendUrl.value = settings.backendUrl;
    els.ownerToken.value = settings.ownerToken;
    els.ownerId.value = settings.ownerId;
    updateSetupPrompts(els);
    renderCaptionTemplates(els, []);
    showView(document, currentViewFromHash(root.location && root.location.hash), false);

    if (typeof root.addEventListener === "function") {
      root.addEventListener("hashchange", function () {
        showView(document, currentViewFromHash(root.location && root.location.hash), true);
      });
    }

    [els.backendUrl, els.ownerToken, els.ownerId].forEach(function (input) {
      input.addEventListener("input", function () {
        updateSetupPrompts(els);
        setSettingsState(els, "Unsaved local changes", "is-warn");
      });
    });

    els.saveSettings.addEventListener("click", function () {
      saveSettings(storage, readSettings(els));
      updateSetupPrompts(els);
      setSettingsState(els, "Saved locally", "is-good");
      els.saveSettings.textContent = "Saved";
      if (els.captionTemplateList) {
        loadAndRenderCaptionTemplates(els).catch(function () {});
      }
      root.setTimeout(function () {
        els.saveSettings.textContent = "Save locally";
        setSettingsState(els, "Stored locally", "");
      }, 1200);
    });

    if (els.clearSettings) {
      els.clearSettings.addEventListener("click", function () {
        clearSettings(storage);
        els.backendUrl.value = "";
        els.ownerToken.value = "";
        els.ownerId.value = "owner-browser";
        updateSetupPrompts(els);
        renderCaptionTemplates(els, []);
        resetCaptionTemplateForm(els);
        setSettingsState(els, "Local settings cleared", "is-warn");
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

    if (els.saveCaptionTemplate) {
      els.saveCaptionTemplate.addEventListener("click", function () {
        saveSettings(storage, readSettings(els));
        updateSetupPrompts(els);
        hideError(els.captionTemplateError);
        var templateId = sanitizeText(els.captionTemplateId && els.captionTemplateId.value);
        var request = templateId
          ? updateCaptionTemplate(templateRequestOptions(els), templateId, readCaptionTemplateForm(els))
          : createCaptionTemplate(templateRequestOptions(els), readCaptionTemplateForm(els));
        els.saveCaptionTemplate.disabled = true;
        request.then(function () {
          resetCaptionTemplateForm(els);
          return loadAndRenderCaptionTemplates(els);
        }).catch(function (err) {
          showTemplateError(els, err);
        }).finally(function () {
          els.saveCaptionTemplate.disabled = false;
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
      hideError(els.libraryErrorCard);
      saveSettings(storage, readSettings(els));
      updateSetupPrompts(els);
      els.loadLibrary.disabled = true;
      fetchLibrary({
        backendUrl: els.backendUrl.value,
        ownerToken: els.ownerToken.value,
        ownerId: els.ownerId.value
      }).then(function (payload) {
        renderLibrary(els.library, payload, function (jobId) {
          hideError(els.libraryErrorCard);
          fetchJobResult({
            backendUrl: els.backendUrl.value,
            ownerToken: els.ownerToken.value,
            ownerId: els.ownerId.value,
            jobId: jobId
          }).then(function (result) {
            renderResults(els.previousResults || els.results, result);
          }).catch(function (err) {
            showLibraryError(els, err);
          });
        });
      }).catch(function (err) {
        showLibraryError(els, err);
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
      hideError(els.errorCard);
      resetSteps(els.runSteps);
      saveSettings(storage, readSettings(els));
      updateSetupPrompts(els);
      if (els.activeJobId) {
        els.activeJobId.textContent = "Waiting for job id";
      }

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
          captionTemplateIds: selectedCaptionTemplateIds(document.querySelectorAll("input[name=\"caption-template\"]")),
          progress: function (step, state) { markStep(els.runSteps, step, state); },
          onJobCreated: function (job) {
            if (els.activeJobId) {
              els.activeJobId.textContent = sanitizeText(job && job.job_id) || "unknown";
            }
          }
        });
      } catch (err) {
        els.submit.disabled = false;
        showError(els, err);
        return;
      }
      workflow.then(function (payload) {
        if (els.activeJobId) {
          els.activeJobId.textContent = sanitizeText(payload.job && payload.job.job_id) || "unknown";
        }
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

  function updateSetupPrompts(els) {
    var missing = !normalizeBackendUrl(els.backendUrl.value) || !sanitizeText(els.ownerToken.value) || !sanitizeText(els.ownerId.value);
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
  }

  function showTemplateError(els, err) {
    var card = els.captionTemplateError || els.errorCard;
    if (!card) {
      return;
    }
    card.hidden = false;
    card.textContent = humanStage("caption-template") + ": " + sanitizeText(err && err.message ? err.message : "The caption template request failed safely.");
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
    clearSettings: clearSettings,
    currentViewFromHash: currentViewFromHash,
    durationMsFromSeconds: durationMsFromSeconds,
    createCaptionTemplate: createCaptionTemplate,
    deleteCaptionTemplate: deleteCaptionTemplate,
    fetchJobResult: fetchJobResult,
    fetchLibrary: fetchLibrary,
    fetchCaptionTemplates: fetchCaptionTemplates,
    init: init,
    formatMs: formatMs,
    jobResultUrl: jobResultUrl,
    libraryUrl: libraryUrl,
    captionTemplateUrl: captionTemplateUrl,
    captionTemplatesUrl: captionTemplatesUrl,
    loadSettings: loadSettings,
    normalizeBackendUrl: normalizeBackendUrl,
    runWorkflow: runWorkflow,
    renderLibrary: renderLibrary,
    renderResults: renderResults,
    renderCaptionTemplates: renderCaptionTemplates,
    showView: showView,
    safeApiMessage: safeApiMessage,
    saveSettings: saveSettings,
    selectedPlatformIds: selectedPlatformIds,
    selectedCaptionTemplateIds: selectedCaptionTemplateIds,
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
