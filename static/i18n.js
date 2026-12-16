const MUTANTE_I18N = {
  en: {
    "tagline": "Paste a Python or JS repo. See which bugs your tests don't catch.",
    "repo-label": "Public GitHub repository URL",
    "analyze": "Analyze repo",
    "sample": "Try the sample repo",
    "hint": "Python + pytest · JS/TS experimental · shallow clone · isolated copy per mutant",
    "advanced": "Advanced options",
    "max-mutants": "Max mutants",
    "timeout": "Timeout per mutant (s)",
    "coverage": "Focus on covered lines (Python)",
    "synth": "Verify killing tests",
    "error-title": "Could not analyze this repo",
    "eyebrow": "Mutation score",
    "stat-total": "mutants generated",
    "stat-killed": "killed by tests",
    "stat-survived": "survived (bugs missed)",
    "stat-timeout": "timed out",
    "stat-error": "runner errors",
    "operator-title": "Score by operator",
    "survivors-title": "Surviving mutants",
    "survivors-desc": "Each survivor is a change your test suite accepted without failing.",
    "export-md": "Download Markdown",
    "export-json": "Download JSON",
    "export-tests": "Download killing tests",
    "search": "Search",
    "operator-filter": "Operator",
    "all-operators": "All operators",
    "confidence-filter": "Confidence",
    "any-confidence": "Any confidence",
    "confidence-high": "High",
    "confidence-medium": "Medium",
    "sort": "Sort",
    "sort-file": "File / line",
    "sort-operator": "Operator",
    "sort-confidence": "Confidence",
    "pr-title": "Post to GitHub PR",
    "pr-desc": "Preview inline review comments for surviving mutants on changed lines. Token is configured server-side.",
    "pr-button": "Preview PR comment",
    "killed-summary": "Resolved mutants",
    "history-title": "Recent analyses",
    "history-desc": "Stored in SQLite and kept across restarts.",
    "refresh": "Refresh",
    "footer": "Mutante · built for the Fireworks Ultra-fast Buildathon",
    "footer-muted": "Docker sandbox optional · local mode runs in temp copies with timeouts.",
    "exec-summary": "Executive summary",
    "comparison": "Comparison with previous run",
    "badge": "Score badge",
    "valid-killed": "valid mutants killed",
    "copy": "Copied!",
    "language": "Language",
    "verified": "verified",
    "verified-test": "verified test",
    "kills-title": "Test that kills it",
    "copy-test": "Copy test",
    "fixed-survivors": "fixed",
    "new-survivors": "new"
  },
  es: {
    "tagline": "Pega un repositorio Python o JS. Descubre qué errores no detectan tus pruebas.",
    "repo-label": "URL del repositorio público de GitHub",
    "analyze": "Analizar repositorio",
    "sample": "Probar repositorio de ejemplo",
    "hint": "Python + pytest · JS/TS experimental · clon superficial · copia aislada por mutante",
    "advanced": "Opciones avanzadas",
    "max-mutants": "Máximo de mutantes",
    "timeout": "Tiempo límite por mutante (s)",
    "coverage": "Centrarse en líneas cubiertas (Python)",
    "synth": "Verificar pruebas de detección",
    "error-title": "No se pudo analizar este repositorio",
    "eyebrow": "Puntuación de mutación",
    "stat-total": "mutantes generados",
    "stat-killed": "eliminados por pruebas",
    "stat-survived": "supervivientes (errores no detectados)",
    "stat-timeout": "tiempo agotado",
    "stat-error": "errores del ejecutor",
    "operator-title": "Puntuación por operador",
    "survivors-title": "Mutantes supervivientes",
    "survivors-desc": "Cada superviviente es un cambio que tu suite de pruebas aceptó sin fallar.",
    "export-md": "Descargar Markdown",
    "export-json": "Descargar JSON",
    "export-tests": "Descargar pruebas de detección",
    "search": "Buscar",
    "operator-filter": "Operador",
    "all-operators": "Todos los operadores",
    "confidence-filter": "Confianza",
    "any-confidence": "Cualquier confianza",
    "confidence-high": "Alta",
    "confidence-medium": "Media",
    "sort": "Ordenar",
    "sort-file": "Archivo / línea",
    "sort-operator": "Operador",
    "sort-confidence": "Confianza",
    "pr-title": "Publicar en un PR de GitHub",
    "pr-desc": "Previsualiza comentarios en línea para los mutantes supervivientes en líneas cambiadas. El token se configura en el servidor.",
    "pr-button": "Previsualizar comentario del PR",
    "killed-summary": "Mutantes resueltos",
    "history-title": "Análisis recientes",
    "history-desc": "Guardados en SQLite y conservados entre reinicios.",
    "refresh": "Actualizar",
    "footer": "Mutante · creado para el Fireworks Ultra-fast Buildathon",
    "footer-muted": "Sandbox Docker opcional · el modo local ejecuta copias temporales con tiempos límite.",
    "exec-summary": "Resumen ejecutivo",
    "comparison": "Comparación con la ejecución anterior",
    "badge": "Insignia de puntuación",
    "valid-killed": "mutantes válidos eliminados",
    "copy": "¡Copiado!",
    "language": "Idioma",
    "verified": "verificada",
    "verified-test": "prueba verificada",
    "kills-title": "Prueba que lo detecta",
    "copy-test": "Copiar prueba",
    "fixed-survivors": "corregidos",
    "new-survivors": "nuevos"
  }
};

function getLocale() {
  const stored = localStorage.getItem("mutante-locale");
  if (stored === "en" || stored === "es") return stored;
  return navigator.language && navigator.language.startsWith("es") ? "es" : "en";
}

function setLocale(locale) {
  localStorage.setItem("mutante-locale", locale);
  applyI18n();
}

function t(key) {
  const locale = getLocale();
  return MUTANTE_I18N[locale]?.[key] ?? MUTANTE_I18N.en[key] ?? key;
}

function applyI18n(root = document) {
  const locale = getLocale();
  document.documentElement.lang = locale;
  root.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  root.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
    el.setAttribute("placeholder", t(el.dataset.i18nPlaceholder));
  });
  const select = document.getElementById("lang-select");
  if (select) select.value = locale;
}
