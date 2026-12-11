# Utils

## push-image.sh

Tags and pushes the prebuilt agent image to GitHub Container Registry.

Build the agent image first from `agent/`:

```bash
cd agent
docker build -t flaky-remediator-agent .
```

Then push it from `utils/`:

```bash
cd ../utils
CR_PAT=ghp_your_token ./push-image.sh latest
```

The script uses `GITHUB_USERNAME` when set, otherwise it derives the owner from `gh`.

Optional overrides:

```bash
SOURCE_IMAGE=flaky-remediator-agent \
IMAGE_NAME=flaky-remediator-agent \
GITHUB_USERNAME=your-username \
CR_PAT=ghp_your_token \
./push-image.sh 0.1.0
```

The resulting image is pushed as:

```text
ghcr.io/<owner>/<image-name>:<tag>
```
