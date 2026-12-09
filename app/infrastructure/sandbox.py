import asyncio
import shlex
from pathlib import Path

import docker


class PiDockerSandbox:
    def __init__(
        self,
        client: docker.DockerClient,
        image: str,
        timeout_seconds: int,
        llm_env: dict[str, str],
        model_args: str,
        max_concurrency: int,
    ) -> None:
        self.client = client
        self.image = image
        self.timeout_seconds = timeout_seconds
        self.llm_env = llm_env
        self.model_args = model_args
        self.semaphore = asyncio.Semaphore(max_concurrency)

    async def run(self, job_dir: Path, prompt: str) -> None:
        async with self.semaphore:
            await asyncio.to_thread(self._run_sync, job_dir, prompt)

    def _run_sync(self, job_dir: Path, prompt: str) -> None:
        (job_dir / "prompt.md").write_text(prompt, encoding="utf-8")

        extra_flags = " ".join(
            shlex.quote(arg) for arg in shlex.split(self.model_args)
        )
        pi_cmd = f'pi {extra_flags} -p "$(cat /workspace/prompt.md)"'.strip()

        container = self.client.containers.run(
            image=self.image,
            command=["sh", "-c", pi_cmd],
            working_dir="/workspace/repo",
            volumes={str(job_dir): {"bind": "/workspace", "mode": "rw"}},
            environment=self.llm_env,
            mem_limit="4g",
            nano_cpus=2_000_000_000,
            detach=True,
        )
        try:
            result = container.wait(timeout=self.timeout_seconds)
            if result["StatusCode"] != 0:
                logs = container.logs().decode("utf-8", errors="replace")
                raise RuntimeError(
                    f"Sandbox exited {result['StatusCode']}:\n{logs[-2000:]}"
                )
        finally:
            container.remove(force=True)
