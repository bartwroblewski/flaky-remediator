from __future__ import annotations

import os
import uuid
from typing import Sequence

import docker
from docker.errors import DockerException, ImageNotFound, NotFound
from docker.models.containers import Container


class LocalDockerSandboxProvider:
    """Local sandbox provider using the host Docker daemon.

    The orchestrator only ever sees the numeric sandbox id. This class is the
    sandbox-side implementation and is structurally compatible with the
    SandboxProvider protocol in the orchestrator.

    Docker access uses the standard DOCKER_HOST environment variable. Mounting
    the host Docker socket into this service (docker-outside-of-docker) makes
    sandbox containers siblings on the host. A production implementation can
    replace this class with a remote-VM provider while keeping the same
    create/destroy-by-id contract.
    """

    SANDBOX_LABEL = "com.flaky-remediator.sandbox-id"

    def __init__(
        self,
        client: docker.DockerClient,
        *,
        runtime_image: str = "python:3.12",
        workspace_path: str = "/workspace",
        exec_user: str = "1000:1000",
        bootstrap_command: str | None = None,
        memory_limit: str = "2g",
        nano_cpus: int = 2_000_000_000,
        pids_limit: int = 512,
    ) -> None:
        self._client = client
        self._runtime_image = runtime_image
        self._workspace_path = workspace_path
        self._exec_user = exec_user
        self._bootstrap_command = bootstrap_command
        self._memory_limit = memory_limit
        self._nano_cpus = nano_cpus
        self._pids_limit = pids_limit

    @classmethod
    def from_env(cls) -> "LocalDockerSandboxProvider":
        return cls(
            client=docker.from_env(),
            runtime_image=os.getenv("SANDBOX_RUNTIME_IMAGE", "python:3.12"),
            workspace_path=os.getenv("SANDBOX_WORKSPACE_PATH", "/workspace"),
            exec_user=os.getenv("SANDBOX_EXEC_USER", "1000:1000"),
            bootstrap_command=os.getenv(
                "SANDBOX_BOOTSTRAP_COMMAND",
                "python -m pip install --no-cache-dir pytest",
            ),
            memory_limit=os.getenv("SANDBOX_MEMORY_LIMIT", "2g"),
            nano_cpus=int(os.getenv("SANDBOX_NANO_CPUS", "2000000000")),
            pids_limit=int(os.getenv("SANDBOX_PIDS_LIMIT", "512")),
        )

    def create(self, repo_name: str, commit_sha: str) -> int:
        sandbox_id = uuid.uuid4().int
        volume_name = self._volume_name(sandbox_id)
        labels = {
            "com.flaky-remediator.component": "sandbox",
            self.SANDBOX_LABEL: str(sandbox_id),
        }

        self._ensure_runtime_image()

        volume = self._client.volumes.create(
            name=volume_name,
            labels=labels,
        )

        try:
            self._initialize_workspace(volume.name)
            container = self._client.containers.run(
                self._runtime_image,
                command=["sleep", "infinity"],
                name=self._container_name(sandbox_id),
                detach=True,
                user=self._exec_user,
                volumes={
                    volume.name: {"bind": self._workspace_path, "mode": "rw"}
                },
                labels=labels,
                environment={
                    "GIT_TERMINAL_PROMPT": "0",
                    "HOME": self._workspace_path,
                },
                mem_limit=self._memory_limit,
                nano_cpus=self._nano_cpus,
                pids_limit=self._pids_limit,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
            )
            self._clone_repository(container, repo_name, commit_sha)
            self._run_bootstrap(container)
        except Exception:
            self.destroy(sandbox_id)
            raise

        return sandbox_id

    def destroy(self, sandbox_id: int) -> None:
        try:
            container = self._client.containers.get(
                self._container_name(sandbox_id)
            )
        except NotFound:
            container = None

        if container is not None:
            try:
                container.remove(force=True)
            except NotFound:
                pass

        try:
            volume = self._client.volumes.get(self._volume_name(sandbox_id))
        except NotFound:
            return

        try:
            volume.remove(force=True)
        except NotFound:
            pass

    def _ensure_runtime_image(self) -> None:
        try:
            self._client.images.get(self._runtime_image)
            return
        except ImageNotFound:
            pass

        try:
            self._client.images.pull(self._runtime_image)
        except DockerException as exc:
            raise RuntimeError(
                f"Unable to obtain sandbox runtime image "
                f"'{self._runtime_image}': {exc}"
            ) from exc

    def _initialize_workspace(self, volume_name: str) -> None:
        self._client.containers.run(
            self._runtime_image,
            command=["chown", "-R", self._exec_user, self._workspace_path],
            user="0:0",
            volumes={
                volume_name: {"bind": self._workspace_path, "mode": "rw"}
            },
            network_disabled=True,
            remove=True,
        )

    def _clone_repository(
        self, container: Container, repo_name: str, commit_sha: str
    ) -> None:
        repo_url = self._repo_url(repo_name)
        self._exec_checked(
            container,
            ["git", "clone", "--quiet", repo_url, self._workspace_path],
            "clone repository",
        )
        self._exec_checked(
            container,
            [
                "git",
                "-C",
                self._workspace_path,
                "checkout",
                "--quiet",
                "--detach",
                commit_sha,
            ],
            "check out commit",
        )

    def _run_bootstrap(self, container: Container) -> None:
        if not self._bootstrap_command:
            return

        self._exec_checked(
            container,
            ["sh", "-lc", self._bootstrap_command],
            "bootstrap sandbox",
        )

    def _exec_checked(
        self, container: Container, command: Sequence[str], action: str
    ) -> None:
        exit_code, output = container.exec_run(
            list(command),
            workdir=self._workspace_path,
            user=self._exec_user,
            demux=True,
        )
        if exit_code == 0:
            return

        stdout, stderr = self._split_output(output)
        details = self._decode(stderr) or self._decode(stdout)
        raise RuntimeError(
            f"Failed to {action} (exit code {exit_code}): {details.strip()}"
        )

    @staticmethod
    def _repo_url(repo_name: str) -> str:
        if "://" in repo_name or repo_name.startswith("git@"):
            return repo_name

        base_url = os.getenv(
            "SANDBOX_REPO_BASE_URL", "https://github.com"
        ).rstrip("/")
        return f"{base_url}/{repo_name}.git"

    @staticmethod
    def _container_name(sandbox_id: int) -> str:
        return f"flaky-sandbox-{sandbox_id}"

    @staticmethod
    def _volume_name(sandbox_id: int) -> str:
        return f"flaky-sandbox-{sandbox_id}-workspace"

    @staticmethod
    def _split_output(output: object) -> tuple[object, object]:
        if isinstance(output, tuple):
            return output
        return output, b""

    @staticmethod
    def _decode(value: object) -> str:
        if value is None:
            return ""
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return str(value)
