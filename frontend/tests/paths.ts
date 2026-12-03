export const basePath = (process.env.RAG_BASE_PATH || "").replace(/\/+$/, "");
export const appPath = (path: string) => basePath + path;
