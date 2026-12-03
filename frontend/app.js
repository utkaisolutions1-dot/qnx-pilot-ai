/* QNX-Pilot AI — Engineering Studio IDE Frontend Controller */

const state = {
  editor: null,
  templates: [],
  activeFilename: "01_hello_qnx.c",
  activeView: "editorView",
  config: null,
  resolvedModel: null,
  providerModels: {
    gemini: "auto",
    groq: "auto",
    ollama: "auto",
    custom: "",
  },
  lastErrorOutput: "",
  pendingFixedCode: null,
  lastTelemetry: null,
  isBusy: false,
};

const PROVIDER_SHORT_LABELS = {
  none: "Zero-Key",
  gemini: "Gemini",
  groq: "Groq",
  ollama: "Ollama",
  custom: "Custom",
};

const BLANK_QNX_TEMPLATE = `#include <stdio.h>
#include <stdlib.h>

int main(void) {
    printf("Hello from QNX Neutrino 8.0!\\n");
    return EXIT_SUCCESS;
}
`;

function $(id) {
  return document.getElementById(id);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* ---------------- Editor Helpers ---------------- */

function getCode() {
  if (state.editor) return state.editor.getValue();
  return $("codeEditor").value;
}

function setCode(code) {
  if (state.editor) {
    state.editor.setValue(code);
  } else {
    $("codeEditor").value = code;
  }
  updateFlagBadge(code);
}

function setActiveFilename(filename) {
  state.activeFilename = filename;
  $("activeFilename").textContent = filename;
  $("footerFilename").textContent = filename;
}

function updateFlagBadge(code) {
  const flags = ["qcc -Vgcc_ntox86_64"];
  if (/^\s*#\s*include\s*<sys\/slog2\.h>/m.test(code)) {
    flags.push("-lslog2");
  }
  if (/^\s*#\s*include\s*<math\.h>/m.test(code)) {
    flags.push("-lm");
  }
  $("compilerFlagsBadge").textContent = flags.join(" ");
}

function initEditor() {
  const textarea = $("codeEditor");
  if (typeof window.CodeMirror !== "undefined") {
    state.editor = window.CodeMirror.fromTextArea(textarea, {
      mode: "text/x-csrc",
      theme: "material-darker",
      lineNumbers: true,
      indentUnit: 4,
      tabSize: 4,
      indentWithTabs: false,
      matchBrackets: true,
      extraKeys: {
        "Ctrl-Enter": () => handleCompileAndRun(),
        "Cmd-Enter": () => handleCompileAndRun(),
      },
    });
    state.editor.on("change", () => updateFlagBadge(getCode()));
  } else {
    textarea.addEventListener("input", () => updateFlagBadge(getCode()));
  }
}

function sanitizeUiError(err) {
  let msg = typeof err === "string" ? err : (err && err.message ? err.message : "Unexpected AI service error.");
  msg = String(msg).trim();
  if (!msg) return "AI request could not be completed. Please try again.";

  // Strip raw JSON payloads or Python/JS stack traces
  if (msg.startsWith("{") || msg.startsWith("[")) {
    try {
      const parsed = JSON.parse(msg);
      const inner =
        (parsed && parsed.error && parsed.error.message) ||
        (parsed && parsed.detail) ||
        (parsed && parsed.message);
      if (inner) msg = String(inner).trim();
    } catch {
      return "Cloud AI service is temporarily unavailable. Please retry or switch provider in Settings.";
    }
  }
  if (/Traceback \(most recent call last\)|<html|<!DOCTYPE/i.test(msg)) {
    return "Cloud AI service returned an unexpected response. Please retry or check Settings.";
  }
  const firstLine = msg.split("\n")[0].trim();
  return firstLine.length > 220 ? `${firstLine.slice(0, 217)}...` : firstLine;
}

async function apiJson(url, options = {}) {
  const { timeoutMs = 60000, headers = {}, ...fetchOpts } = options;
  const controller = new AbortController();
  const timerId = setTimeout(() => controller.abort(), timeoutMs);

  let resp;
  try {
    resp = await fetch(url, {
      ...fetchOpts,
      headers: { "Content-Type": "application/json", ...headers },
      signal: controller.signal,
    });
  } catch (err) {
    if (err && err.name === "AbortError") {
      throw new Error(`Request timed out after ${Math.round(timeoutMs / 1000)}s. Check your AI provider or network connection.`);
    }
    throw new Error(err && err.message ? err.message : "Network request failed.");
  } finally {
    clearTimeout(timerId);
  }

  const rawText = await resp.text();
  let data = {};
  if (rawText) {
    try {
      data = JSON.parse(rawText);
    } catch {
      data = { detail: rawText.slice(0, 300) };
    }
  }
  if (!resp.ok) {
    throw new Error(data.detail || `Request failed (HTTP ${resp.status})`);
  }
  return data;
}

/* ---------------- Visual State: Ambient Glow, Build Pill & Pipeline ---------------- */

function setAmbientState(mode) {
  const panel = $("centerPanel");
  panel.classList.remove("ambient-idle", "ambient-running", "ambient-error");
  panel.classList.add(`ambient-${mode}`);
}

function setBuildStatusPill(mode, label) {
  const pill = $("buildStatusPill");
  pill.className = `build-status-pill status-${mode}`;
  pill.textContent = label;
}

function setFixHighlight(hasError) {
  $("btnAiFix").classList.toggle("highlight-error", Boolean(hasError));
}

function setPipelineStep(stepId, textId, statusClass, text) {
  const el = $(stepId);
  el.classList.remove("pipe-active", "pipe-done", "pipe-error");
  if (statusClass) el.classList.add(statusClass);
  $(textId).textContent = text;
}

function resetPipeline() {
  setPipelineStep("pipeCompile", "pipeCompileText", "", "Compile (qcc)");
  setPipelineStep("pipeUpload", "pipeUploadText", "", "Upload (SFTP)");
  setPipelineStep("pipeExecute", "pipeExecuteText", "", "Execute (QEMU)");
}

function ensureRightPanelVisible() {
  const ws = $("studioWorkspace");
  if (ws.classList.contains("right-collapsed")) {
    ws.classList.remove("right-collapsed");
    $("btnToggleRightPanel").classList.add("active");
    if (state.editor) {
      setTimeout(() => state.editor.refresh(), 20);
    }
  }
}

/* ---------------- Filter Views & Dock Navigation ---------------- */

function switchCenterView(viewId) {
  state.activeView = viewId;
  document.querySelectorAll(".filter-pill").forEach((pill) => {
    const active = pill.dataset.view === viewId;
    pill.classList.toggle("active", active);
    pill.setAttribute("aria-selected", active ? "true" : "false");
  });
  document.querySelectorAll(".center-view").forEach((view) => {
    view.classList.toggle("active", view.id === viewId);
  });
  $("btnToggleTemplatesDrawer").classList.toggle("active", viewId === "templatesView");

  if (viewId === "editorView" && state.editor) {
    setTimeout(() => state.editor.refresh(), 10);
  }
  if ((viewId === "telemetryView" || viewId === "slogView") && !state.lastTelemetry) {
    refreshTelemetry();
  }
}

function highlightActiveTemplate(filename) {
  document.querySelectorAll(".dock-tile").forEach((tile) => {
    tile.classList.toggle("active", tile.dataset.filename === filename);
  });
  document.querySelectorAll(".studio-template-card").forEach((card) => {
    card.classList.toggle("active", card.dataset.filename === filename);
  });
}

function openTemplate(tpl) {
  setActiveFilename(tpl.filename);
  setCode(tpl.code);
  highlightActiveTemplate(tpl.filename);
  setFixHighlight(false);
  setAmbientState("idle");
  setBuildStatusPill("ready", "Ready");
  resetPipeline();
  switchCenterView("editorView");
}

function createBlankCFile() {
  setActiveFilename("untitled_qnx.c");
  setCode(BLANK_QNX_TEMPLATE);
  highlightActiveTemplate("");
  setFixHighlight(false);
  setAmbientState("idle");
  setBuildStatusPill("ready", "Ready");
  resetPipeline();
  switchCenterView("editorView");
  if (state.editor) state.editor.focus();
}

/* ---------------- Connection Status ---------------- */

function setConnectionUI(mode, text, title = "") {
  const btn = $("btnConnectionPill");
  btn.className = `conn-pill conn-${mode}`;
  $("connectionText").textContent = text;
  if (title) btn.title = title;
}

async function checkConnection() {
  setConnectionUI("checking", "Checking SSH...", "Testing SSH connection to QNX 8.0...");
  $("btnConnectionPill").disabled = true;
  try {
    const res = await apiJson("/api/qnx/status");
    const port = res.port || (state.config && state.config.ssh_port) || 2222;
    const host = res.host || (state.config && state.config.ssh_host) || "127.0.0.1";
    $("footerSshStatus").textContent = `SSH: ${host}:${port} · QNX 8.0`;

    if (res.connected) {
      setConnectionUI(
        "connected",
        `Connected · QEMU :${port}`,
        `${res.uname}\nLatency: ${res.latency_ms}ms | Ciphers: ${res.ciphers.join(", ")} | MACs: ${res.macs.join(", ")}`
      );
    } else {
      setConnectionUI(
        "disconnected",
        "Disconnected",
        `${res.error || "Unable to connect to QNX 8.0 over SSH"}\nClick to retry connection.`
      );
    }
  } catch (err) {
    setConnectionUI("disconnected", "Disconnected", err.message);
  } finally {
    $("btnConnectionPill").disabled = false;
  }
}

/* ---------------- Templates ---------------- */

async function loadTemplates() {
  const dockContainer = $("dockTemplateTiles");
  const gridContainer = $("templateCardsGrid");
  try {
    const data = await apiJson("/api/templates");
    state.templates = data.templates || [];
    dockContainer.innerHTML = "";
    gridContainer.innerHTML = "";

    state.templates.forEach((tpl, idx) => {
      const numMatch = tpl.filename.match(/^(\d{2})/);
      const numLabel = numMatch ? numMatch[1] : String(idx + 1).padStart(2, "0");

      // 1. Left Dock Square Tile
      const tile = document.createElement("button");
      tile.type = "button";
      tile.className = "dock-tile" + (idx === 0 ? " active" : "");
      tile.dataset.filename = tpl.filename;
      tile.title = `${tpl.title}\n${tpl.description}`;
      tile.setAttribute("aria-label", tpl.title);
      tile.textContent = numLabel;
      tile.addEventListener("click", () => openTemplate(tpl));
      dockContainer.appendChild(tile);

      // 2. Center Overview Template Card
      const card = document.createElement("button");
      card.type = "button";
      card.className = "studio-template-card" + (idx === 0 ? " active" : "");
      card.dataset.filename = tpl.filename;
      card.innerHTML = `
        <div class="stc-top">
          <span class="stc-index">${escapeHtml(numLabel)}</span>
          <span class="stc-badge">${escapeHtml(tpl.badge)}</span>
        </div>
        <div class="stc-title">${escapeHtml(tpl.title)}</div>
        <div class="stc-desc">${escapeHtml(tpl.description)}</div>
        <div class="stc-file">${escapeHtml(tpl.filename)}</div>
      `;
      card.addEventListener("click", () => openTemplate(tpl));
      gridContainer.appendChild(card);
    });

    if (state.templates.length > 0) {
      const first = state.templates[0];
      setActiveFilename(first.filename);
      setCode(first.code);
      highlightActiveTemplate(first.filename);
    }
  } catch (err) {
    gridContainer.innerHTML = `<div class="empty-state">Failed to load templates: ${escapeHtml(err.message)}</div>`;
  }
}

/* ---------------- Compile & Run ---------------- */

function setBuildButtonsDisabled(disabled) {
  state.isBusy = disabled;
  $("btnCompileOnly").disabled = disabled;
  $("btnCompileRun").disabled = disabled;
}

async function handleCompileOnly() {
  if (state.isBusy) return;
  ensureRightPanelVisible();
  setBuildButtonsDisabled(true);
  $("aiFixPanel").classList.add("hidden");

  setAmbientState("running");
  setBuildStatusPill("building", "Building...");
  $("metricStatus").textContent = "Compiling";
  $("metricStatus").className = "m-val m-run";
  $("metricCompileMs").textContent = "—";
  $("metricRunMs").textContent = "—";
  $("metricExitCode").textContent = "—";
  $("buildDiagnostics").textContent = "Running qcc -Vgcc_ntox86_64 ...";
  $("buildDiagnostics").classList.remove("terminal-error");

  resetPipeline();
  setPipelineStep("pipeCompile", "pipeCompileText", "pipe-active", "Compile (qcc)...");

  try {
    const res = await apiJson("/api/qnx/compile", {
      method: "POST",
      body: JSON.stringify({
        code: getCode(),
        program_name: state.activeFilename,
      }),
    });

    const compileMs = res.compile_time_ms != null ? `${res.compile_time_ms}ms` : "—";
    $("metricCompileMs").textContent = compileMs;

    const diagLines = [`$ ${res.command}`];
    if (res.stdout) diagLines.push(res.stdout);
    if (res.stderr) diagLines.push(res.stderr);

    if (res.success) {
      setAmbientState("idle");
      setBuildStatusPill("passed", "Build Passed");
      $("metricStatus").textContent = "Compiled";
      $("metricStatus").className = "m-val m-ok";
      diagLines.push(`\n[OK] Binary built: ${res.binary_path}`);
      $("buildDiagnostics").textContent = diagLines.join("\n");
      setPipelineStep("pipeCompile", "pipeCompileText", "pipe-done", `Compile (${compileMs})`);
      state.lastErrorOutput = "";
      setFixHighlight(false);
    } else {
      setAmbientState("error");
      setBuildStatusPill("failed", "Build Failed");
      $("metricStatus").textContent = "Compile Err";
      $("metricStatus").className = "m-val m-err";
      $("buildDiagnostics").textContent = diagLines.join("\n");
      $("buildDiagnostics").classList.add("terminal-error");
      setPipelineStep("pipeCompile", "pipeCompileText", "pipe-error", `Compile Failed (${compileMs})`);
      state.lastErrorOutput = res.stderr || res.stdout || "Compilation failed.";
      setFixHighlight(true);
    }
  } catch (err) {
    setAmbientState("error");
    setBuildStatusPill("failed", "Build Failed");
    $("metricStatus").textContent = "Error";
    $("metricStatus").className = "m-val m-err";
    $("buildDiagnostics").textContent = err.message;
    $("buildDiagnostics").classList.add("terminal-error");
    setPipelineStep("pipeCompile", "pipeCompileText", "pipe-error", "Compile Error");
    state.lastErrorOutput = err.message;
    setFixHighlight(true);
  } finally {
    setBuildButtonsDisabled(false);
  }
}

async function handleCompileAndRun() {
  if (state.isBusy) return;
  ensureRightPanelVisible();
  setBuildButtonsDisabled(true);
  $("aiFixPanel").classList.add("hidden");

  setAmbientState("running");
  setBuildStatusPill("building", "Building...");
  $("metricStatus").textContent = "Running";
  $("metricStatus").className = "m-val m-run";
  $("metricCompileMs").textContent = "—";
  $("metricRunMs").textContent = "—";
  $("metricExitCode").textContent = "—";
  $("programStdout").textContent = "Compiling with qcc, uploading via SFTP, and executing on QNX 8.0...";
  $("buildDiagnostics").textContent = "Waiting for qcc output...";
  $("buildDiagnostics").classList.remove("terminal-error");

  resetPipeline();
  setPipelineStep("pipeCompile", "pipeCompileText", "pipe-active", "Compile (qcc)...");
  setPipelineStep("pipeUpload", "pipeUploadText", "pipe-active", "Upload (SFTP)");
  setPipelineStep("pipeExecute", "pipeExecuteText", "pipe-active", "Execute (QEMU)");

  try {
    const res = await apiJson("/api/qnx/run", {
      method: "POST",
      body: JSON.stringify({
        code: getCode(),
        program_name: state.activeFilename,
      }),
    });

    const comp = res.compile || {};
    const run = res.run || null;
    const compileMs = comp.compile_time_ms != null ? `${comp.compile_time_ms}ms` : "—";
    $("metricCompileMs").textContent = compileMs;

    const diagLines = [`$ ${comp.command || "qcc"}`];
    if (comp.stdout) diagLines.push(comp.stdout);
    if (comp.stderr) diagLines.push(comp.stderr);

    if (!comp.success) {
      setAmbientState("error");
      setBuildStatusPill("failed", "Build Failed");
      $("metricStatus").textContent = "Compile Err";
      $("metricStatus").className = "m-val m-err";
      $("programStdout").textContent = "Compilation failed. Inspect Build Diagnostics below or click 'AI Explain & Fix'.";
      $("buildDiagnostics").textContent = diagLines.join("\n");
      $("buildDiagnostics").classList.add("terminal-error");

      setPipelineStep("pipeCompile", "pipeCompileText", "pipe-error", `Compile Failed (${compileMs})`);
      setPipelineStep("pipeUpload", "pipeUploadText", "", "Upload (SFTP)");
      setPipelineStep("pipeExecute", "pipeExecuteText", "", "Execute (QEMU)");

      state.lastErrorOutput = comp.stderr || comp.stdout || "Compilation failed.";
      setFixHighlight(true);
      return;
    }

    setPipelineStep("pipeCompile", "pipeCompileText", "pipe-done", `Compile (${compileMs})`);

    const runMs = run && run.exec_time_ms != null ? `${run.exec_time_ms}ms` : "—";
    $("metricRunMs").textContent = runMs;
    $("metricExitCode").textContent = run && run.exit_code != null ? String(run.exit_code) : "—";

    if (run && run.stderr) {
      diagLines.push("\n--- QNX Runtime stderr ---");
      diagLines.push(run.stderr);
    }
    $("buildDiagnostics").textContent = diagLines.join("\n");

    const isSshUploadError =
      run && typeof run.stderr === "string" && run.stderr.startsWith("SSH/SFTP deploy error:");

    if (run && run.success) {
      setAmbientState("idle");
      setBuildStatusPill("passed", "Build Passed");
      $("metricStatus").textContent = "Success";
      $("metricStatus").className = "m-val m-ok";
      $("programStdout").textContent = run.stdout || "(Program exited cleanly with no stdout)";
      setPipelineStep("pipeUpload", "pipeUploadText", "pipe-done", "Upload (SFTP)");
      setPipelineStep("pipeExecute", "pipeExecuteText", "pipe-done", `Execute (${runMs})`);
      state.lastErrorOutput = "";
      setFixHighlight(false);
    } else if (isSshUploadError) {
      setAmbientState("error");
      setBuildStatusPill("failed", "Build Failed");
      $("metricStatus").textContent = "SSH Error";
      $("metricStatus").className = "m-val m-err";
      $("programStdout").textContent = "Compiled cleanly, but SSH/SFTP deployment to QNX 8.0 failed.";
      $("buildDiagnostics").classList.add("terminal-error");
      setPipelineStep("pipeUpload", "pipeUploadText", "pipe-error", "Upload Failed");
      setPipelineStep("pipeExecute", "pipeExecuteText", "", "Execute (QEMU)");
      state.lastErrorOutput = run.stderr;
      setFixHighlight(true);
    } else {
      setAmbientState("error");
      setBuildStatusPill("failed", "Build Failed");
      $("metricStatus").textContent = run && run.timed_out ? "Timed Out" : "Runtime Err";
      $("metricStatus").className = "m-val m-err";
      $("programStdout").textContent = (run && run.stdout) || "(No stdout produced)";
      $("buildDiagnostics").classList.add("terminal-error");
      setPipelineStep("pipeUpload", "pipeUploadText", "pipe-done", "Upload (SFTP)");
      setPipelineStep(
        "pipeExecute",
        "pipeExecuteText",
        "pipe-error",
        run && run.timed_out ? `Timed Out (${runMs})` : `Exit ${run ? run.exit_code : -1} (${runMs})`
      );
      state.lastErrorOutput = (run && run.stderr) || `Program exited with code ${run ? run.exit_code : -1}`;
      setFixHighlight(true);
    }
  } catch (err) {
    setAmbientState("error");
    setBuildStatusPill("failed", "Build Failed");
    $("metricStatus").textContent = "Error";
    $("metricStatus").className = "m-val m-err";
    $("programStdout").textContent = `Request failed: ${err.message}`;
    setPipelineStep("pipeCompile", "pipeCompileText", "pipe-error", "Pipeline Error");
    setPipelineStep("pipeUpload", "pipeUploadText", "", "Upload (SFTP)");
    setPipelineStep("pipeExecute", "pipeExecuteText", "", "Execute (QEMU)");
    state.lastErrorOutput = err.message;
    setFixHighlight(true);
  } finally {
    setBuildButtonsDisabled(false);
  }
}

/* ---------------- Microkernel Telemetry (Synced across Right Panel & Expanded Views) ---------------- */

function renderThreadRows(threads) {
  if (!threads || threads.length === 0) {
    return `<tr><td colspan="5" class="muted-cell">No thread entries returned.</td></tr>`;
  }
  return threads
    .map((t) => {
      const prioCls = t.priority_num >= 20 ? "prio-high" : "";
      const stateCls = t.state === "RUNNING" || t.state === "READY" ? "state-running" : "";
      return `
        <tr>
          <td>${escapeHtml(t.pid)}</td>
          <td>${escapeHtml(t.tid)}</td>
          <td>${escapeHtml(t.name)}</td>
          <td class="${prioCls}">${escapeHtml(t.priority)}</td>
          <td class="${stateCls}">${escapeHtml(t.state)}</td>
        </tr>
      `;
    })
    .join("");
}

function setTelemetryRefreshDisabled(disabled) {
  $("btnRefreshTelemetry").disabled = disabled;
  $("btnRefreshTelemetryMain").disabled = disabled;
  $("btnRefreshSlogMain").disabled = disabled;
}

async function refreshTelemetry() {
  setTelemetryRefreshDisabled(true);
  const loadingRow = `<tr><td colspan="5" class="muted-cell">Querying pidin &amp; slog2info over SSH...</td></tr>`;
  $("threadsTableBody").innerHTML = loadingRow;
  $("threadsTableBodyMain").innerHTML = loadingRow;

  try {
    const data = await apiJson("/api/qnx/telemetry");
    state.lastTelemetry = data;

    if (!data.success) {
      const errMsg = data.error || "Telemetry unavailable";
      ["kpiMemory", "kpiMemoryMain"].forEach((id) => ($(id).textContent = "Offline"));
      ["kpiProcs", "kpiProcsMain", "kpiThreads", "kpiThreadsMain", "kpiCpus", "kpiCpusMain"].forEach(
        (id) => ($(id).textContent = "—")
      );
      const errRow = `<tr><td colspan="5" class="muted-cell">${escapeHtml(errMsg)}</td></tr>`;
      $("threadsTableBody").innerHTML = errRow;
      $("threadsTableBodyMain").innerHTML = errRow;
      $("slog2Output").textContent = errMsg;
      $("slog2OutputMain").textContent = errMsg;
      return;
    }

    const s = data.summary || {};
    const memText = `${s.free_memory || "N/A"} / ${s.total_memory || "N/A"}`;
    const procsText = String(s.process_count ?? "—");
    const threadsText = String(s.thread_count ?? "—");
    const cpusText = String(s.cpu_count || "—");

    $("kpiMemory").textContent = memText;
    $("kpiMemoryMain").textContent = memText;
    $("kpiProcs").textContent = procsText;
    $("kpiProcsMain").textContent = procsText;
    $("kpiThreads").textContent = threadsText;
    $("kpiThreadsMain").textContent = threadsText;
    $("kpiCpus").textContent = cpusText;
    $("kpiCpusMain").textContent = cpusText;

    const allThreads = data.threads || [];
    $("threadsTableBody").innerHTML = renderThreadRows(allThreads.slice(0, 20));
    $("threadsTableBodyMain").innerHTML = renderThreadRows(allThreads);

    const logs = data.slog2_lines || [];
    const logsText = logs.length > 0 ? logs.join("\n") : "(No slog2info entries found)";
    $("slog2Output").textContent = logsText;
    $("slog2OutputMain").textContent = logsText;
  } catch (err) {
    const errRow = `<tr><td colspan="5" class="muted-cell">${escapeHtml(err.message)}</td></tr>`;
    $("threadsTableBody").innerHTML = errRow;
    $("threadsTableBodyMain").innerHTML = errRow;
  } finally {
    setTelemetryRefreshDisabled(false);
  }
}

/* ---------------- AI Copilot Actions ---------------- */

async function handleAiGenerate(event) {
  if (event) event.preventDefault();
  const prompt = $("aiPromptInput").value.trim();
  if (!prompt) {
    $("aiPromptInput").focus();
    return;
  }

  $("btnAiGenerate").disabled = true;
  $("aiGenerateBanner").classList.remove("hidden");
  $("aiGenerateNote").textContent = "Generating QNX 8.0 C code grounded in qnx_rules.md...";

  try {
    const res = await apiJson("/api/ai/generate", {
      method: "POST",
      timeoutMs: 55000,
      body: JSON.stringify({ prompt }),
    });
    if (res.code) {
      setActiveFilename("ai_generated_qnx.c");
      setCode(res.code);
      highlightActiveTemplate("");
      setFixHighlight(false);
      setAmbientState("idle");
      setBuildStatusPill("ready", "Ready");
      resetPipeline();
      switchCenterView("editorView");
    }
    if (res.resolved_model) {
      state.resolvedModel = res.resolved_model;
      updateProviderBadge(res.provider || (state.config && state.config.ai_provider) || "none", res.resolved_model);
    }
    $("aiGenerateNote").textContent = res.explanation || "Generated QNX 8.0 C source code.";
  } catch (err) {
    const activeProv = (state.config && state.config.ai_provider) || "none";
    if (getConfiguredModelForProvider(activeProv).toLowerCase() === "auto") {
      state.resolvedModel = null;
      updateProviderBadge(activeProv, null);
    }
    $("aiGenerateNote").textContent = sanitizeUiError(err);
  } finally {
    $("btnAiGenerate").disabled = false;
  }
}

async function handleAiFix() {
  ensureRightPanelVisible();
  const fixBtn = $("btnAiFix");
  const fixBtnLabel = fixBtn.querySelector("span");
  const panel = $("aiFixPanel");
  const body = $("aiFixExplanation");
  const applyBtn = $("btnApplyFix");

  fixBtn.disabled = true;
  if (fixBtnLabel) fixBtnLabel.textContent = "Analyzing...";

  panel.classList.remove("hidden");
  applyBtn.classList.add("hidden");
  applyBtn.classList.remove("ready-highlight");
  body.classList.remove("is-error");
  body.textContent = "Analyzing QNX 8.0 code and diagnostics...";
  state.pendingFixedCode = null;
  panel.scrollIntoView({ behavior: "smooth", block: "nearest" });

  try {
    const res = await apiJson("/api/ai/fix", {
      method: "POST",
      timeoutMs: 45000,
      body: JSON.stringify({
        code: getCode(),
        error_output:
          state.lastErrorOutput ||
          "No explicit compiler error recorded; review code for QNX 8.0 portability and safety.",
      }),
    });

    if (res.resolved_model) {
      state.resolvedModel = res.resolved_model;
      updateProviderBadge(res.provider || (state.config && state.config.ai_provider) || "none", res.resolved_model);
    }

    const explanationText = (res.explanation || "").trim();
    if (res.fixed_code && res.fixed_code.trim()) {
      state.pendingFixedCode = res.fixed_code;
      body.textContent =
        explanationText ||
        "Identified the issue and generated a fixed QNX 8.0 C file. Click 'Apply Fixed Code' to update the editor.";
      applyBtn.classList.remove("hidden");
      applyBtn.classList.add("ready-highlight");
    } else {
      body.textContent =
        explanationText || "Analysis complete. No code modifications were returned.";
    }
  } catch (err) {
    const activeProv = (state.config && state.config.ai_provider) || "none";
    if (getConfiguredModelForProvider(activeProv).toLowerCase() === "auto") {
      state.resolvedModel = null;
      updateProviderBadge(activeProv, null);
    }
    body.classList.add("is-error");
    body.textContent = sanitizeUiError(err);
  } finally {
    fixBtn.disabled = false;
    if (fixBtnLabel) fixBtnLabel.textContent = "AI Explain & Fix";
  }
}

async function handleAnalyzeTelemetry() {
  if (!state.lastTelemetry || !state.lastTelemetry.success) {
    await refreshTelemetry();
  }
  if (!state.lastTelemetry || !state.lastTelemetry.success) {
    return;
  }

  $("btnAnalyzeTelemetry").disabled = true;
  $("btnAnalyzeTelemetryMain").disabled = true;
  $("btnAnalyzeSlogMain").disabled = true;

  const panels = [
    ["telemetryAiPanel", "telemetryAiBody"],
    ["telemetryAiPanelMain", "telemetryAiBodyMain"],
    ["slogAiPanelMain", "slogAiBodyMain"],
  ];
  panels.forEach(([pId, bId]) => {
    $(pId).classList.remove("hidden");
    $(bId).textContent = "Analyzing pidin & slog2info telemetry...";
  });

  try {
    const res = await apiJson("/api/ai/analyze-telemetry", {
      method: "POST",
      timeoutMs: 55000,
      body: JSON.stringify({ telemetry: state.lastTelemetry }),
    });
    if (res.resolved_model) {
      state.resolvedModel = res.resolved_model;
      updateProviderBadge(res.provider || (state.config && state.config.ai_provider) || "none", res.resolved_model);
    }
    const text = res.analysis || "Analysis complete.";
    panels.forEach(([, bId]) => ($(bId).textContent = text));
  } catch (err) {
    const errText = sanitizeUiError(err);
    panels.forEach(([, bId]) => ($(bId).textContent = errText));
  } finally {
    $("btnAnalyzeTelemetry").disabled = false;
    $("btnAnalyzeTelemetryMain").disabled = false;
    $("btnAnalyzeSlogMain").disabled = false;
  }
}

/* ---------------- File Download & Output Clear ---------------- */

function downloadCurrentFile() {
  const code = getCode();
  const filename = state.activeFilename || "qnx_pilot_app.c";
  const blob = new Blob([code], { type: "text/x-csrc;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

function clearOutputConsole() {
  $("programStdout").textContent = "";
  $("buildDiagnostics").textContent = "";
  $("buildDiagnostics").classList.remove("terminal-error");
  $("aiFixPanel").classList.add("hidden");
  $("metricStatus").textContent = "Ready";
  $("metricStatus").className = "m-val";
  $("metricCompileMs").textContent = "—";
  $("metricRunMs").textContent = "—";
  $("metricExitCode").textContent = "—";
  setBuildStatusPill("ready", "Ready");
  setAmbientState("idle");
  setFixHighlight(false);
  resetPipeline();
  state.lastErrorOutput = "";
}

/* ---------------- Settings Modal ---------------- */

function getConfiguredModelForProvider(provider) {
  if (provider === "custom") {
    return (state.providerModels.custom || "").trim();
  }
  return (state.providerModels[provider] || "auto").trim() || "auto";
}

function syncModelControlsForProvider(provider) {
  const showModels = provider !== "none" && provider !== "custom";
  $("modelConfigGroup").classList.toggle("hidden", !showModels);
  $("liveModelsBox").classList.add("hidden");
  if (!showModels) return;

  const modelVal = getConfiguredModelForProvider(provider);
  const isAuto = !modelVal || modelVal.toLowerCase() === "auto";
  $("cfgModelMode").value = isAuto ? "auto" : "custom";
  $("cfgCustomModel").value = isAuto ? "" : modelVal;
  $("customModelWrap").classList.toggle("hidden", isAuto);
}

function toggleProviderFields(provider) {
  $("cfgAiProvider").value = provider;
  document.querySelectorAll(".provider-tab").forEach((tab) => {
    const active = tab.dataset.provider === provider;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", active ? "true" : "false");
  });
  $("providerFieldsNone").classList.toggle("hidden", provider !== "none");
  $("providerFieldsGemini").classList.toggle("hidden", provider !== "gemini");
  $("providerFieldsGroq").classList.toggle("hidden", provider !== "groq");
  $("providerFieldsOllama").classList.toggle("hidden", provider !== "ollama");
  $("providerFieldsCustom").classList.toggle("hidden", provider !== "custom");
  syncModelControlsForProvider(provider);
}

function updateProviderBadge(provider, resolvedModel = null) {
  const p = (provider || "none").toLowerCase();
  const shortProv = PROVIDER_SHORT_LABELS[p] || p;

  if (resolvedModel === "local-fallback") {
    $("aiProviderShort").textContent = "Local Fallback";
    $("aiRulesTag").title =
      "Grounded in backend/qnx_rules.md — Cloud models temporarily saturated; resolved via Local Fallback Engine";
    return;
  }

  if (p === "none") {
    $("aiProviderShort").textContent = "Zero-Key";
    $("aiRulesTag").title =
      "Grounded in backend/qnx_rules.md — Active mode: Zero-Key Local QNX Rules";
    return;
  }

  const effectiveModel =
    resolvedModel && resolvedModel !== "zero-key-local" ? resolvedModel : null;
  if (effectiveModel) {
    $("aiProviderShort").textContent = effectiveModel;
    $("aiRulesTag").title =
      `Grounded in backend/qnx_rules.md — Provider: ${shortProv} · Resolved Model: ${effectiveModel}`;
    return;
  }

  const configured = getConfiguredModelForProvider(p);
  if (p === "custom") {
    $("aiProviderShort").textContent = configured || "Custom";
    $("aiRulesTag").title =
      `Grounded in backend/qnx_rules.md — Provider: Custom (OpenAI-Compatible) · Model: ${configured || "Not set"}`;
    return;
  }

  if (configured && configured.toLowerCase() !== "auto") {
    $("aiProviderShort").textContent = configured;
    $("aiRulesTag").title =
      `Grounded in backend/qnx_rules.md — Provider: ${shortProv} · Custom Model: ${configured}`;
  } else {
    $("aiProviderShort").textContent = `${shortProv} · Auto`;
    $("aiRulesTag").title =
      `Grounded in backend/qnx_rules.md — Provider: ${shortProv} · Auto (Best Available Free Model)`;
  }
}

async function fetchLiveModels() {
  const provider = $("cfgAiProvider").value;
  if (provider === "none") return;

  const btn = $("btnFetchModels");
  const box = $("liveModelsBox");
  const statusEl = $("liveModelsStatus");
  const listEl = $("liveModelsList");

  btn.disabled = true;
  box.classList.remove("hidden");
  statusEl.textContent = `Fetching live ${PROVIDER_SHORT_LABELS[provider] || provider} models...`;
  listEl.innerHTML = `<div class="muted-cell">Querying provider API...</div>`;

  const headers = {};
  if (provider === "gemini") {
    const k = $("cfgGeminiKey").value.trim();
    if (k) headers["X-AI-Api-Key"] = k;
  } else if (provider === "groq") {
    const k = $("cfgGroqKey").value.trim();
    if (k) headers["X-AI-Api-Key"] = k;
  } else if (provider === "ollama") {
    const u = $("cfgOllamaUrl").value.trim();
    if (u) headers["X-Ollama-Url"] = u;
  }

  try {
    const data = await apiJson(`/api/ai/models?provider=${encodeURIComponent(provider)}`, {
      headers,
    });
    const models = data.models || [];
    if (models.length === 0) {
      statusEl.textContent = "0 eligible models found";
      listEl.innerHTML = `<div class="muted-cell">No eligible chat/code models returned.</div>`;
      return;
    }

    statusEl.textContent = `${models.length} live models (ranked for Auto)`;
    listEl.innerHTML = "";
    const currentSelected =
      $("cfgModelMode").value === "custom" ? $("cfgCustomModel").value.trim() : "";

    models.forEach((m, idx) => {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "live-model-item" + (m.id === currentSelected ? " selected" : "");
      item.innerHTML = `
        <span>${escapeHtml(m.id)}</span>
        <span class="live-model-rank">${idx === 0 ? "#1 Auto Pick" : `#${idx + 1}`}</span>
      `;
      item.addEventListener("click", () => {
        $("cfgModelMode").value = "custom";
        $("customModelWrap").classList.remove("hidden");
        $("cfgCustomModel").value = m.id;
        state.providerModels[provider] = m.id;
        listEl.querySelectorAll(".live-model-item").forEach((el) => el.classList.remove("selected"));
        item.classList.add("selected");
      });
      listEl.appendChild(item);
    });
  } catch (err) {
    statusEl.textContent = "Discovery error";
    listEl.innerHTML = `<div class="muted-cell">${escapeHtml(err.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

async function loadConfig() {
  try {
    const cfg = await apiJson("/api/config");
    state.config = cfg;
    state.providerModels.gemini = cfg.gemini_model || "auto";
    state.providerModels.groq = cfg.groq_model || "auto";
    state.providerModels.ollama = cfg.ollama_model || "auto";
    state.providerModels.custom = cfg.custom_model || "";
    state.resolvedModel = cfg.resolved_model || null;

    $("cfgSshHost").value = cfg.ssh_host || "127.0.0.1";
    $("cfgSshPort").value = cfg.ssh_port || 2222;
    $("cfgSshUser").value = cfg.ssh_user || "root";
    $("cfgSshPass").value = cfg.ssh_password || "root";
    $("cfgQnxSdpDir").value = cfg.qnx_sdp_dir || "";

    $("cfgAiProvider").value = cfg.ai_provider || "none";
    $("cfgGeminiKey").value = cfg.gemini_api_key || "";
    $("cfgGroqKey").value = cfg.groq_api_key || "";
    $("cfgOllamaUrl").value = cfg.ollama_url || "http://localhost:11434";
    $("cfgCustomBaseUrl").value = cfg.custom_base_url || "";
    $("cfgCustomApiKey").value = cfg.custom_api_key || "";
    $("cfgCustomModelId").value = cfg.custom_model || "";

    toggleProviderFields(cfg.ai_provider || "none");
    updateProviderBadge(cfg.ai_provider || "none", state.resolvedModel);
    $("footerSshStatus").textContent = `SSH: ${cfg.ssh_host || "127.0.0.1"}:${cfg.ssh_port || 2222} · QNX 8.0`;
  } catch (err) {
    console.error("Failed to load config:", err);
  }
}

function openSettingsModal() {
  loadConfig();
  $("settingsModal").classList.remove("hidden");
}

function closeSettingsModal() {
  $("settingsModal").classList.add("hidden");
}

async function saveSettings() {
  $("btnSaveSettings").disabled = true;
  try {
    const provider = $("cfgAiProvider").value;
    if (provider !== "none" && provider !== "custom") {
      const mode = $("cfgModelMode").value;
      const customVal = $("cfgCustomModel").value.trim();
      state.providerModels[provider] = mode === "custom" && customVal ? customVal : "auto";
    }
    const customModelId = $("cfgCustomModelId").value.trim();
    state.providerModels.custom = customModelId;

    const payload = {
      ssh_host: $("cfgSshHost").value.trim() || "127.0.0.1",
      ssh_port: parseInt($("cfgSshPort").value, 10) || 2222,
      ssh_user: $("cfgSshUser").value.trim() || "root",
      ssh_password: $("cfgSshPass").value,
      qnx_sdp_dir: $("cfgQnxSdpDir").value.trim(),
      ai_provider: provider,
      gemini_api_key: $("cfgGeminiKey").value.trim(),
      gemini_model: state.providerModels.gemini || "auto",
      groq_api_key: $("cfgGroqKey").value.trim(),
      groq_model: state.providerModels.groq || "auto",
      ollama_url: $("cfgOllamaUrl").value.trim(),
      ollama_model: state.providerModels.ollama || "auto",
      custom_base_url: $("cfgCustomBaseUrl").value.trim(),
      custom_api_key: $("cfgCustomApiKey").value.trim(),
      custom_model: customModelId,
    };
    const updated = await apiJson("/api/config", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.config = updated;
    state.resolvedModel = updated.resolved_model || null;
    updateProviderBadge(updated.ai_provider, state.resolvedModel);
    $("footerSshStatus").textContent = `SSH: ${updated.ssh_host}:${updated.ssh_port} · QNX 8.0`;
    closeSettingsModal();
    checkConnection();
  } catch (err) {
    alert(`Failed to save settings: ${err.message}`);
  } finally {
    $("btnSaveSettings").disabled = false;
  }
}

/* ---------------- Bootstrap ---------------- */

document.addEventListener("DOMContentLoaded", () => {
  initEditor();
  loadConfig();
  loadTemplates();
  checkConnection();

  // Filter Pills
  document.querySelectorAll(".filter-pill").forEach((pill) => {
    pill.addEventListener("click", () => switchCenterView(pill.dataset.view));
  });

  // Left Dock controls
  $("btnToggleTemplatesDrawer").addEventListener("click", () => {
    switchCenterView(state.activeView === "templatesView" ? "editorView" : "templatesView");
  });
  $("btnNewFile").addEventListener("click", createBlankCFile);
  $("btnNewFileFromTemplates").addEventListener("click", createBlankCFile);

  // Top Header Bar
  $("aiCommandForm").addEventListener("submit", handleAiGenerate);
  $("btnConnectionPill").addEventListener("click", checkConnection);
  $("btnOpenSettingsTop").addEventListener("click", openSettingsModal);
  $("btnCloseAiBanner").addEventListener("click", () => $("aiGenerateBanner").classList.add("hidden"));

  // Bottom Engineering Control Bar
  $("btnCompileRun").addEventListener("click", handleCompileAndRun);
  $("btnCompileOnly").addEventListener("click", handleCompileOnly);
  $("btnAiFix").addEventListener("click", handleAiFix);
  $("btnDownloadFile").addEventListener("click", downloadCurrentFile);
  $("btnOpenSettingsBottom").addEventListener("click", openSettingsModal);
  $("btnToggleRightPanel").addEventListener("click", () => {
    const ws = $("studioWorkspace");
    const collapsed = ws.classList.toggle("right-collapsed");
    $("btnToggleRightPanel").classList.toggle("active", !collapsed);
    if (state.editor) {
      setTimeout(() => state.editor.refresh(), 20);
    }
  });

  // Right Output & Telemetry Panel
  $("btnClearOutput").addEventListener("click", clearOutputConsole);
  $("btnApplyFix").addEventListener("click", () => {
    if (state.pendingFixedCode) {
      setCode(state.pendingFixedCode);
      setFixHighlight(false);
      setAmbientState("idle");
      setBuildStatusPill("ready", "Ready");
      $("aiFixPanel").classList.add("hidden");
      switchCenterView("editorView");
    }
  });
  $("btnCloseFix").addEventListener("click", () => $("aiFixPanel").classList.add("hidden"));

  $("btnRefreshTelemetry").addEventListener("click", refreshTelemetry);
  $("btnRefreshTelemetryMain").addEventListener("click", refreshTelemetry);
  $("btnRefreshSlogMain").addEventListener("click", refreshTelemetry);

  $("btnAnalyzeTelemetry").addEventListener("click", handleAnalyzeTelemetry);
  $("btnAnalyzeTelemetryMain").addEventListener("click", handleAnalyzeTelemetry);
  $("btnAnalyzeSlogMain").addEventListener("click", handleAnalyzeTelemetry);

  $("btnCloseTelemetryAi").addEventListener("click", () => $("telemetryAiPanel").classList.add("hidden"));
  $("btnCloseTelemetryAiMain").addEventListener("click", () => $("telemetryAiPanelMain").classList.add("hidden"));
  $("btnCloseSlogAiMain").addEventListener("click", () => $("slogAiPanelMain").classList.add("hidden"));

  // Settings Modal
  $("btnCloseSettings").addEventListener("click", closeSettingsModal);
  $("btnCancelSettings").addEventListener("click", closeSettingsModal);
  $("btnSaveSettings").addEventListener("click", saveSettings);

  document.querySelectorAll(".provider-tab").forEach((tab) => {
    tab.addEventListener("click", () => toggleProviderFields(tab.dataset.provider));
  });

  document.querySelectorAll(".preset-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      $("cfgCustomBaseUrl").value = chip.dataset.url || "";
      $("cfgCustomModelId").value = chip.dataset.model || "";
      state.providerModels.custom = chip.dataset.model || "";
      document.querySelectorAll(".preset-chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
    });
  });
  $("cfgModelMode").addEventListener("change", (e) => {
    const isCustom = e.target.value === "custom";
    $("customModelWrap").classList.toggle("hidden", !isCustom);
    const provider = $("cfgAiProvider").value;
    if (!isCustom && provider !== "none") {
      state.providerModels[provider] = "auto";
      $("liveModelsList")
        .querySelectorAll(".live-model-item")
        .forEach((el) => el.classList.remove("selected"));
    } else if (isCustom) {
      $("cfgCustomModel").focus();
    }
  });
  $("cfgCustomModel").addEventListener("input", (e) => {
    const provider = $("cfgAiProvider").value;
    if (provider !== "none") {
      state.providerModels[provider] = e.target.value.trim() || "auto";
    }
  });
  $("btnFetchModels").addEventListener("click", fetchLiveModels);
  $("btnUseAutoModel").addEventListener("click", () => {
    const provider = $("cfgAiProvider").value;
    if (provider !== "none") state.providerModels[provider] = "auto";
    $("cfgModelMode").value = "auto";
    $("cfgCustomModel").value = "";
    $("customModelWrap").classList.add("hidden");
    $("liveModelsList")
      .querySelectorAll(".live-model-item")
      .forEach((el) => el.classList.remove("selected"));
  });
  $("settingsModal").addEventListener("click", (e) => {
    if (e.target === $("settingsModal")) closeSettingsModal();
  });

  // Global keyboard shortcuts (Ctrl/Cmd+Enter to Compile & Run, Escape to close modal)
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      if (document.activeElement !== $("aiPromptInput")) {
        e.preventDefault();
        handleCompileAndRun();
      }
    } else if (e.key === "Escape" && !$("settingsModal").classList.contains("hidden")) {
      closeSettingsModal();
    }
  });
});
