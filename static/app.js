const form = $("analyze-form");
const urlInput = $("repo-url");
const analyzeBtn = $("analyze-btn");
const sampleBtn = $("sample-btn");
const progressPanel = $("progress-panel");
const errorPanel = $("error-panel");
const results = $("results");
const cancelBtn = $("cancel-btn");

let pollTimer = null;
let eventSource = null;
let currentJobId = null;
let currentResult = null;

function setBusy(busy) {
  analyzeBtn.disabled = busy;
  sampleBtn.disabled = busy;
  analyzeBtn.textContent = busy ? "Analyzing…" : "Analyze repo";
  cancelBtn.classList.toggle("hidden", !busy);
}

function resetPanels() {
  errorPanel.classList.add("hidden");
  results.classList.add("hidden");
  progressPanel.classList.remove("hidden");
  $("error-output").classList.add("hidden");
  $("error-output").textContent = "";
}

function showProgress(job) {
  const badge = $("stage-badge");
  badge.textContent = job.stage || job.status;
  badge.className = "badge" + (job.status === "done" ? " done" : job.status === "error" ? " error" : "");
  $("progress-message").textContent = job.message || "";
  const done = job.progress?.done || 0;
  const total = job.progress?.total || 0;
  $("progress-count").textContent = total ? `${done} / ${total}` : "";
  const fill = $("progress-fill");
  if (total > 0) {
    fill.classList.remove("indeterminate");
    fill.style.width = `${Math.min(100, Math.round((done / total) * 100))}%`;
  } else if (job.status === "running" || job.status === "queued") {
    fill.classList.add("indeterminate");
    fill.style.width = "";
  }
}

function showError(job) {
  progressPanel.classList.add("hidden");
  errorPanel.classList.remove("hidden");
  $("error-message").textContent = job.error || job.message || "Unknown error";
  if (job.error_output) {
    const out = $("error-output");
    out.textContent = job.error_output;
    out.classList.remove("hidden");
  }
}

function stopStreaming() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = null;
  if (eventSource) eventSource.close();
  eventSource = null;
}

async function finishJob(jobId) {
  stopStreaming();
  try {
    const response = await fetch(`/api/jobs/${jobId}`);
    if (!response.ok) throw new Error("Job lookup failed");
    const job = await response.json();
    setBusy(false);
    if (job.status === "done") {
      renderResult(job.result);
      loadHistory();
    } else if (job.status === "cancelled") {
      progressPanel.classList.add("hidden");
      showError({ error: "Analysis cancelled." });
    } else {
      showError(job);
    }
  } catch (error) {
    setBusy(false);
    showError({ error: `Lost connection: ${error.message}` });
  }
}

async function pollJob(jobId) {
  try {
    const response = await fetch(`/api/jobs/${jobId}`);
    if (!response.ok) throw new Error("Job lookup failed");
    const job = await response.json();
    showProgress(job);
    if (job.status === "done") {
      clearInterval(pollTimer);
      pollTimer = null;
      setBusy(false);
      renderResult(job.result);
      loadHistory();
    } else if (job.status === "error") {
      clearInterval(pollTimer);
      pollTimer = null;
      setBusy(false);
      showError(job);
    } else if (job.status === "cancelled") {
      clearInterval(pollTimer);
      pollTimer = null;
      setBusy(false);
      progressPanel.classList.add("hidden");
      showError({ error: "Analysis cancelled." });
    }
  } catch (error) {
    clearInterval(pollTimer);
    pollTimer = null;
    setBusy(false);
    showError({ error: `Lost connection while polling: ${error.message}` });
  }
}

function startPolling(jobId) {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(() => pollJob(jobId), 1000);
  pollJob(jobId);
}

function startStreaming(jobId) {
  if (!window.EventSource) {
    startPolling(jobId);
    return;
  }
  try {
    eventSource = new EventSource(`/api/jobs/${jobId}/events`);
    eventSource.addEventListener("progress", (event) => {
      try {
        showProgress(JSON.parse(event.data));
      } catch {
        /* ignore malformed event */
      }
    });
    eventSource.addEventListener("done", () => finishJob(jobId));
    eventSource.onerror = () => {
      if (eventSource) {
        eventSource.close();
        eventSource = null;
      }
      startPolling(jobId);
    };
  } catch {
    startPolling(jobId);
  }
}

async function startAnalysis(payload) {
  stopStreaming();
  resetPanels();
  setBusy(true);
  showProgress({ stage: "queued", status: "queued", message: "Submitting…", progress: { done: 0, total: 0 } });
  try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not start analysis");
    currentJobId = data.job_id;
    startStreaming(data.job_id);
    loadHistory();
  } catch (error) {
    setBusy(false);
    showError({ error: error.message });
  }
}

