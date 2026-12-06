# Stage 1: Build TypeScript source
FROM node:22-bookworm-slim AS builder

WORKDIR /app

COPY package*.json ./
RUN npm install

COPY tsconfig.json ./
COPY src ./src

RUN npm run build

# Stage 2: Production runtime
FROM node:22-bookworm-slim

# Install system dependencies needed by agent coding tools (git, bash, curl, etc.)
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    git \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY package*.json ./
RUN npm install --omit=dev

COPY --from=builder /app/dist ./dist

# Create and set the default workspace directory
RUN mkdir -p /workspace
WORKDIR /workspace

ENV PORT=3000
EXPOSE 3000

ENTRYPOINT ["node", "/app/dist/server.js"]
