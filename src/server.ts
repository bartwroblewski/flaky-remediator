import express, { type Request, type Response } from "express";
import type { Server } from "node:http";
import { fileURLToPath } from "node:url";
import { runAgent } from "./index.js";
import { runPayloadSchema, validateBody, type RunPayload } from "./validation.js";

const DEFAULT_PORT = 3000;
const DEFAULT_HOST = "0.0.0.0";

function scheduleRun(payload: RunPayload): void {
  setImmediate(() => {
    void runAgent(payload)
      .then(() => {
        console.log(`[agent] run ${payload.run_id} completed.`);
      })
      .catch((error: unknown) => {
        console.error(`[agent] run ${payload.run_id} failed.`, error);
      });
  });
}

function handleRun(req: Request, res: Response): void {
  const payload = req.body as RunPayload;

  // Respond before starting the agent so the request completes immediately.
  res.status(202).json({
    status: "accepted",
    run_id: payload.run_id,
  });

  scheduleRun(payload);
}

export function createApp(): express.Express {
  const app = express();

  app.disable("x-powered-by");
  app.use(express.json({ limit: "10mb" }));

  app.get("/health", (_req, res) => {
    res.json({ status: "ok" });
  });

  app.post("/runs", validateBody(runPayloadSchema), handleRun);
  app.post("/", validateBody(runPayloadSchema), handleRun);

  app.use((_req, res) => {
    res.status(404).json({ error: "Not found." });
  });

  app.use((error: unknown, _req: Request, res: Response, next: express.NextFunction) => {
    if (res.headersSent) {
      next(error);
      return;
    }

    const status = (error as { status?: unknown }).status;
    if (typeof status === "number" && status >= 400 && status < 500) {
      res.status(status).json({
        error:
          status === 413
            ? "Request body too large."
            : "Request body must be valid JSON.",
      });
      return;
    }

    console.error("[http] request failed.", error);
    res.status(500).json({ error: "Internal server error." });
  });

  return app;
}

export interface StartServerOptions {
  port?: number;
  host?: string;
}

function resolvePort(value: string | undefined): number {
  if (!value) {
    return DEFAULT_PORT;
  }

  const port = Number(value);
  if (!Number.isInteger(port) || port < 0 || port > 65535) {
    throw new Error(`Invalid PORT value: ${value}`);
  }

  return port;
}

export function startServer(options: StartServerOptions = {}): Server {
  const port = options.port ?? resolvePort(process.env.PORT);
  const host = options.host ?? process.env.HOST ?? DEFAULT_HOST;

  const app = createApp();
  const server = app.listen(port, host, () => {
    const address = server.address();
    const boundPort = typeof address === "object" && address ? address.port : port;
    console.log(`[http] listening on http://${host}:${boundPort} (POST /runs)`);
  });

  let shuttingDown = false;
  const shutdown = (signal: string): void => {
    if (shuttingDown) {
      return;
    }
    shuttingDown = true;

    console.log(`[http] received ${signal}; shutting down.`);
    server.close(() => {
      process.exit(0);
    });
  };

  process.once("SIGINT", () => shutdown("SIGINT"));
  process.once("SIGTERM", () => shutdown("SIGTERM"));

  return server;
}

const isEntrypoint =
  process.argv[1] !== undefined && fileURLToPath(import.meta.url) === process.argv[1];
if (isEntrypoint) {
  startServer();
}
