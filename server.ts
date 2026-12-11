import express, { type NextFunction, type Request, type Response } from 'express';
import { spawn, type ChildProcess } from 'node:child_process';
import fs from 'node:fs';
import type http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function loadLocalEnvFile(envPath: string): void {
  if (!fs.existsSync(envPath)) return;
  let content: string;
  try {
    content = fs.readFileSync(envPath, 'utf8');
  } catch {
    return;
  }

  for (const rawLine of content.split(/\r?\n/)) {
    const trimmed = rawLine.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const line = trimmed.startsWith('export ') ? trimmed.slice(7).trim() : trimmed;
    const eqIdx = line.indexOf('=');
    if (eqIdx <= 0) continue;

    const key = line.slice(0, eqIdx).trim();
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) continue;

    let value = line.slice(eqIdx + 1).trim();
    if (
      (value.startsWith('"') && value.endsWith('"') && value.length >= 2) ||
      (value.startsWith("'") && value.endsWith("'") && value.length >= 2)
    ) {
      value = value.slice(1, -1);
    } else {
      const commentIdx = value.indexOf(' #');
      if (commentIdx !== -1) {
        value = value.slice(0, commentIdx).trim();
      }
    }

    const existing = process.env[key];
    if (existing === undefined || existing.trim() === '') {
      process.env[key] = value;
    }
  }
}

loadLocalEnvFile(path.join(__dirname, '.env'));

function parseEnvStr(raw: string | undefined): string | undefined {
  if (!raw) return undefined;
  const trimmed = raw.trim();
  const lower = trimmed.toLowerCase();
  if (!trimmed || lower === 'not used' || lower === 'leave unset') return undefined;
  return trimmed;
}

function parseEnvInt(raw: string | undefined, fallback: number, minVal = 0): number {
  const cleaned = parseEnvStr(raw);
  if (!cleaned || !/^-?\d+$/.test(cleaned)) return fallback;
  const parsed = Number(cleaned);
  if (!Number.isSafeInteger(parsed) || parsed < minVal) return fallback;
  return parsed;
}

const PORT = parseEnvInt(process.env.PORT, 3000, 1);
const PYTHON_API_PORT = parseEnvInt(process.env.PYTHON_API_PORT, 8001, 1);
const PYTHON_API_URL = `http://127.0.0.1:${PYTHON_API_PORT}`;
const DIST_DIR = path.join(__dirname, 'dist');
const DIST_INDEX = path.join(DIST_DIR, 'index.html');
const IS_EXPLICIT_PROD =
  process.env.NODE_ENV === 'production' || process.env.npm_lifecycle_event === 'start';
const IS_PROD = IS_EXPLICIT_PROD && fs.existsSync(DIST_INDEX);

const MAX_BODY_BYTES = parseEnvInt(process.env.MAX_REQUEST_BODY_BYTES, 262144, 1024);
const MAX_BODY_LIMIT = `${MAX_BODY_BYTES}b`;
const RATE_LIMIT_WINDOW_MS = parseEnvInt(process.env.RATE_LIMIT_WINDOW_MS, 60000, 1000);
const RATE_LIMIT_MAX = parseEnvInt(process.env.RATE_LIMIT_MAX, 120, 0);
const RATE_LIMIT_WRITE_MAX = parseEnvInt(process.env.RATE_LIMIT_WRITE_MAX, 40, 0);
const PYTHON_PROXY_TIMEOUT_MS = parseEnvInt(process.env.PYTHON_PROXY_TIMEOUT_MS, 15000, 1000);
const MAX_CONSECUTIVE_RESTARTS = 8;

let pythonProc: ChildProcess | null = null;
let restartTimer: NodeJS.Timeout | null = null;
let shuttingDown = false;
let consecutiveFailures = 0;
let pythonReady = false;
let httpServer: http.Server | null = null;

function buildAllowedOrigins(): Set<string> {
  const origins = new Set<string>([
    'http://localhost:3000',
    'http://127.0.0.1:3000',
    `http://localhost:${PORT}`,
    `http://127.0.0.1:${PORT}`,
  ]);
  const appUrl = (parseEnvStr(process.env.APP_URL) || '').replace(/\/+$/, '');
  if (appUrl) origins.add(appUrl);
  const extra = parseEnvStr(process.env.ALLOWED_ORIGINS) || '';
  for (const raw of extra.split(',')) {
    const cleaned = raw.trim().replace(/\/+$/, '');
    const lower = cleaned.toLowerCase();
    if (cleaned && lower !== 'not used' && lower !== 'leave unset') origins.add(cleaned);
  }
  return origins;
}

