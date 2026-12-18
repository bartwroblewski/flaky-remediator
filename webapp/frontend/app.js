const repoSelect = document.getElementById("repo-select");
const sessionInput = document.getElementById("session-id");
const promptInput = document.getElementById("prompt");
const submitButton = document.getElementById("submit");
const newSessionButton = document.getElementById("new-session");
const statusEl = document.getElementById("status");
const outputEl = document.getElementById("output");
const runMetaEl = document.getElementById("run-meta");

let pollTimer = null;

function setStatus(status, label) {
  statusEl.className = `status ${status}`;
  statusEl.textContent = label;
}

function setRunning(running) {
  submitButton.disabled = running;
  newSessionButton.disabled = running;
  promptInput.disabled = running;
  sessionInput.disabled = running;
  repoSelect.disabled = running;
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

async function pollRun(runId) {
  try {
    const response = await fetch(`/api/runs/${encodeURIComponent(runId)}`);
    if (!response.ok) {
      throw new Error(`Failed to fetch run: ${response.status}`);
    }
    const run = await response.json();

    sessionInput.value = run.session_id;
    saveSession();
    runMetaEl.textContent = `Run ${run.run_id} · session ${run.session_id}`;

    const output = run.output || "";
    const wasNearBottom =
      outputEl.scrollHeight - outputEl.scrollTop - outputEl.clientHeight < 80;
    outputEl.textContent = output || "(no output yet)";
    if (wasNearBottom) {
      outputEl.scrollTop = outputEl.scrollHeight;
    }

    if (run.status === "running") {
      setStatus("running", "Running…");
      pollTimer = setTimeout(() => pollRun(runId), 700);
      return;
    }

    setStatus(run.status, run.status === "succeeded" ? "Completed" : `Failed (${run.returncode})`);
    setRunning(false);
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
  setRunning(true);
  setStatus("running", "Starting…");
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
    await pollRun(payload.run_id);
  } catch (error) {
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
loadRepos();
restoreSession();
