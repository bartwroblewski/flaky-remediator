from dataclasses import dataclass


@dataclass(frozen=True)
class FailureContext:
    repo: str
    run_id: int
    commit_sha: str
    base_branch: str
    prompt: str
