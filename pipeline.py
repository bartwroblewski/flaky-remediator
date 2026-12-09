import asyncio
import io
import re
import shlex
import shutil
import subprocess
import uuid
import zipfile
from pathlib import Path

import docker
import httpx

docker_client = docker.from_env()
SANDBOX_SEMAPHORE = asyncio.Semaphore(2)  # Max 2 concurrent sandboxes on MVP host
ANSI_ESCAPE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


async def hydrate_failure(repo: str, run_id: int, gh_token: str) -> dict:
    """Deterministically fetch failed job logs and commit SHA from GitHub."""
    headers = {
        "Authorization": f"Bearer {gh_token}",
        "Accept": "application/vnd.github+json",
    }
    async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=30.0) as client:
        # 1. Get workflow run metadata (head_sha and base branch)
        run_resp = await client.get(f"https://api.github.com/repos/{repo}/actions/runs/{run_id}")
        run_resp.raise_for_status()
        run_data = run_resp.json()
        commit_sha = run_data["head_sha"]
        base_branch = run_data["head_branch"]

        # 2. Download zipped logs for the run
        logs_resp = await client.get(f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/logs")
        logs_resp.raise_for_status()

    # 3. Extract and clean failed log snippets (keep last 150 lines of failure logs)
    cleaned_logs = []
    with zipfile.ZipFile(io.BytesIO(logs_resp.content)) as zf:
        for name in zf.namelist():
            if name.endswith(".txt"):
                raw = zf.read(name).decode("utf-8", errors="replace")
                if "FAILED" in raw or "Error" in raw or "Exception" in raw:
                    stripped = ANSI_ESCAPE.sub("", raw)
                    tail = "\n".join(stripped.splitlines()[-150:])
                    cleaned_logs.append(f"--- {name} ---\n{tail}")

    log_summary = "\n\n".join(cleaned_logs)[:12000]  # Cap context size

    prompt = (
        f"A CI test failed on commit {commit_sha} in {repo}.\n"
        f"1. Inspect the failure logs below.\n"
        f"2. Install project dependencies if needed and reproduce the failing test locally in this workspace.\n"
        f"3. Identify why it is flaky and apply a minimal, clean fix.\n"
        f"4. Do NOT delete assertions or skip/disable tests to make them pass.\n"
        f"5. Verify your fix by running the test 5 times in a row.\n\n"
        f"Logs:\n{log_summary}"
    )
    return {"commit_sha": commit_sha, "base_branch": base_branch, "prompt": prompt}


def _git(repo_dir: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        check=check,
        capture_output=True,
        text=True,
    )


def _has_commit_tree(repo_dir: Path, commit_sha: str) -> bool:
    """Return True only if both the commit object and its root tree are present locally."""
    return _git(repo_dir, "cat-file", "-e", f"{commit_sha}^{{tree}}", check=False).returncode == 0


def _checkout_commit_safely(repo_dir: Path, auth_url: str, commit_sha: str) -> None:
    """Clone repository and reliably check out any commit SHA (including PRs and older commits)."""

    def init_repo() -> None:
        if repo_dir.exists():
            shutil.rmtree(repo_dir)
        repo_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", str(repo_dir)], check=True, capture_output=True, text=True)
        _git(repo_dir, "remote", "add", "origin", auth_url)

    init_repo()

    # 1. Fast path: fetch the exact commit SHA directly with depth 1.
    direct_fetch = _git(
        repo_dir,
        "fetch",
        "--depth=1",
        "--no-tags",
        "origin",
        commit_sha,
        check=False,
    )
    if direct_fetch.returncode == 0 and _has_commit_tree(repo_dir, commit_sha):
        _git(repo_dir, "checkout", "--detach", commit_sha)
        return

    # 2. Fallback: start clean and fetch all refs (branches, tags, and PR heads).
    # This handles commits that are not the tip of the default branch, including
    # commits from fork PRs and commits on branches that have since been rewritten.
    init_repo()
    fetch_all = _git(
        repo_dir,
        "fetch",
        "--tags",
        "origin",
        "+refs/heads/*:refs/remotes/origin/*",
        "+refs/pull/*/head:refs/remotes/origin/pr/*",
        check=False,
    )

    # 3. Last resort: fetch the commit directly without a shallow boundary.
    if fetch_all.returncode != 0 or not _has_commit_tree(repo_dir, commit_sha):
        direct_full_fetch = _git(repo_dir, "fetch", "origin", commit_sha, check=False)
        if direct_full_fetch.returncode != 0 and not _has_commit_tree(repo_dir, commit_sha):
            raise RuntimeError(
                f"Unable to fetch commit {commit_sha} from origin.\n"
                f"Ref fetch failed: {fetch_all.stderr.strip()}\n"
                f"Direct fetch failed: {direct_full_fetch.stderr.strip()}"
            )

    if not _has_commit_tree(repo_dir, commit_sha):
        raise RuntimeError(f"Commit {commit_sha} was fetched but its tree is missing or incomplete.")

    _git(repo_dir, "checkout", "--detach", commit_sha)


def _run_sandbox_sync(
    job_dir: Path,
    prompt: str,
    llm_env: dict[str, str],
    pi_model_args: str,
) -> bool:
    """Run Pi Agent inside the Docker container against the bind-mounted repo."""
    (job_dir / "prompt.md").write_text(prompt, encoding="utf-8")

    # Safely quote optional model/provider flags (e.g., --provider openai --model gpt-4o)
    extra_flags = " ".join(shlex.quote(arg) for arg in shlex.split(pi_model_args)) if pi_model_args else ""
    pi_cmd = f'pi {extra_flags} -p "$(cat /workspace/prompt.md)"'.strip()

    container = docker_client.containers.run(
        image="flaky-sandbox:mvp",
        command=["sh", "-c", pi_cmd],
        working_dir="/workspace/repo",
        volumes={str(job_dir): {"bind": "/workspace", "mode": "rw"}},
        environment=llm_env,
        mem_limit="4g",
        nano_cpus=2_000_000_000,
        detach=True,
    )
    try:
        result = container.wait(timeout=600)  # 10-minute hard timeout
        if result["StatusCode"] != 0:
            logs = container.logs().decode("utf-8", errors="replace")
            raise RuntimeError(f"Sandbox exited {result['StatusCode']}:\n{logs[-2000:]}")
        return True
    finally:
        container.remove(force=True)


async def create_draft_pr(repo: str, base_branch: str, branch_name: str, run_id: int, gh_token: str) -> str:
    """Open a Draft PR on GitHub using host credentials."""
    headers = {
        "Authorization": f"Bearer {gh_token}",
        "Accept": "application/vnd.github+json",
    }
    payload = {
        "title": f"fix: remediate flaky test from CI run #{run_id}",
        "head": branch_name,
        "base": base_branch,
        "body": f"Automated flaky test remediation triggered by failed workflow run `{run_id}`.",
        "draft": True,
    }
    async with httpx.AsyncClient(headers=headers, timeout=30.0) as client:
        resp = await client.post(f"https://api.github.com/repos/{repo}/pulls", json=payload)
        resp.raise_for_status()
        return resp.json()["html_url"]


async def run_remediation_pipeline(
    repo: str,
    run_id: int,
    gh_token: str,
    llm_env: dict[str, str],
    pi_model_args: str,
):
    job_id = str(uuid.uuid4())[:8]
    job_dir = Path(f"/tmp/jobs/{job_id}").resolve()
    repo_dir = job_dir / "repo"

    try:
        # 1. Deterministic Hydration
        ctx = await hydrate_failure(repo, run_id, gh_token)

        # 2. Pre-clone on host & remove origin so GitHub token never enters sandbox
        repo_dir.mkdir(parents=True, exist_ok=True)
        auth_url = f"https://x-access-token:{gh_token}@github.com/{repo}.git"
        _checkout_commit_safely(repo_dir, auth_url, ctx["commit_sha"])
        subprocess.run(["git", "-C", str(repo_dir), "remote", "remove", "origin"], check=True)

        # 3. Run Pi Agent in Sandbox (bounded by semaphore)
        async with SANDBOX_SEMAPHORE:
            await asyncio.to_thread(_run_sandbox_sync, job_dir, ctx["prompt"], llm_env, pi_model_args)

        # 4. Check if Pi Agent made changes; if so, commit, push, and open Draft PR
        diff = subprocess.check_output(["git", "-C", str(repo_dir), "status", "--porcelain"], text=True)
        if not diff.strip():
            print(f"[{job_id}] Agent made no edits for {repo} run #{run_id}.")
            return

        fix_branch = f"fix/flaky-run-{run_id}-{job_id}"
        subprocess.run(["git", "-C", str(repo_dir), "checkout", "-b", fix_branch], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "Flaky Remediator Bot"], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "bot@users.noreply.github.com"], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", f"fix: flaky test from run {run_id}"], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "remote", "add", "origin", auth_url], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "push", "-u", "origin", fix_branch], check=True)

        pr_url = await create_draft_pr(repo, ctx["base_branch"], fix_branch, run_id, gh_token)
        print(f"[{job_id}] Opened Draft PR: {pr_url}")

    except Exception as exc:
        print(f"[{job_id}] Remediation failed for {repo} run #{run_id}: {exc}")
        raise
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)
