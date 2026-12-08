from dataclasses import dataclass

@dataclass(frozen=True)
class FailedTestInfo:
    repo_name: str
    job_id: int
    commit_sha: str

class FixFlakyTest:
    def __init__(self, code_host, fixer_agent, sandbox_provider):
        self.code_host = code_host
        self.agent = fixer_agent
        self.sandbox_provider = sandbox_provider

    def execute(self, test_info: FailedTestInfo) -> None:
        sandbox_id = self.sandbox_provider.create_sandbox(test_info.repo_name, test_info.commit_sha)
        self.agent.fix_flaky_test(test_info.job_id, sandbox_id)