const ALLOWED_ORIGINS = buildAllowedOrigins();

function isOriginAllowed(origin: string | undefined, req: Request): boolean {
  if (!origin) return true; // Non-browser / same-origin requests without Origin header
  const norm = origin.trim().replace(/\/+$/, '');
  if (ALLOWED_ORIGINS.has(norm)) return true;
  const forwardedHost = req.headers['x-forwarded-host'];
  const host = (Array.isArray(forwardedHost) ? forwardedHost[0] : forwardedHost) || req.headers.host || '';
  const cleanHost = String(host).trim();
  if (cleanHost && (norm === `https://${cleanHost}` || norm === `http://${cleanHost}`)) {
    return true;
  }
  return false;
}

interface RateBucket {
  timestamps: number[];
}

function createRateLimiter(maxRequests: number, windowMs: number) {
  const buckets = new Map<string, RateBucket>();
  return (req: Request, res: Response, next: NextFunction): void => {
    if (maxRequests <= 0) {
      next();
      return;
    }
    const now = Date.now();
    const cutoff = now - windowMs;
    const key = req.ip || req.socket.remoteAddress || 'unknown';
    let bucket = buckets.get(key);
    if (!bucket) {
      bucket = { timestamps: [] };
      buckets.set(key, bucket);
    }
    while (bucket.timestamps.length > 0 && bucket.timestamps[0] <= cutoff) {
      bucket.timestamps.shift();
    }
    if (bucket.timestamps.length >= maxRequests) {
      const retrySec = Math.max(1, Math.ceil((bucket.timestamps[0] + windowMs - now) / 1000));
      res.setHeader('Retry-After', String(retrySec));
      res.status(429).json({
        error: 'Too many requests, please try again later',
        code: 'RATE_LIMITED',
      });
      return;
    }
    bucket.timestamps.push(now);
    next();
  };
}

function schedulePythonRestart(): void {
  if (shuttingDown || restartTimer || pythonProc) return;
  consecutiveFailures += 1;
  if (consecutiveFailures > MAX_CONSECUTIVE_RESTARTS) {
    console.error('[python-api] Exceeded maximum consecutive restart attempts; holding off automatic restarts.');
    return;
  }
  const delayMs = Math.min(30000, 1000 * Math.pow(2, consecutiveFailures - 1));
  console.warn(`[python-api] Scheduling restart #${consecutiveFailures} in ${delayMs}ms`);
  restartTimer = setTimeout(() => {
    restartTimer = null;
    startPythonServer();
  }, delayMs);
}

