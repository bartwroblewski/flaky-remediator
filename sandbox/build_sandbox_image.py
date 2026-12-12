import os

from dotenv import load_dotenv
import modal

import consts

load_dotenv()

app = modal.App.lookup(consts.FLAKY_REMEDIATOR_APP_NAME, create_if_missing=True)
image = modal.Image.from_registry('ghcr.io/bartwroblewski/flaky-bench-with-agent:latest').env({
    'LLM_MODEL': os.environ['LLM_MODEL'],
})

with modal.enable_output():
    image.build(app=app).publish(consts.FLAKY_REMEDIATOR_AGENT_RUNTIME_IMAGE_NAME)