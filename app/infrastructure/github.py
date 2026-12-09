import io
import re
import zipfile

import httpx

from app.application.models import FailureContext

ANSI_ESCAPE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


class GitHubClient:
    def __init__(
        self,
        token: str,
        base_url: str = "https://api.github.com",
    ) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")

    async def hydrate(self, repo: str, run_id: int) -> FailureContext:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
        }
        async with httpx.AsyncClient(
            headers=headers,
            follow_redirects=True,
            timeout=30.0,
        ) as client:
            run_resp = await client.get(f"{self.base_url}/repos/{repo}/actions/runs/{run_id}")
            run_resp.raise_for_status()
            run_data = run_resp.json()

            logs_resp = await client.get(
                f"{self.base_url}/repos/{repo}/actions/runs/{run_id}/logs"
            )
            logs_resp.raise_for_status()

        commit_sha = run_data["head_sha"]
        base_branch = run_data["head_branch"]
        log_summary = self._extract_log_summary(logs_resp.content)

        prompt = (
            f"A CI test failed on commit {commit_sha} in {repo}.\n"
            f"1. Inspect the failure logs below.\n"
            f"2. Install project dependencies if needed and reproduce the failing test locally in this workspace.\n"
            f"3. Identify why it is flaky and apply a minimal, clean fix.\n"
            f"4. Do NOT delete assertions or skip/disable tests to make them pass.\n"
            f"5. Verify your fix by running the test 5 times in a row.\n\n"
            f"Logs:\n{log_summary}"
        )
        return FailureContext(
            repo=repo,
            run_id=run_id,
            commit_sha=commit_sha,
            base_branch=base_branch,
            prompt=prompt,
        )

    async def publish_change_request(
        self,
        repo: str,
        base_branch: str,
        branch_name: str,
        run_id: int,
        credential: str,
    ) -> str:
        headers = {
            "Authorization": f"Bearer {credential}",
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
            resp = await client.post(f"{self.base_url}/repos/{repo}/pulls", json=payload)
            resp.raise_for_status()
            return resp.json()["html_url"]

    @staticmethod
    def _extract_log_summary(log_archive: bytes) -> str:
        cleaned_logs: list[str] = []
        with zipfile.ZipFile(io.BytesIO(log_archive)) as archive:
            for name in archive.namelist():
                if not name.endswith(".txt"):
                    continue
                raw = archive.read(name).decode("utf-8", errors="replace")
                if "FAILED" not in raw and "Error" not in raw and "Exception" not in raw:
                    continue
                stripped = ANSI_ESCAPE.sub("", raw)
                tail = "\n".join(stripped.splitlines()[-150:])
                cleaned_logs.append(f"--- {name} ---\n{tail}")

        return "\n\n".join(cleaned_logs)[:12000]