function startPythonServer(): void {
  if (shuttingDown || pythonProc) return;
  if (restartTimer) {
    clearTimeout(restartTimer);
    restartTimer = null;
  }

  const defaultPythonBin = process.platform === 'win32' ? 'python' : 'python3';
  const pythonBin = parseEnvStr(process.env.PYTHON_BIN) || defaultPythonBin;
  const args = ['-m', 'latur_crop_project.api.main', '--host', '127.0.0.1', '--port', String(PYTHON_API_PORT)];
  const customDbPath = parseEnvStr(process.env.DB_PATH);
  if (customDbPath) {
    args.push('--db', customDbPath);
  }

  let child: ChildProcess;
  try {
    child = spawn(pythonBin, args, {
      cwd: __dirname,
      stdio: ['ignore', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
    });
  } catch (err) {
    console.error('[python-api] Failed to spawn Python process:', err instanceof Error ? err.message : 'spawn error');
    pythonProc = null;
    pythonReady = false;
    schedulePythonRestart();
    return;
  }

  pythonProc = child;

  child.stdout?.on('data', (chunk: Buffer) => {
    process.stdout.write(`[python-api] ${chunk.toString()}`);
  });
  child.stderr?.on('data', (chunk: Buffer) => {
    process.stderr.write(`[python-api] ${chunk.toString()}`);
  });

  child.on('error', (err) => {
    console.error(`[python-api] Process spawn error: ${err.message}`);
    if (pythonProc === child) {
      pythonProc = null;
      pythonReady = false;
    }
    schedulePythonRestart();
  });

  child.on('exit', (code, signal) => {
    console.warn(`[python-api] Exited (code=${code}, signal=${signal})`);
    if (pythonProc === child) {
      pythonProc = null;
      pythonReady = false;
    }
    if (!shuttingDown) {
      schedulePythonRestart();
    }
  });
}

async function waitForPythonHealth(timeoutMs = 10000): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (!pythonProc) {
      await new Promise((r) => setTimeout(r, 200));
      continue;
    }
    try {
      const res = await fetch(`${PYTHON_API_URL}/api/health`, {
        signal: AbortSignal.timeout(1500),
      });
      if (res.ok) {
        pythonReady = true;
        consecutiveFailures = 0;
        return true;
      }
    } catch {
      // retry shortly
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  return false;
}

async function shutdownGracefully(exitCode = 0): Promise<void> {
  if (shuttingDown) return;
  shuttingDown = true;

  if (restartTimer) {
    clearTimeout(restartTimer);
    restartTimer = null;
  }

  const closeHttp = new Promise<void>((resolve) => {
    if (!httpServer) {
      resolve();
      return;
    }
    httpServer.close(() => resolve());
    setTimeout(resolve, 2000).unref();
  });

  const proc = pythonProc;
  const closePython = new Promise<void>((resolve) => {
    if (!proc || proc.killed || proc.exitCode !== null) {
      resolve();
      return;
    }
    const killTimer = setTimeout(() => {
      if (proc.exitCode === null) {
        try {
          proc.kill('SIGKILL');
        } catch {
          // ignore
        }
      }
      resolve();
    }, 2500);

    proc.once('exit', () => {
      clearTimeout(killTimer);
      resolve();
    });
    try {
      proc.kill('SIGTERM');
    } catch {
      clearTimeout(killTimer);
      resolve();
    }
  });

  await Promise.all([closeHttp, closePython]);
  process.exit(exitCode);
}

process.on('SIGINT', () => {
  void shutdownGracefully(0);
});
process.on('SIGTERM', () => {
  void shutdownGracefully(0);
});

async function bootstrap(): Promise<void> {
  if (process.env.NODE_ENV === 'production' && !fs.existsSync(DIST_INDEX)) {
    throw new Error('Production startup aborted: dist/index.html is missing. Run "npm run build" before "npm start".');
  }

  startPythonServer();
  const ready = await waitForPythonHealth(10000);
  if (!ready) {
    console.warn('[server] Python API did not report ready within 10s; requests will return 503 until available.');
  }

  const app = express();
  app.set('trust proxy', 1);
  app.disable('x-powered-by');

  app.use((_req: Request, res: Response, next: NextFunction) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'strict-origin-when-cross-origin');
    next();
  });

  const apiReadLimiter = createRateLimiter(RATE_LIMIT_MAX, RATE_LIMIT_WINDOW_MS);
  const apiWriteLimiter = createRateLimiter(RATE_LIMIT_WRITE_MAX, RATE_LIMIT_WINDOW_MS);

  // Strict CORS guard for /api routes
  app.use('/api', (req: Request, res: Response, next: NextFunction) => {
    const origin = req.headers.origin;
    if (origin && !isOriginAllowed(origin, req)) {
      res.status(403).json({ error: 'Origin not allowed', code: 'CORS_FORBIDDEN' });
      return;
    }
    if (origin) {
      res.setHeader('Access-Control-Allow-Origin', origin.trim().replace(/\/+$/, ''));
      res.setHeader('Vary', 'Origin');
      res.setHeader('Access-Control-Allow-Methods', 'GET, POST, DELETE, OPTIONS');
      res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization, X-Farmer-Token');
    }
    if (req.method === 'OPTIONS') {
      res.status(204).end();
      return;
    }
    next();
  });

  app.use('/api', apiReadLimiter);
  app.use(['/api/soil-gap', '/api/soil-reports', '/api/market/refresh', '/api/sync/run', '/api/auth'], apiWriteLimiter);

  app.use('/api', express.json({ limit: MAX_BODY_LIMIT, strict: true }));

  // Handle body-parser errors (malformed JSON, payload too large) cleanly without stack traces
  app.use('/api', (err: unknown, _req: Request, res: Response, next: NextFunction) => {
    const bodyErr = err as { type?: string; status?: number };
    if (bodyErr?.type === 'entity.too.large' || bodyErr?.status === 413) {
      res.status(413).json({
        error: 'Request payload exceeds maximum allowed size',
        code: 'PAYLOAD_TOO_LARGE',
      });
      return;
    }
    if (bodyErr instanceof SyntaxError || bodyErr?.type === 'entity.parse.failed' || bodyErr?.status === 400) {
      res.status(400).json({
        error: 'Invalid JSON request body',
        code: 'INVALID_JSON',
      });
      return;
    }
    next(err);
  });

  // Proxy /api/* to Python Recommendation Engine API
  app.use('/api', async (req: Request, res: Response) => {
    if (!pythonProc) {
      res.status(503).json({
        error: 'Recommendation service is temporarily unavailable',
        code: 'BACKEND_UNAVAILABLE',
      });
      return;
    }

    const targetUrl = `${PYTHON_API_URL}${req.originalUrl}`;
    try {
      const headers: Record<string, string> = {};
      if (req.headers['content-type']) {
        headers['content-type'] = String(req.headers['content-type']);
      }
      if (req.headers.authorization) {
        headers.authorization = String(req.headers.authorization);
      }
      if (req.headers['x-farmer-token']) {
        headers['x-farmer-token'] = String(req.headers['x-farmer-token']);
      }
      if (req.headers.origin) {
        headers.origin = String(req.headers.origin);
      }
      const forwardedFor = req.ip || req.socket.remoteAddress;
      if (forwardedFor) {
        headers['x-forwarded-for'] = forwardedFor;
      }

      const hasBody = req.method !== 'GET' && req.method !== 'HEAD';
      const isBatchSyncRoute = req.path === '/sync/run' || req.path === '/market/refresh';
      const reqTimeoutMs = isBatchSyncRoute ? Math.max(PYTHON_PROXY_TIMEOUT_MS, 45000) : PYTHON_PROXY_TIMEOUT_MS;
      const upstream = await fetch(targetUrl, {
        method: req.method,
        headers,
        body: hasBody ? JSON.stringify(req.body ?? {}) : undefined,
        signal: AbortSignal.timeout(reqTimeoutMs),
      });

      if (req.path === '/health' && upstream.ok) {
        pythonReady = true;
        consecutiveFailures = 0;
      }

      const text = await upstream.text();
      res.status(upstream.status);
      const ct = upstream.headers.get('content-type');
      res.setHeader('Content-Type', ct || 'application/json; charset=utf-8');
      res.send(text);
    } catch (err) {
      pythonReady = false;
      const isTimeout = err instanceof Error && (err.name === 'TimeoutError' || err.name === 'AbortError');
      if (isTimeout) {
        res.status(504).json({
          error: 'Recommendation service timed out',
          code: 'BACKEND_TIMEOUT',
        });
        return;
      }
      res.status(503).json({
        error: 'Recommendation service is temporarily unavailable',
        code: 'BACKEND_UNAVAILABLE',
      });
    }
  });

  if (IS_PROD) {
    app.use(express.static(DIST_DIR));
    app.use((_req: Request, res: Response) => {
      res.sendFile(DIST_INDEX);
    });
  } else {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      server: {
        middlewareMode: true,
        hmr: false,
      },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  }

  // Final JSON-safe error fallback (never leaks stack traces)
  app.use((err: unknown, req: Request, res: Response, _next: NextFunction) => {
    console.error('[server] Unhandled error:', err instanceof Error ? err.message : 'Unknown error');
    if (res.headersSent) return;
    if (req.originalUrl.startsWith('/api')) {
      res.status(500).json({ error: 'Internal server error', code: 'INTERNAL_ERROR' });
      return;
    }
    res.status(500).send('Internal server error');
  });

  httpServer = app.listen(PORT, '0.0.0.0', () => {
    console.log(
      `Peek Mitra full-stack server running at http://0.0.0.0:${PORT} (mode=${IS_PROD ? 'production' : 'development'}, python_ready=${pythonReady})`
    );
  });
}

bootstrap().catch((err) => {
  console.error('Failed to start server:', err instanceof Error ? err.message : err);
  void shutdownGracefully(1);
});
