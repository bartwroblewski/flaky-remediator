from dataclasses import dataclass

@dataclass(frozen=True)
class FailedTestJobInfo:
    repo_name: str
    failed_test_job_id: int

class FixFlakyTest:
    def __init__(self, code_host, fixer_agent, sandbox_provider):
        self.code_host = code_host
        self.agent = fixer_agent
        self.sandbox_provider = sandbox_provider

    def execute(self, repo_name: str, job_id: int, commit_sha: str) -> None:
        sandbox_id = self.sandbox_provider.create_sandbox(repo_name, commit_sha)
        self.agent.fix_flaky_test(job_id, sandbox_id)
