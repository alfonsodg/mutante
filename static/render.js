const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function renderDiff(diffText) {
  let newLine = 0;
  const lines = (diffText || "").split("\n");
  return lines
    .map((line) => {
      let cls = "ctx";
      let gutter = "";
      if (line.startsWith("@@")) {
        cls = "meta";
        const match = line.match(/\+(\d+)/);
        if (match) newLine = Number(match[1]);
      } else if (line.startsWith("+++") || line.startsWith("---")) {
        cls = "meta";
      } else if (line.startsWith("+")) {
        cls = "add";
        gutter = String(newLine);
        newLine += 1;
      } else if (line.startsWith("-")) {
        cls = "del";
      } else {
        gutter = String(newLine);
        newLine += 1;
      }
      return `<span class="diff-line"><span class="ln" aria-hidden="true">${esc(gutter)}</span><span class="${cls}">${esc(line)}</span></span>`;
    })
    .join("");
}

function survivorCard(m) {
  const badges = [];
  if (m.source === "llm") badges.push(`<span class="source-badge llm">LLM</span>`);
  if (m.test_verified) badges.push(`<span class="verified-badge">✓ ${esc(t("verified-test"))}</span>`);
  if (m.possible_equivalent) badges.push(`<span class="equivalent-badge" title="${esc(m.equivalent_reason || "")}">possible equivalent</span>`);
  const rationale = m.rationale ? `<p class="rationale"><strong>Why this bug is realistic:</strong> ${esc(m.rationale)}</p>` : "";
  const verification = !m.test_verified && m.test_verification?.reason
    ? `<p class="muted small verification-note">Not verified: ${esc(m.test_verification.reason)}</p>`
    : "";
  return `
    <article class="panel mutant-card" data-operator="${esc(m.operator)}" data-confidence="${esc(m.confidence)}" data-file="${esc(m.file)}">
      <div class="mutant-head">
        <span class="mutant-id">${esc(m.id)}</span>
        <span class="mutant-loc">${esc(m.file)}:${esc(m.line)}</span>
        <span class="op-badge">${esc(m.operator_label)}</span>
        ${badges.join(" ")}
        <span class="confidence">confidence: ${esc(m.confidence)}${m.reason === "timeout" ? " · timeout" : ""}</span>
      </div>
      <div class="mutant-body">
        <div class="change-pill">
          <span>${esc(m.before.trim())}</span><span class="arrow">→</span><span class="after">${esc(m.after.trim())}</span>
        </div>
        <p class="explanation">${esc(m.explanation)}</p>
        ${rationale}
        <pre class="diff" aria-label="Unified diff">${renderDiff(m.diff)}</pre>
        <div class="test-block">
          <div class="test-head">
            <h3>${esc(t("kills-title"))}${m.test_verified ? ` · ${esc(t("verified"))}` : ""}</h3>
            <button type="button" class="ghost small copy-btn" data-copy="${esc(m.suggested_test)}">${esc(t("copy-test"))}</button>
          </div>
          <pre class="code">${esc(m.suggested_test)}</pre>
          ${verification}
        </div>
      </div>
    </article>
  `;
}

function getSurvivors() {
  if (!currentResult) return [];
  return currentResult.mutants.filter((m) => m.status === "survived");
}

function renderSurvivors() {
  const query = $("survivor-search").value.trim().toLowerCase();
  const operator = $("operator-filter").value;
  const confidence = $("confidence-filter").value;
  const sort = $("survivor-sort").value;
  let survivors = getSurvivors().filter((m) => {
    if (operator && m.operator !== operator) return false;
    if (confidence && m.confidence !== confidence) return false;
    if (query) {
      const haystack = `${m.id} ${m.file} ${m.func_name || ""} ${m.explanation} ${m.before} ${m.after}`.toLowerCase();
      if (!haystack.includes(query)) return false;
    }
    return true;
  });
  survivors = survivors.slice().sort((a, b) => {
    if (sort === "operator") return a.operator.localeCompare(b.operator) || a.file.localeCompare(b.file);
    if (sort === "confidence") return String(b.confidence).localeCompare(String(a.confidence)) || a.file.localeCompare(b.file);
    return a.file.localeCompare(b.file) || a.line - b.line;
  });
  $("filter-count").textContent = `${survivors.length} / ${getSurvivors().length}`;
  $("survivors-list").innerHTML = survivors.length
    ? survivors.map(survivorCard).join("")
    : `<div class="panel"><p class="muted">No survivors match these filters.</p></div>`;
}

