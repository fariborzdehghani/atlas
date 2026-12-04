import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { normalizeBasePath } from "../base-path.mjs";
const base = normalizeBasePath(process.env.RAG_BASE_PATH || "");
const root = path.resolve("out");
http
  .createServer((req, res) => {
    const pathname = new URL(req.url, "http://localhost").pathname;
    if (base && pathname !== base && !pathname.startsWith(base + "/")) {
      res.writeHead(404).end(); return;
    }
    let file = path.resolve(
      root,
      "." + decodeURIComponent(pathname.slice(base.length) || "/"),
    );
    if (file !== root && !file.startsWith(root + path.sep)) {
      res.writeHead(403).end();
      return;
    }
    if (fs.existsSync(file) && fs.statSync(file).isDirectory())
      file = path.join(file, "index.html");
    if (!fs.existsSync(file)) {
      res.writeHead(404).end();
      return;
    }
    const types = {
      ".html": "text/html",
      ".js": "text/javascript",
      ".css": "text/css",
      ".woff2": "font/woff2",
      ".jpg": "image/jpeg",
      ".webp": "image/webp",
      ".png": "image/png",
      ".txt": "text/plain",
      ".json": "application/json",
    };
    res.writeHead(200, {
      "Content-Type": types[path.extname(file)] || "application/octet-stream",
    });
    fs.createReadStream(file).pipe(res);
  })
  .listen(3177, "127.0.0.1");
