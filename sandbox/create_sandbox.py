
import os

from dotenv import load_dotenv
import modal

import consts

secret = modal.Secret.from_dotenv()

app = modal.App.lookup(consts.FLAKY_REMEDIATOR_APP_NAME, create_if_missing=True)

image = modal.Image.from_name(consts.FLAKY_REMEDIATOR_AGENT_RUNTIME_IMAGE_NAME)
sb = modal.Sandbox.create(app=app, image=image, secrets=[secret])

# p = sb.exec("python", "-c", "print('hello')", timeout=3)
# print(p.stdout.read())

p = sb.exec("node", "/app/dist/index.js", "how are you", timeout=120)
for line in p.stdout:
    # Avoid double newlines by using end="".
    print(line, end="")

sb.terminate()