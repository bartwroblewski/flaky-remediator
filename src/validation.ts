import type { RequestHandler } from "express";
import { z } from "zod";

export const failureSchema = z.object({
  test: z.string({ error: "must be a string" }),
  message: z.string({ error: "must be a string" }),
  traceback: z.string({ error: "must be a string" }),
});

export const runPayloadSchema = z.object({
  run_id: z.string({ error: "must be a string" }).trim().min(1, "must not be empty"),
  repository: z.string({ error: "must be a string" }).trim().min(1, "must not be empty"),
  commit: z.string({ error: "must be a string" }).trim().min(1, "must not be empty"),
  failures: z.array(failureSchema, { error: "must be an array" }),
});

export type RunPayload = z.infer<typeof runPayloadSchema>;

export function validateBody(schema: z.ZodType): RequestHandler {
  return (req, res, next) => {
    const result = schema.safeParse(req.body);

    if (!result.success) {
      const issue = result.error.issues[0];
      res.status(400).json({
        error: issue?.message ?? "Invalid request body.",
        path: issue?.path.join("."),
      });
      return;
    }

    req.body = result.data;
    next();
  };
}
