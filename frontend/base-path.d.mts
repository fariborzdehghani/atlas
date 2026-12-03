export function normalizeBasePath(value?: string): string;
export function resolveBasePath(
  env: Record<string, string | undefined>,
): string;
export function buildEnvironment(): Record<string, string | undefined>;
