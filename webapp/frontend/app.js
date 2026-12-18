const repoSelect = document.getElementById("repo-select");
const sessionInput = document.getElementById("session-id");
const promptInput = document.getElementById("prompt");
const submitButton = document.getElementById("submit");
const newSessionButton = document.getElementById("new-session");
const statusEl = document.getElementById("status");
const outputEl = document.getElementById("output");
const runMetaEl = document.getElementById("run-meta");
const sessionsListEl = document.getElementById("sessions-list");
const refreshSessionsButton = document.getElementById("refresh-sessions");

let pollTimer = null;
let submitting = false;

function setStatus(status, label) {
  statusEl.className = `status ${status}`;
  statusEl.textContent = label;
}

function setRunning(_running) {
  // Prompts may be queued while another run is active; only block during POST.
  submitButton.disabled = submitting;
  newSessionButton.disabled = false;
  promptInput.disabled = false;
  sessionInput.disabled = false;
  repoSelect.disabled = false;
}

function saveSession() {
  const value = sessionInput.value.trim();
  if (value) {
    localStorage.setItem("flaky_session_id", value);
  } else {
    localStorage.removeItem("flaky_session_id");
  }
}

function saveRepo() {
  if (repoSelect.value) {
    localStorage.setItem("flaky_repo", repoSelect.value);
  }
}

function restoreSession() {
  const saved = localStorage.getItem("flaky_session_id");
  if (saved) {
    sessionInput.value = saved;
  }
  const savedRepo = localStorage.getItem("flaky_repo");
  if (savedRepo) {
    const hasOption = Array.from(repoSelect.options).some((opt) => opt.value === savedRepo);
    if (hasOption) repoSelect.value = savedRepo;
  }
}

async function loadRepos() {
  try {
    const response = await fetch("/api/repos");
    if (!response.ok) return;
    const payload = await response.json();
    const repos = Array.isArray(payload.repos) ? payload.repos : [];
    if (repos.length === 0) return;
    repoSelect.innerHTML = "";
    for (const repo of repos) {
      const option = document.createElement("option");
      option.value = repo;
      option.textContent = repo;
      repoSelect.appendChild(option);
    }
    const savedRepo = localStorage.getItem("flaky_repo");
    if (savedRepo && repos.includes(savedRepo)) {
      repoSelect.value = savedRepo;
    }
  } catch {
    // Keep the default option from HTML.
  }
}

function renderSessions(sessions) {
  sessionsListEl.innerHTML = "";
  if (!sessions || sessions.length === 0) {
    const empty = document.createElement("p");
    empty.className = "hint";
    empty.textContent = "No sessions yet.";
    sessionsListEl.appendChild(empty);
    return;
  }

  for (const session of sessions) {
    const item = document.createElement("div");
    item.className = "session-item";

    const main = document.createElement("div");
    main.className = "session-item-main";

    const idLine = document.createElement("div");
    const idSpan = document.createElement("span");
    idSpan.className = "session-id";
    idSpan.textContent = session.session_id;
    idLine.appendChild(idSpan);

    const badge = document.createElement("span");
    badge.className = `session-status ${session.status}`;
    badge.textContent = session.status;
    idLine.appendChild(badge);
    main.appendChild(idLine);

    const meta = document.createElement("div");
    meta.className = "session-meta";
    const promptSnippet = session.last_prompt || "(no prompt yet)";
    meta.textContent = `${session.repo} · ${promptSnippet}`;
    main.appendChild(meta);

    const joinButton = document.createElement("button");
    joinButton.type = "button";
    joinButton.className = "secondary";
    joinButton.textContent = session.status === "running" ? "Watch" : "Join";
    joinButton.addEventListener("click", () => joinSession(session.session_id));
    joinButton.disabled = submitting;

    item.appendChild(main);
    item.appendChild(joinButton);
    sessionsListEl.appendChild(item);
  }
}

