const $ = (id) => document.getElementById(id);

const form = $("analyze-form");
const urlInput = $("repo-url");
const analyzeBtn = $("analyze-btn");
const sampleBtn = $("sample-btn");
const progressPanel = $("progress-panel");
const errorPanel = $("error-panel");
const results = $("results");

let pollTimer = null;
let currentResult = null;

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function setBusy(busy) {
  analyzeBtn.disabled = busy;
  sampleBtn.disabled = busy;
  analyzeBtn.textContent = busy ? "Analyzing…" : "Analyze repo";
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

function renderDiff(diffText) {
  const lines = (diffText || "").split("\n");
  return lines
    .map((line) => {
      let cls = "ctx";
      if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) cls = "meta";
      else if (line.startsWith("+")) cls = "add";
      else if (line.startsWith("-")) cls = "del";
      return `<span class="${cls}">${esc(line)}</span>`;
    })
    .join("");
}

function survivorCard(m) {
  return `
    <article class="panel mutant-card">
      <div class="mutant-head">
        <span class="mutant-id">${esc(m.id)}</span>
        <span class="mutant-loc">${esc(m.file)}:${esc(m.line)}</span>
        <span class="op-badge">${esc(m.operator_label)}</span>
        <span class="confidence">confidence: ${esc(m.confidence)}${m.reason === "timeout" ? " · timeout" : ""}</span>
      </div>
      <div class="mutant-body">
        <div class="change-pill">
          <span>${esc(m.before.trim())}</span><span class="arrow">→</span><span class="after">${esc(m.after.trim())}</span>
        </div>
        <p class="explanation">${esc(m.explanation)}</p>
        <pre class="diff">${renderDiff(m.diff)}</pre>
        <div class="test-block">
          <div class="test-head">
            <h3>Test that kills it</h3>
            <button type="button" class="ghost small copy-btn" data-copy="${esc(m.suggested_test)}">Copy test</button>
          </div>
          <pre class="code">${esc(m.suggested_test)}</pre>
        </div>
      </div>
    </article>
  `;
}

function renderResult(result) {
  currentResult = result;
  const { summary } = result;
  $("score-value").textContent = `${summary.score}%`;
  $("score-fraction").textContent = `${summary.killed} / ${summary.total} killed`;
  $("score-verdict").textContent = summary.verdict;
  $("repo-meta").textContent = `${result.repo_url} · baseline passed in ${result.baseline.duration_s}s · total ${result.duration_s}s`;
  $("stat-total").textContent = summary.total;
  $("stat-killed").textContent = summary.killed;
  $("stat-survived").textContent = summary.survived;

  const survivors = result.mutants.filter((m) => m.status === "survived");
  const killed = result.mutants.filter((m) => m.status !== "survived");

  $("survivors-list").innerHTML = survivors.length
    ? survivors.map(survivorCard).join("")
    : `<div class="panel"><p class="muted">No survivors — every injected mutation was caught by your suite. 🎉</p></div>`;

  $("killed-summary").textContent = `Killed mutants (${killed.length})`;
  $("killed-list").innerHTML = killed
    .map(
      (m) => `
      <div class="killed-row">
        <span class="ok">✓</span>
        <span>${esc(m.id)}</span>
        <span class="where">${esc(m.file)}:${esc(m.line)}</span>
        <span>${esc(m.before.trim())} → ${esc(m.after.trim())}</span>
      </div>`
    )
    .join("");

  progressPanel.classList.add("hidden");
  results.classList.remove("hidden");
  window.scrollTo({ top: 0, behavior: "smooth" });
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
    } else if (job.status === "error") {
      clearInterval(pollTimer);
      pollTimer = null;
      setBusy(false);
      showError(job);
    }
  } catch (error) {
    clearInterval(pollTimer);
    pollTimer = null;
    setBusy(false);
    showError({ error: `Lost connection while polling: ${error.message}` });
  }
}

async function startAnalysis(payload) {
  if (pollTimer) clearInterval(pollTimer);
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
    pollTimer = setInterval(() => pollJob(data.job_id), 600);
    pollJob(data.job_id);
  } catch (error) {
    setBusy(false);
    showError({ error: error.message });
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const url = urlInput.value.trim();
  if (!url) return;
  startAnalysis({ url });
});

sampleBtn.addEventListener("click", () => {
  startAnalysis({ sample: true });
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
  button.textContent = "Copied!";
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

$("export-md").addEventListener("click", () => {
  if (!currentResult) return;
  download("mutante-report.md", currentResult.markdown_report || "", "text/markdown");
});

$("export-json").addEventListener("click", () => {
  if (!currentResult) return;
  const { markdown_report, ...jsonPayload } = currentResult;
  download("mutante-report.json", JSON.stringify(jsonPayload, null, 2), "application/json");
});