function buildPayload(extra = {}) {
  const payload = { ...extra };
  const maxMutants = Number($("max-mutants").value);
  const timeout = Number($("timeout-per-mutant").value);
  if (maxMutants >= 1) payload.max_mutants = maxMutants;
  if (timeout >= 1) payload.timeout_per_mutant = timeout;
  const workers = Number($("workers")?.value);
  if (workers >= 1) payload.workers = workers;
  if ($("use-coverage").checked) payload.use_coverage = true;
  if (!$("synth-enabled").checked) payload.synth = false;
  payload.locale = getLocale();
  return payload;
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const url = urlInput.value.trim();
  if (!url) return;
  startAnalysis(buildPayload({ url }));
});

sampleBtn.addEventListener("click", () => {
  startAnalysis(buildPayload({ sample: true }));
});

cancelBtn.addEventListener("click", async () => {
  if (!currentJobId) return;
  cancelBtn.disabled = true;
  try {
    await fetch(`/api/jobs/${currentJobId}/cancel`, { method: "POST" });
  } catch {
    /* polling will surface state */
  } finally {
    cancelBtn.disabled = false;
  }
});

["survivor-search", "operator-filter", "confidence-filter", "survivor-sort"].forEach((id) => {
  $(id).addEventListener("input", renderSurvivors);
  $(id).addEventListener("change", renderSurvivors);
});

document.addEventListener("click", async (event) => {
  const button = event.target.closest(".copy-btn");
  if (!button) return;
  const text = button.getAttribute("data-copy") || "";
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  const original = button.textContent;
  button.textContent = t("copy");
  button.classList.add("copied");
  setTimeout(() => {
    button.textContent = original;
    button.classList.remove("copied");
  }, 1400);
});

function download(filename, content, type) {
  const blob = new Blob([content], { type });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

$("export-md").addEventListener("click", async () => {
  if (!currentResult) return;
  try {
    if (currentJobId) {
      const response = await fetch(`/api/jobs/${currentJobId}/markdown?locale=${getLocale()}`);
      if (response.ok) {
        download("mutante-report.md", await response.text(), "text/markdown");
        return;
      }
    }
  } catch {
    /* fall back to embedded markdown */
  }
  download("mutante-report.md", currentResult.markdown_report || "", "text/markdown");
});

$("export-json").addEventListener("click", () => {
  if (!currentResult) return;
  const { markdown_report, ...jsonPayload } = currentResult;
  download("mutante-report.json", JSON.stringify(jsonPayload, null, 2), "application/json");
});

$("export-tests").addEventListener("click", () => {
  if (!currentJobId) return;
  window.location.href = `/api/jobs/${currentJobId}/killing-tests`;
});

$("pr-preview").addEventListener("click", async () => {
  const pr = $("pr-ref").value.trim();
  const out = $("pr-output");
  if (!pr || !currentJobId) {
    out.textContent = "Run an analysis and enter a PR reference first.";
    out.classList.remove("hidden");
    return;
  }
  out.textContent = "Building preview…";
  out.classList.remove("hidden");
  try {
    const response = await fetch("/api/github/pr-review", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_id: currentJobId, pr, dry_run: true }),
    });
    const data = await response.json();
    out.textContent = JSON.stringify(data, null, 2);
  } catch (error) {
    out.textContent = `Preview failed: ${error.message}`;
  }
});

$("lang-select").addEventListener("change", (event) => {
  setLocale(event.target.value);
  if (currentResult) renderResult(currentResult);
});

applyI18n();

async function loadHistory() {
  const container = $("history-list");
  try {
    const response = await fetch("/api/jobs?limit=10");
    if (!response.ok) throw new Error("history unavailable");
    const data = await response.json();
    const jobs = data.jobs || [];
    if (!jobs.length) {
      container.innerHTML = `<p class="muted small">No analyses yet.</p>`;
      return;
    }
    container.innerHTML = jobs.map((job) => {
      const score = job.summary?.score;
      const scoreText = score !== undefined ? `${score}%` : "";
      const repo = job.repo_url || job.message || "Analysis";
      return `
        <button type="button" class="history-row" data-job="${esc(job.id)}" data-status="${esc(job.status)}">
          <span class="history-status ${esc(job.status)}">${esc(job.status)}</span>
          <span class="history-repo">${esc(repo)}</span>
          <span class="history-score">${esc(scoreText)}</span>
          <span class="muted small">${esc(formatTime(job.created_at))}</span>
        </button>`;
    }).join("");
  } catch (error) {
    container.innerHTML = `<p class="muted small">Could not load history: ${esc(error.message)}</p>`;
  }
}

$("history-list").addEventListener("click", async (event) => {
  const row = event.target.closest(".history-row");
  if (!row) return;
  const jobId = row.getAttribute("data-job");
  currentJobId = jobId;
  try {
    const response = await fetch(`/api/jobs/${jobId}`);
    const job = await response.json();
    if (job.status === "done" && job.result) {
      errorPanel.classList.add("hidden");
      progressPanel.classList.add("hidden");
      renderResult(job.result);
    } else {
      showProgress(job);
      progressPanel.classList.remove("hidden");
      results.classList.add("hidden");
      startStreaming(jobId);
    }
  } catch (error) {
    showError({ error: error.message });
  }
});

$("refresh-history").addEventListener("click", loadHistory);
loadHistory();
