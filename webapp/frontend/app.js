const repoSelect = document.getElementById("repo-select");
const sessionInput = document.getElementById("session-id");
const promptInput = document.getElementById("prompt");
const submitButton = document.getElementById("submit");
const newSessionButton = document.getElementById("new-session");
const statusEl = document.getElementById("status");
const outputEl = document.getElementById("output");
const runMetaEl = document.getElementById("run-meta");

let submitting = false;

function setStatus(status, label) {
  statusEl.className = `status ${status}`;
  statusEl.textContent = label;
}

function setSubmitting(value) {
  submitting = value;
  submitButton.disabled = value;
  newSessionButton.disabled = value;
  promptInput.disabled = value;
  sessionInput.disabled = value;
  repoSelect.disabled = value;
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
  if (saved) sessionInput.value = saved;
  const savedRepo = localStorage.getItem("flaky_repo");
  if (savedRepo) {
    const hasOption = Array.from(repoSelect.options).some(
      (opt) => opt.value === savedRepo
    );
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
    if (savedRepo && repos.includes(savedRepo)) repoSelect.value = savedRepo;
  } catch {
    // keep default option
  }
}

function appendOutput(text) {
  const wasNearBottom =
    outputEl.scrollHeight - outputEl.scrollTop - outputEl.clientHeight < 80;
  outputEl.textContent += text;
  if (wasNearBottom) outputEl.scrollTop = outputEl.scrollHeight;
}

async function submitRun() {
  const prompt = promptInput.value.trim();
  if (!prompt) {
    setStatus("failed", "Please enter a prompt");
    promptInput.focus();
    return;
  }

  const repo = repoSelect.value;
  saveRepo();
  saveSession();
  setSubmitting(true);
  setStatus("running", "Starting…");
  outputEl.textContent = "";
  runMetaEl.textContent = "";

  try {
    const response = await fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt,
        session_id: sessionInput.value.trim() || null,
        repo,
      }),
    });

    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(payload.detail || `Request failed: ${response.status}`);
    }

    if (payload.session_id) {
      sessionInput.value = payload.session_id;
      saveSession();
    }
    runMetaEl.textContent = `Run ${payload.run_id} · session ${payload.session_id}`;
    setStatus("running", "Running…");

    const streamResponse = await fetch(
      `/api/runs/${encodeURIComponent(payload.run_id)}/stream`
    );
    if (!streamResponse.ok) {
      throw new Error(`Failed to stream run: ${streamResponse.status}`);
    }

    const reader = streamResponse.body.getReader();
    const decoder = new TextDecoder();
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      appendOutput(decoder.decode(value, { stream: true }));
    }

    setStatus("succeeded", "Completed");
  } catch (error) {
    setStatus("failed", `Error: ${error.message}`);
    appendOutput(`\n${error.message}\n`);
  } finally {
    setSubmitting(false);
  }
}

submitButton.addEventListener("click", submitRun);
promptInput.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") submitRun();
});

newSessionButton.addEventListener("click", () => {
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
