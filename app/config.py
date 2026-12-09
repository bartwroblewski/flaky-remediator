import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    github_token: str
    remediator_secret: str
    llm_api_key: str
    llm_api_key_env: str = "OPENAI_API_KEY"
    pi_model_args: str = ""
    git_push_token: str | None = None
    job_root: Path = field(default_factory=lambda: Path("/tmp/jobs"))
    sandbox_image: str = "flaky-sandbox:mvp"
    sandbox_timeout_seconds: int = 600
    max_concurrent_sandboxes: int = 2

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            github_token=os.getenv("GITHUB_TOKEN", ""),
            remediator_secret=os.getenv("REMEDIATOR_SECRET", ""),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_api_key_env=os.getenv("LLM_API_KEY_ENV", "OPENAI_API_KEY"),
            pi_model_args=os.getenv("PI_MODEL_ARGS", "").strip(),
            git_push_token=os.getenv("GIT_PUSH_TOKEN") or None,
            job_root=Path(os.getenv("JOB_ROOT", "/tmp/jobs")),
            sandbox_image=os.getenv("SANDBOX_IMAGE", "flaky-sandbox:mvp"),
            sandbox_timeout_seconds=int(os.getenv("SANDBOX_TIMEOUT_SECONDS", "600")),
            max_concurrent_sandboxes=int(os.getenv("MAX_CONCURRENT_SANDBOXES", "2")),
        )

    def validate(self) -> None:
        missing = [
            name
            for name, value in (
                ("GITHUB_TOKEN", self.github_token),
                ("REMEDIATOR_SECRET", self.remediator_secret),
                ("LLM_API_KEY", self.llm_api_key),
            )
            if not value
        ]
        if missing:
            raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")