function renderOperatorStats(result) {
  const stats = result.summary?.by_operator || {};
  const keys = Object.keys(stats).sort();
  $("operator-stats").innerHTML = keys.length
    ? keys.map((key) => {
        const entry = stats[key];
        return `
          <div class="operator-stat">
            <div class="operator-stat-head">
              <span class="op-badge">${esc(entry.label)}</span>
              <span class="operator-score">${esc(entry.score)}%</span>
            </div>
            <div class="bar"><div class="bar-fill" style="width:${Number(entry.score) || 0}%"></div></div>
            <p class="muted small">${esc(entry.generated)} generated · ${esc(entry.killed)} killed · ${esc(entry.survived)} survived${entry.timeout ? ` · ${esc(entry.timeout)} timeout` : ""}${entry.error ? ` · ${esc(entry.error)} error` : ""}</p>
          </div>`;
      }).join("")
    : `<p class="muted small">No operator statistics.</p>`;
  const select = $("operator-filter");
  const current = select.value;
  const survivorOps = new Map();
  getSurvivors().forEach((m) => survivorOps.set(m.operator, (survivorOps.get(m.operator) || 0) + 1));
  select.innerHTML = `<option value="">All operators</option>` + Array.from(survivorOps.entries())
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([op, count]) => `<option value="${esc(op)}">${esc(op)} (${count})</option>`)
    .join("");
  select.value = current;
}

function renderResult(result) {
  currentResult = result;
  const { summary } = result;
  $("score-value").textContent = `${summary.score}%`;
  const valid = summary.valid ?? summary.total;
  $("score-fraction").textContent = `${summary.killed} / ${valid} ${t("valid-killed")}`;
  $("score-verdict").textContent = summary.verdict;
  const sandbox = result.sandbox?.backend || "local";
  const language = result.settings?.language || result.baseline?.language || "python";
  $("repo-meta").textContent = `${result.repo_url} · baseline passed in ${result.baseline.duration_s}s · total ${result.duration_s}s`;
  const badges = [
    `<span class="meta-badge">language: ${esc(language)}</span>`,
    `<span class="meta-badge">sandbox: ${esc(sandbox)}</span>`,
  ];
  if (result.coverage?.enabled) {
    badges.push(`<span class="meta-badge">coverage: ${esc(result.coverage.covered_lines)} lines</span>`);
  }
  if (result.settings?.llm_enabled) badges.push(`<span class="meta-badge">LLM mutants: on</span>`);
  if (result.incremental?.enabled) badges.push(`<span class="meta-badge">incremental: ${esc(result.incremental.changed_lines)} lines</span>`);
  if (result.settings?.mutation_cache?.hits) {
    badges.push(`<span class="meta-badge">cache: ${esc(result.settings.mutation_cache.hits)}</span>`);
  }
  $("result-badges").innerHTML = badges.join(" ");
  $("exec-summary").textContent = result.executive_summary || "";
  const comparisonEl = $("comparison-box");
  if (result.comparison) {
    const c = result.comparison;
    const sign = c.delta > 0 ? "+" : "";
    comparisonEl.classList.remove("hidden");
    comparisonEl.innerHTML = `<p>${esc(t("comparison"))}: ${esc(c.previous_score)}% → ${esc(c.current_score)}% (${sign}${esc(c.delta)}). ${esc(t("fixed-survivors"))}: ${(c.fixed_survivors || []).length} · ${esc(t("new-survivors"))}: ${(c.new_survivors || []).length}</p>`;
  } else {
    comparisonEl.classList.add("hidden");
    comparisonEl.innerHTML = "";
  }
  const badgeBox = $("badge-box");
  if (badgeBox && currentJobId) {
    const badgeUrl = `${window.location.origin}/api/badge/${currentJobId}.svg`;
    badgeBox.classList.remove("hidden");
    badgeBox.innerHTML = `<p class="muted small">${esc(t("badge"))}</p><p><img src="${esc(badgeUrl)}" alt="Mutante mutation score" /></p><pre class="code">![Mutante mutation score](${esc(badgeUrl)})</pre>`;
  }
  const warnings = result.warnings || [];
  const warningsEl = $("warnings");
  warningsEl.classList.toggle("hidden", warnings.length === 0);
  warningsEl.innerHTML = warnings.map((w) => `<p>⚠ ${esc(w)}</p>`).join("");
  $("stat-total").textContent = summary.total;
  $("stat-killed").textContent = summary.killed;
  $("stat-survived").textContent = summary.survived;
  if ($("stat-timeout")) $("stat-timeout").textContent = summary.timeout ?? 0;
  if ($("stat-error")) $("stat-error").textContent = summary.error ?? 0;

  renderOperatorStats(result);
  renderSurvivors();

  const resolved = result.mutants.filter((m) => m.status !== "survived");
  const iconFor = { killed: "✓", timeout: "⏱", error: "⚠" };
  $("killed-summary").textContent = `${t("killed-summary")} (${resolved.length})`;
  $("killed-list").innerHTML = resolved
    .map(
      (m) => `
      <div class="killed-row">
        <span class="ok" title="${esc(m.status)}">${iconFor[m.status] || "•"}</span>
        <span>${esc(m.id)}</span>
        <span class="where">${esc(m.file)}:${esc(m.line)}</span>
        <span>${esc(m.before.trim())} → ${esc(m.after.trim())} <em class="muted small">(${esc(m.status)}${m.reason ? `: ${esc(m.reason)}` : ""})</em></span>
      </div>`
    )
    .join("");

  progressPanel.classList.add("hidden");
  results.classList.remove("hidden");
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function formatTime(ts) {
  if (!ts) return "";
  try {
    return new Date(ts * 1000).toLocaleString();
  } catch {
    return "";
  }
}
