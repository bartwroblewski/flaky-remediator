# Stage 1: Build TypeScript source
FROM node:22-bookworm-slim AS builder

WORKDIR /opt/agent

COPY package*.json ./
RUN npm ci

COPY tsconfig.json ./
COPY src ./src

RUN npm run build

# Stage 2: Production runtime
FROM node:22-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    git \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Keep the agent isolated in /opt/agent so it never collides with a repo's /app
WORKDIR /opt/agent

COPY package*.json ./
RUN npm ci --omit=dev

COPY --from=builder /opt/agent/dist ./dist

# Do NOT switch WORKDIR to /project here—let docker inspect discover /opt/agent
ENTRYPOINT ["node", "/opt/agent/dist/index.js"]
