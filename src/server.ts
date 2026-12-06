import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { fileURLToPath } from "node:url";
import { runAgent, type FlakyRemediatorPayload, type FailureItem } from "./index.js";

const DEFAULT_PORT = 3000;
const DEFAULT_HOST = "0.0.0.0";
const MAX_BODY_BYTES = 10 * 1024 * 1024;

class HttpError extends Error {
  constructor(
    public readonly statusCode: number,
    message: string
  ) {
    super(message);
    this.name = "HttpError";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function parsePayload(value: unknown): FlakyRemediatorPayload {
  if (!isRecord(value)) {
    throw new HttpError(400, "Payload must be a JSON object.");
  }

  const { run_id, repository, commit, failures } = value;

  if (!isNonEmptyString(run_id)) {
    throw new HttpError(400, "Payload field 'run_id' must be a non-empty string.");
  }
  if (!isNonEmptyString(repository)) {
    throw new HttpError(400, "Payload field 'repository' must be a non-empty string.");
  }
  if (!isNonEmptyString(commit)) {
    throw new HttpError(400, "Payload field 'commit' must be a non-empty string.");
  }
  if (!Array.isArray(failures)) {
    throw new HttpError(400, "Payload field 'failures' must be an array.");
  }

  const parsedFailures: FailureItem[] = failures.map((failure, index) => {
    if (!isRecord(failure)) {
      throw new HttpError(400, `Payload field 'failures[${index}]' must be an object.`);
    }

    const { test, message, traceback } = failure;

    if (typeof test !== "string") {
      throw new HttpError(400, `Payload field 'failures[${index}].test' must be a string.`);
    }
    if (typeof message !== "string") {
      throw new HttpError(400, `Payload field 'failures[${index}].message' must be a string.`);
    }
    if (typeof traceback !== "string") {
      throw new HttpError(400, `Payload field 'failures[${index}].traceback' must be a string.`);
    }

    return { test, message, traceback };
  });

  return { run_id, repository, commit, failures: parsedFailures };
}

async function readRequestBody(req: IncomingMessage): Promise<string> {
  const chunks: Buffer[] = [];
  let totalBytes = 0;

  for await (const chunk of req) {
    const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    totalBytes += buffer.length;

    if (totalBytes > MAX_BODY_BYTES) {
      throw new HttpError(413, `Request body exceeds ${MAX_BODY_BYTES} bytes.`);
    }

    chunks.push(buffer);
  }

  return Buffer.concat(chunks).toString("utf8");
}

function sendJson(res: ServerResponse, statusCode: number, body: unknown): void {
  const payload = JSON.stringify(body);

  res.writeHead(statusCode, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(payload),
  });
  res.end(payload);
}

function scheduleRun(payload: FlakyRemediatorPayload): void {
  setImmediate(() => {
    runAgent(payload)
      .then(() => {
        console.log(`[agent] run ${payload.run_id} completed.`);
      })
      .catch((error: unknown) => {
        console.error(`[agent] run ${payload.run_id} failed.`, error);
      });
  });
}

async function handleRequest(req: IncomingMessage, res: ServerResponse): Promise<void> {
  const pathname = new URL(req.url ?? "/", "http://localhost").pathname;

  try {
    if (req.method === "GET" && pathname === "/health") {
      sendJson(res, 200, { status: "ok" });
      return;
    }

    if (pathname === "/" || pathname === "/runs") {
      if (req.method !== "POST") {
        res.setHeader("allow", "POST");
        sendJson(res, 405, { error: "Method not allowed." });
        return;
      }

      const rawBody = await readRequestBody(req);
      let body: unknown;

      try {
        body = rawBody.trim() ? JSON.parse(rawBody) : undefined;
      } catch {
        throw new HttpError(400, "Request body must be valid JSON.");
      }

      const payload = parsePayload(body);

      // Respond before starting the agent so the request completes immediately.
      sendJson(res, 202, { status: "accepted", run_id: payload.run_id });
      scheduleRun(payload);
      return;
    }

    sendJson(res, 404, { error: "Not found." });
  } catch (error) {
    if (error instanceof HttpError) {
      sendJson(res, error.statusCode, { error: error.message });
      return;
    }

    console.error("[http] request failed.", error);
    if (!res.headersSent) {
      sendJson(res, 500, { error: "Internal server error." });
    } else {
      res.end();
    }
  }
}

export function createHttpServer(): Server {
  return createServer((req, res) => {
    void handleRequest(req, res);
  });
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

  const server = createHttpServer();
  server.listen(port, host, () => {
    const address = server.address();
    const boundPort = typeof address === "object" && address ? address.port : port;
    console.log(`[http] listening on http://${host}:${boundPort} (POST /runs)`);
  });

  return server;
}

const isEntrypoint = process.argv[1] !== undefined && fileURLToPath(import.meta.url) === process.argv[1];
if (isEntrypoint) {
  startServer();
}
