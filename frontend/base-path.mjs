import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { parseEnv } from "node:util";

export function normalizeBasePath(value = "") {
  const path = value.replace(/\/+$/, "");
  if (
    path &&
    (!/^(?:\/[A-Za-z0-9._~-]+)+$/.test(path) ||
      path.split("/").some((part) => part === "." || part === ".."))
  )
    throw new Error(
      "Base path must contain URL-safe segments without empty or dot segments",
    );
  return path;
}

export function resolveBasePath(env) {
  const candidates = [];
  if (env.RAG_PUBLIC_URL) {
    const url = new URL(env.RAG_PUBLIC_URL);
    if (
      !["http:", "https:"].includes(url.protocol) ||
      url.username ||
      url.password ||
      url.search ||
      url.hash
    )
      throw new Error("RAG_PUBLIC_URL must be an HTTP(S) application URL");
    // WHATWG URL normalizes dot segments; validate the original path first.
    const rawPath =
      env.RAG_PUBLIC_URL.match(/^https?:\/\/[^/?#]+(\/[^?#]*)?$/i)?.[1] || "";
    candidates.push(normalizeBasePath(rawPath));
  }
  for (const key of ["RAG_BASE_PATH", "NEXT_PUBLIC_BASE_PATH"])
    if (env[key] !== undefined) candidates.push(normalizeBasePath(env[key]));
  if (new Set(candidates).size > 1)
    throw new Error(
      "RAG_PUBLIC_URL, RAG_BASE_PATH and NEXT_PUBLIC_BASE_PATH must have matching paths",
    );
  return candidates[0] || "";
}

// Read the canonical checkout configuration without exposing provider secrets.
// Staged builds can name the original file without copying it into the stage.
export function buildEnvironment() {
  const file =
    process.env.RAG_CONFIG_FILE ||
    fileURLToPath(new URL("../.env", import.meta.url));
  const saved = existsSync(file) ? parseEnv(readFileSync(file, "utf8")) : {};
  return { ...saved, ...process.env };
}
