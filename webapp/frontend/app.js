const repoSelect = document.getElementById("repo-select");
const sessionInput = document.getElementById("session-id");
const promptInput = document.getElementById("prompt");
const submitButton = document.getElementById("submit");
const newSessionButton = document.getElementById("new-session");
const statusEl = document.getElementById("status");
const outputRunsEl = document.getElementById("output-runs");
const outputEmptyEl = document.getElementById("output-empty");
const runMetaEl = document.getElementById("run-meta");

let posting = false;

function setStatus(status, label) {
  statusEl.className = `status ${status}`;
  statusEl.textContent = label;
}

function setPosting(value) {
  posting = value;
  submitButton.disabled = value;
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

function createRunBlock(runId, sessionId, repo, prompt) {
  if (outputEmptyEl) outputEmptyEl.style.display = "none";
  const block = document.createElement("div");
  block.className = "run-block";

  const header = document.createElement("div");
  header.className = "run-block-header";
  const title = document.createElement("span");
  title.className = "run-block-title";
  title.textContent = `${runId} · ${sessionId} · ${repo} · ${prompt}`;
  const status = document.createElement("span");
  status.className = "run-block-status queued";
  status.textContent = "queued";
  header.appendChild(title);
  header.appendChild(status);

  const pre = document.createElement("pre");
  pre.className = "output";
  pre.textContent = "(queued — waiting for a worker)";

  block.appendChild(header);
  block.appendChild(pre);
  outputRunsEl.appendChild(block);

  const setStatus = (value) => {
    status.className = `run-block-status ${value}`;
    status.textContent = value;
  };
  const append = (text) => {
    if (pre.textContent === "(queued — waiting for a worker)") pre.textContent = "";
    const atBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 80;
    pre.textContent += text;
    if (atBottom) pre.scrollTop = pre.scrollHeight;
  };
  return { block, pre, setStatus, append };
}

async function streamRun(runId, runBlock) {
  try {
    const streamResponse = await fetch(
      `/api/runs/${encodeURIComponent(runId)}/stream`
    );
    if (!streamResponse.ok) {
      throw new Error(`Failed to stream run: ${streamResponse.status}`);
    }

    const reader = streamResponse.body.getReader();
    const decoder = new TextDecoder();
    let started = false;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      const chunk = decoder.decode(value, { stream: true });
      if (!started) {
        started = true;
        runBlock.setStatus("running");
      }
      runBlock.append(chunk);
    }

    const finalResponse = await fetch(`/api/runs/${encodeURIComponent(runId)}`);
    if (finalResponse.ok) {
      const run = await finalResponse.json();
      runBlock.setStatus(run.status || "succeeded");
      if (typeof run.output === "string" && run.output.length > 0) {
        runBlock.pre.textContent = run.output;
      }
    } else {
      runBlock.setStatus("succeeded");
    }
  } catch (error) {
    runBlock.setStatus("failed");
    runBlock.append(`\n[stream error] ${error.message}\n`);
  }
}

async function submitRun() {
  const prompt = promptInput.value.trim();
  if (!prompt) {
    setStatus("failed", "Please enter a prompt");
    promptInput.focus();
    return;
  }

  if (posting) return;
  const repo = repoSelect.value;
  saveRepo();
  saveSession();
  setPosting(true);
  setStatus("running", "Queuing…");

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
    promptInput.value = "";
    runMetaEl.textContent = `Session ${payload.session_id}`;
    setStatus("succeeded", "Queued");

    const runBlock = createRunBlock(
      payload.run_id,
      payload.session_id,
      repo,
      prompt
    );
    // Start streaming without blocking follow-up submissions.
    streamRun(payload.run_id, runBlock);
    promptInput.focus();
  } catch (error) {
    setStatus("failed", `Error: ${error.message}`);
  } finally {
    setPosting(false);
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
  outputRunsEl.querySelectorAll(".run-block").forEach((el) => el.remove());
  if (outputEmptyEl) outputEmptyEl.style.display = "";
  promptInput.focus();
});

repoSelect.addEventListener("change", saveRepo);
loadRepos();
restoreSession();