async function loadSessions() {
  try {
    const response = await fetch("/api/sessions");
    if (!response.ok) {
      throw new Error(`Failed to list sessions: ${response.status}`);
    }
    const payload = await response.json();
    renderSessions(payload.sessions || []);
  } catch (error) {
    sessionsListEl.innerHTML = "";
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = error.message;
    sessionsListEl.appendChild(p);
  }
}

function showRun(run) {
  runMetaEl.textContent = `Run ${run.run_id} · session ${run.session_id}`;
  const output = run.output || "";
  const wasNearBottom =
    outputEl.scrollHeight - outputEl.scrollTop - outputEl.clientHeight < 80;
  outputEl.textContent = output || "(no output yet)";
  if (wasNearBottom) {
    outputEl.scrollTop = outputEl.scrollHeight;
  }
}

async function joinSession(sessionId) {
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
  try {
    const response = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(payload.detail || `Failed to join session: ${response.status}`);
    }

    sessionInput.value = payload.session_id;
    saveSession();
    const hasRepo = Array.from(repoSelect.options).some((opt) => opt.value === payload.repo);
    if (hasRepo) {
      repoSelect.value = payload.repo;
      saveRepo();
    }

    const run = payload.latest_run;
    if (!run) {
      setStatus("idle", "Idle");
      outputEl.textContent = "No run yet.";
      runMetaEl.textContent = "";
      setRunning(false);
      return;
    }

    showRun(run);
    if (run.status === "queued" || run.status === "running") {
      setStatus(
        "running",
        run.status === "queued" ? "Queued…" : "Watching…"
      );
      pollRun(run.run_id);
    } else {
      setStatus(run.status, run.status === "succeeded" ? "Completed" : `Failed (${run.returncode})`);
    }
  } catch (error) {
    setStatus("failed", `Error: ${error.message}`);
  }
}

async function pollRun(runId) {
  try {
    const response = await fetch(`/api/runs/${encodeURIComponent(runId)}`);
    if (!response.ok) {
      throw new Error(`Failed to fetch run: ${response.status}`);
    }
    const run = await response.json();

    sessionInput.value = run.session_id;
    saveSession();
    showRun(run);

    if (run.status === "queued" || run.status === "running") {
      setStatus(
        "running",
        run.status === "queued" ? "Queued…" : "Running…"
      );
      pollTimer = setTimeout(() => pollRun(runId), 700);
      return;
    }

    setStatus(run.status, run.status === "succeeded" ? "Completed" : `Failed (${run.returncode})`);
    setRunning(false);
    loadSessions();
  } catch (error) {
    setStatus("failed", `Error: ${error.message}`);
    setRunning(false);
  }
}

async function submitRun() {
  const prompt = promptInput.value.trim();
  if (!prompt) {
    setStatus("failed", "Please enter a prompt");
    promptInput.focus();
    return;
  }

  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }

  const sessionId = sessionInput.value.trim();
  const repo = repoSelect.value;
  saveRepo();
  saveSession();
  submitting = true;
  setRunning(true);
  setStatus("running", "Queuing…");
  outputEl.textContent = "Starting sandbox…";
  runMetaEl.textContent = "";

  try {
    const response = await fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt,
        session_id: sessionId || null,
        repo,
      }),
    });

    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(payload.detail || `Request failed: ${response.status}`);
    }

    sessionInput.value = payload.session_id;
    saveSession();
    promptInput.value = "";
    submitting = false;
    setRunning(false);
    loadSessions();
    await pollRun(payload.run_id);
  } catch (error) {
    submitting = false;
    setStatus("failed", `Error: ${error.message}`);
    outputEl.textContent = error.message;
    setRunning(false);
  }
}

submitButton.addEventListener("click", submitRun);
promptInput.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
    submitRun();
  }
});

newSessionButton.addEventListener("click", () => {
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
  sessionInput.value = "";
  saveSession();
  setStatus("idle", "Idle");
  runMetaEl.textContent = "";
  outputEl.textContent = "No run yet.";
  promptInput.focus();
});

repoSelect.addEventListener("change", saveRepo);
refreshSessionsButton.addEventListener("click", loadSessions);
loadRepos();
restoreSession();
loadSessions();
setInterval(loadSessions, 5000);
