import os

from dotenv import load_dotenv
import modal

import consts

load_dotenv()

app = modal.App.lookup(consts.FLAKY_REMEDIATOR_APP_NAME, create_if_missing=True)
BASE_IMAGE = 'ghcr.io/bartwroblewski/flaky-bench:latest' # this should be a "clone repo-build image-push image to registry" step instead
AGENT_REPO_URL = 'https://github.com/bartwroblewski/flaky-remediator.git'

image = (
    modal.Image.from_registry(BASE_IMAGE)
    .run_commands(
        "set -eux; "
        "apt-get update; "
        "apt-get install -y --no-install-recommends git; "
        "rm -rf /var/lib/apt/lists/*"
    )
    .run_commands(
        "set -eux; "
        "rm -rf /tmp/repo /opt/agent; "
        f"git clone --depth 1 {AGENT_REPO_URL} /tmp/repo; "
        "cp -a /tmp/repo/agent /opt/; "
        "rm -rf /tmp/repo; "
        "cd /opt/agent; "
        "bash install.sh",
        force_build=True,
    )
    .env({
        'LLM_MODEL': os.environ['LLM_MODEL'],
    })
)

with modal.enable_output():
    image.build(app=app).publish(consts.FLAKY_REMEDIATOR_AGENT_RUNTIME_IMAGE_NAME)