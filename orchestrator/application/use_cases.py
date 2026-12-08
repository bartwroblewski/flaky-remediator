from dataclasses import dataclass
from typing import Protocol

@dataclass(frozen=True)
class FailedTestInfo:
    repo_name: str
    commit_sha: str
    job_id: int

class SandboxProvider(Protocol):
    def create(self, repo_name: str, commit_sha: str) -> int: ...
    def destroy(self, sandbox_id: int) -> None: ...

class FixFlakyTest:
    def __init__(self, code_host, fixer_agent, sandbox_provider):
        self.code_host = code_host
        self.agent = fixer_agent
        self.sandbox_provider: SandboxProvider = sandbox_provider

    def execute(self, test_info: FailedTestInfo) -> None:
        sandbox_id = self.sandbox_provider.create(test_info.repo_name, test_info.commit_sha)        
        try:
            self.agent.fix_flaky_test(test_info.job_id, sandbox_id)
        finally:
            self.sandbox_provider.destroy(sandbox_id)
