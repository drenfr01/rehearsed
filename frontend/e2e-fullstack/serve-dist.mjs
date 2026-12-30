import { createReadStream, existsSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DIST_DIR = path.resolve(__dirname, '../dist/frontend/browser');
const HOST = process.env['E2E_FRONTEND_HOST'] ?? '127.0.0.1';
const PORT = Number(process.env['E2E_FRONTEND_PORT'] ?? '4201');

const MIME_TYPES = {
  '.css': 'text/css; charset=utf-8',
  '.html': 'text/html; charset=utf-8',
  '.ico': 'image/x-icon',
  '.jpeg': 'image/jpeg',
  '.jpg': 'image/jpeg',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.webp': 'image/webp',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
};

if (!existsSync(path.join(DIST_DIR, 'index.html'))) {
  console.error(`Built Angular bundle not found at ${DIST_DIR}. Run "npm run build:e2e" first.`);
  process.exit(1);
}

function resolveFilePath(rawUrl) {
  const cleanUrl = (rawUrl ?? '/').split('?', 1)[0];
  let decoded;
  try {
    decoded = decodeURIComponent(cleanUrl).replace(/^\/+/, '');
  } catch {
    return null;
  }
  const candidate = path.resolve(DIST_DIR, decoded);
  if (candidate !== DIST_DIR && !candidate.startsWith(`${DIST_DIR}${path.sep}`)) {
    return null;
  }
  if (existsSync(candidate) && statSync(candidate).isFile()) {
    return candidate;
  }
  if (path.extname(decoded)) {
    return null;
  }
  return path.join(DIST_DIR, 'index.html');
}

const server = createServer((req, res) => {
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    res.writeHead(405, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('Method Not Allowed');
    return;
  }
  const filePath = resolveFilePath(req.url);
  if (!filePath) {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('Not Found');
    return;
  }
  const ext = path.extname(filePath).toLowerCase();
  const contentType = MIME_TYPES[ext] ?? 'application/octet-stream';
  res.writeHead(200, { 'Content-Type': contentType, 'Cache-Control': 'no-cache' });
  if (req.method === 'HEAD') {
    res.end();
    return;
  }
  createReadStream(filePath).pipe(res);
});

server.listen(PORT, HOST, () => {
  console.log(`Serving built Angular app from ${DIST_DIR} on http://${HOST}:${PORT}`);
});
