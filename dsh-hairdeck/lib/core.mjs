/**
 * dsh-hairdeck core service: wraps the standalone HairDeck install with durable,
 * single-concurrency background jobs. Node built-ins only; no host package imports.
 */
import {
  existsSync, statSync, mkdirSync, readdirSync, readFileSync, writeFileSync,
  renameSync, openSync, closeSync,
} from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { spawn, execFile } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { promisify } from 'node:util';

const execFileAsync = promisify(execFile);
const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);
const JOB_ID_RE = /^hd-[a-z0-9-]{8,80}$/i;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const errText = (e) => (e && e.message ? e.message : String(e));
const str = (v) => (typeof v === 'string' ? v : '');

export const PLUGIN_VERSION = '1.0.0';

/* ───────────────────────── configuration / service ───────────────────────── */

export function normalizeConfig(raw, env = process.env) {
  const c = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
  const e = env || process.env;
  const repoRoot = path.resolve(str(c.repoRoot).trim() || str(e.HAIRDECK_REPO).trim() || 'D:/AI/HairDeck');
  const win = process.platform === 'win32';
  let pythonPath = str(c.pythonPath).trim() || (win ? path.join(repoRoot, '.venv', 'Scripts', 'python.exe') : path.join(repoRoot, '.venv', 'bin', 'python'));
  if (!path.isAbsolute(pythonPath)) pythonPath = path.resolve(repoRoot, pythonPath);
  const workspaceRoot = path.resolve(str(c.workspaceRoot).trim() || str(e.HAIRDECK_WORKSPACE_ROOT).trim() || path.join(repoRoot, 'workspace'));
  const outputRoot = path.resolve(str(c.outputRoot).trim() || str(e.HAIRDECK_DSH_OUTPUT).trim() || path.join(repoRoot, 'plugin_data', 'dsh'));
  const mc = Number(c.maxConcurrent);
  const maxConcurrent = Number.isFinite(mc) ? Math.max(1, Math.min(4, Math.trunc(mc))) : 1;
  return { repoRoot, pythonPath, workspaceRoot, outputRoot, maxConcurrent };
}

export function createHairDeckService(rawConfig, deps = {}) {
  const cfg = normalizeConfig(rawConfig, deps.env);
  return {
    cfg,
    live: new Map(),
    log: typeof deps.log === 'function' ? deps.log : () => {},
    disposed: false,
  };
}

/* ───────────────────────── small utilities ───────────────────────── */

function isPlainObject(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }
function isInt(v) { return typeof v === 'number' && Number.isFinite(v) && Math.trunc(v) === v; }

function readInt(value, name, def, min, max) {
  if (value === undefined || value === null) {
    if (def === undefined) return { ok: false, error: name + ' 是必填整数' };
    value = def;
  }
  if (typeof value === 'string' && value.trim() !== '') value = Number(value);
  if (!isInt(value)) return { ok: false, error: name + ' 必须是整数' };
  if (value < min || value > max) return { ok: false, error: name + ' 必须在 ' + min + ' 到 ' + max + ' 之间' };
  return { ok: true, value };
}

function readNumber(value, name, def, min, max) {
  if (value === undefined || value === null) value = def;
  if (typeof value === 'string' && value.trim() !== '') value = Number(value);
  if (typeof value !== 'number' || !Number.isFinite(value)) return { ok: false, error: name + ' 必须是数字' };
  if (value < min || value > max) return { ok: false, error: name + ' 必须在 ' + min + ' 到 ' + max + ' 之间' };
  return { ok: true, value };
}

function readBool(value, name, def) {
  if (value === undefined || value === null) return { ok: true, value: def };
  if (typeof value === 'boolean') return { ok: true, value };
  if (value === 'true' || value === 'false') return { ok: true, value: value === 'true' };
  return { ok: false, error: name + ' 必须是布尔值' };
}

function pad2(n) { return String(n).padStart(2, '0'); }

function tailOfFile(file, maxChars = 2000) {
  try { return readFileSync(file, 'utf8').slice(-maxChars); } catch { return ''; }
}

function readJsonSafe(file) {
  try { return JSON.parse(readFileSync(file, 'utf8')); } catch { return null; }
}

function writeJsonAtomic(file, value) {
  mkdirSync(path.dirname(file), { recursive: true });
  const tmp = file + '.' + process.pid + '.' + Date.now() + '.tmp';
  writeFileSync(tmp, JSON.stringify(value, null, 2), 'utf8');
  renameSync(tmp, file);
}

function isAlive(pid) {
  const p = Number(pid);
  if (!isInt(p) || p <= 0) return false;
  try { process.kill(p, 0); return true; } catch (e) { return e && e.code === 'EPERM'; }
}

function jobDirOf(service, id) { return path.join(service.cfg.outputRoot, 'jobs', id); }
function jobFileOf(service, id) { return path.join(jobDirOf(service, id), 'job.json'); }
function writeJob(service, job) {
  try { writeJsonAtomic(jobFileOf(service, job.id), job); }
  catch (e) { service.log('write job failed: ' + errText(e)); }
}

function readAllJobRecords(service) {
  const dir = path.join(service.cfg.outputRoot, 'jobs');
  let names = [];
  try {
    names = readdirSync(dir, { withFileTypes: true }).filter((d) => d.isDirectory()).map((d) => d.name);
  } catch { return []; }
  const jobs = [];
  for (const name of names.slice(0, 1000)) {
    if (!JOB_ID_RE.test(name)) continue;
    const j = readJsonSafe(path.join(dir, name, 'job.json'));
    if (j && j.id === name) jobs.push(j);
  }
  jobs.sort((a, b) => (Number(b.createdAt) || 0) - (Number(a.createdAt) || 0));
  return jobs;
}

/* ───────────────────────── environment inspection ───────────────────────── */

function findManagedBlender(cfg) {
  const root = path.join(cfg.workspaceRoot, 'third_party', 'blender');
  let entries = [];
  try { entries = readdirSync(root, { withFileTypes: true }); } catch { return null; }
  for (const d of entries) {
    if (!d.isDirectory() || !/^blender-/i.test(d.name)) continue;
    const exe = process.platform === 'win32' ? path.join(root, d.name, 'blender.exe') : path.join(root, d.name, 'blender');
    if (existsSync(exe)) return exe;
  }
  return null;
}

export function inspectEnvironment(service) {
  const cfg = service.cfg;
  const ws = cfg.workspaceRoot;
  const req = [
    ['script', path.join(cfg.repoRoot, 'scripts', 'image_to_hair.py')],
    ['python', cfg.pythonPath],
    ['imageModel', path.join(ws, 'ckpt', 'image_model', 'model.safetensors')],
    ['colorModel', path.join(ws, 'ckpt', 'color_model', 'model.safetensors')],
    ['chainModel', path.join(ws, 'ckpt', 'chain_model', 'model.safetensors')],
    ['cardVae', path.join(ws, 'ckpt', 'card_vae', 'model.safetensors')],
    ['birefnet', path.join(ws, 'third_party', 'weights', 'birefnet_matting', 'model.safetensors')],
    ['sam3', path.join(ws, 'third_party', 'weights', 'sam3', 'sam3.pt')],
    ['dinov3', path.join(ws, 'third_party', 'weights', 'dinov3', 'model.safetensors')],
  ];
  const checks = {};
  const missing = [];
  for (const [key, file] of req) {
    const ok = existsSync(file);
    checks[key] = ok;
    if (!ok) missing.push(key);
  }
  const blenderPath = findManagedBlender(cfg);
  checks.blender = Boolean(blenderPath);
  const coreReady = missing.length === 0;
  const missingForVrm = Array.from(new Set([...missing, ...(blenderPath ? [] : ['blender'])]));
  return {
    ready: coreReady,
    vrmReady: coreReady && Boolean(blenderPath),
    checks,
    missing,
    missingForVrm,
    blenderPath,
    paths: {
      repoRoot: cfg.repoRoot,
      pythonPath: cfg.pythonPath,
      workspaceRoot: cfg.workspaceRoot,
      outputRoot: cfg.outputRoot,
      jobsDir: path.join(cfg.outputRoot, 'jobs'),
    },
  };
}

async function queryGpu() {
  if (process.platform !== 'win32') return { available: false, reason: 'nvidia-smi query only enabled on Windows in this build' };
  try {
    const { stdout } = await execFileAsync('nvidia-smi', ['--query-gpu=name,memory.total,memory.free', '--format=csv,noheader,nounits'], { timeout: 5000, windowsHide: true });
    const line = String(stdout).split(/\r?\n/).map((s) => s.trim()).find(Boolean) || '';
    if (!line) return { available: false, reason: 'nvidia-smi returned no rows' };
    const parts = line.split(',').map((s) => s.trim());
    const totalMiB = Number(parts[1]);
    const freeMiB = Number(parts[2]);
    const gpu = { available: true, name: parts[0] || '', raw: line };
    if (Number.isFinite(totalMiB)) gpu.totalMiB = totalMiB;
    if (Number.isFinite(freeMiB)) gpu.freeMiB = freeMiB;
    return gpu;
  } catch (e) {
    return { available: false, reason: errText(e).slice(0, 200) };
  }
}

/* ───────────────────────── outputs / success validation ───────────────────────── */

function readSummaryEntry(job) {
  const sum = readJsonSafe(path.join(job.jobDir, 'summary.json'));
  if (!sum || typeof sum !== 'object') return null;
  if (sum[job.imageStem] && typeof sum[job.imageStem] === 'object') return sum[job.imageStem];
  for (const v of Object.values(sum)) if (v && typeof v === 'object') return v;
  return null;
}

function collectGenerateOutputs(job) {
  const resultDir = job.resultDir;
  if (!resultDir || !existsSync(resultDir)) throw new Error('结果目录不存在: ' + String(resultDir));
  const info = readJsonSafe(path.join(resultDir, 'info.json'));
  const samples = info && Array.isArray(info.samples) ? info.samples : [];
  const outputs = [];
  for (const seed of job.seeds || []) {
    const s = samples.find((x) => x && Number(x.seed) === Number(seed));
    const fileMap = {
      glb: 'hair_seed' + seed + '.glb',
      noheadGlb: 'hair_seed' + seed + '_nohead.glb',
      chainsGlb: 'hair_seed' + seed + '_chains.glb',
      noheadChainsGlb: 'hair_seed' + seed + '_nohead_chains.glb',
      cardsJson: 'cards_seed' + seed + '.json',
      chainsJson: 'chains_seed' + seed + '.json',
    };
    const v = { seed: Number(seed) };
    if (s) {
      if (Number.isFinite(Number(s.n_cards))) v.nCards = Number(s.n_cards);
      if (Number.isFinite(Number(s.n_chains))) v.nChains = Number(s.n_chains);
    }
    for (const [key, name] of Object.entries(fileMap)) {
      const p = path.join(resultDir, name);
      if (existsSync(p)) v[key] = p;
    }
    const prep = path.join(resultDir, 'prep.png');
    if (existsSync(prep)) v.prepPng = prep;
    if (!v.glb && !v.noheadGlb && !v.chainsGlb && !v.noheadChainsGlb) {
      throw new Error('seed ' + seed + ' 没有生成任何 GLB');
    }
    outputs.push(v);
  }
  if (outputs.length === 0) throw new Error('没有任何输出变体');
  return outputs;
}

function walkFiles(dir, out = [], depth = 0) {
  if (depth > 5) return out;
  let entries;
  try { entries = readdirSync(dir, { withFileTypes: true }); } catch { return out; }
  for (const d of entries) {
    if (d.isSymbolicLink()) continue;
    const p = path.join(dir, d.name);
    if (d.isDirectory()) walkFiles(p, out, depth + 1);
    else if (d.isFile()) out.push(p);
  }
  return out;
}

function collectVrmOutputs(job) {
  const resultDir = job.resultDir;
  if (!resultDir || !existsSync(resultDir)) throw new Error('结果目录不存在: ' + String(resultDir));
  const seed = Number(job.seed);
  const files = walkFiles(resultDir);
  const vrms = files.filter((f) => f.toLowerCase().endsWith('.vrm'));
  const direct = vrms.filter((f) => path.dirname(f) === resultDir);
  const seedRe = new RegExp('_seed' + seed + '\\.vrm$', 'i');
  const primary = direct.find((f) => seedRe.test(path.basename(f))) || vrms.find((f) => seedRe.test(path.basename(f))) || direct[0] || vrms[0];
  if (!primary) throw new Error('没有找到 VRM 文件');
  try { if (statSync(primary).size <= 0) throw new Error('VRM 文件为空'); } catch (e) { if (errText(e).includes('VRM 文件为空')) throw e; }
  const v = { seed, vrm: primary };
  const vdir = path.join(resultDir, 'vrm_seed' + seed);
  for (const [key, name] of [['infoJson', 'vrm_info.json'], ['checkJson', 'check.json']]) {
    const p = path.join(vdir, name);
    if (existsSync(p)) v[key] = p;
  }
  const renders = [];
  if (existsSync(vdir)) {
    try {
      for (const d of readdirSync(vdir, { withFileTypes: true })) {
        if (d.isFile() && /\.(png|jpe?g|webp)$/i.test(d.name)) renders.push(path.join(vdir, d.name));
      }
    } catch { /* 忽略 */ }
  }
  const renderRe = new RegExp('(^|[_-])seed' + seed + '[_.-].*\\.(png|jpe?g|webp)$', 'i');
  for (const f of files) {
    if (path.dirname(f) === resultDir && renderRe.test(path.basename(f))) renders.push(f);
  }
  if (renders.length) v.renders = Array.from(new Set(renders));
  if (vrms.length > 1) v.otherVrmFiles = vrms.filter((f) => f !== primary);
  return [v];
}

function collectOutputs(service, job) {
  if (job.type === 'generate') return collectGenerateOutputs(job);
  if (job.type === 'vrm') return collectVrmOutputs(job);
  throw new Error('未知任务类型: ' + String(job.type));
}

function finalizeSuccess(service, job) {
  if (job.type === 'generate') {
    const se = readSummaryEntry(job);
    if (se && se.ok === false) {
      const detail = String(se.message || se.status || 'unknown').slice(0, 500);
      throw new Error('HairDeck 报告生成失败: ' + detail);
    }
    job.outputs = collectGenerateOutputs(job);
    const info = readJsonSafe(path.join(job.resultDir, 'info.json'));
    if (info && info.timings && typeof info.timings === 'object') job.timings = info.timings;
  } else if (job.type === 'vrm') {
    job.outputs = collectVrmOutputs(job);
  } else {
    throw new Error('未知任务类型: ' + String(job.type));
  }
  job.state = 'succeeded';
  job.updatedAt = Date.now();
}

function describeFailure(service, job, code, signal) {
  let text = 'HairDeck 进程失败（退出码 ' + String(code) + (signal ? '，signal ' + signal : '') + '）';
  const se = readSummaryEntry(job);
  if (se && (se.message || se.status)) text += '：' + String(se.message || se.status).slice(0, 600);
  const lines = tailOfFile(job.logPath, 3000).split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
  const last = lines.length ? lines[lines.length - 1] : '';
  if (last) text += '；最后一行日志：' + last.slice(-700);
  return text.slice(0, 1800);
}

/* ───────────────────────── job state transitions ───────────────────────── */

function refreshJob(service, job) {
  if (!job || job.state !== 'running') return job;
  if (service.live.has(job.id)) return job;
  const pid = Number(job.pid);
  const now = Date.now();
  const age = now - (Number(job.updatedAt) || Number(job.createdAt) || 0);
  if (pid > 0 && isAlive(pid)) return job;
  if (!(pid > 0) && age < 5000) return job;
  if (pid > 0 && age < 1000) return job;
  const updated = Object.assign({}, job, { finishedAt: now, updatedAt: now });
  if (job.cancelRequested) {
    updated.state = 'cancelled';
    updated.error = '任务已取消';
  } else {
    try {
      finalizeSuccess(service, updated);
      updated.recovered = true;
    } catch (e) {
      updated.state = 'failed';
      updated.error = '后台进程已不在运行，任务未正常收尾（可能是 DSH 重启或进程被外部终止）：' + errText(e);
    }
  }
  writeJob(service, updated);
  return updated;
}

export function getJob(service, id) {
  if (typeof id !== 'string' || !JOB_ID_RE.test(id)) return null;
  const job = readJsonSafe(jobFileOf(service, id));
  if (!job || job.id !== id) return null;
  return refreshJob(service, job);
}

function refreshStaleJobs(service) {
  for (const j of readAllJobRecords(service)) {
    if (j.state === 'running' && !service.live.has(j.id)) refreshJob(service, j);
  }
}

function activeJobs(service) {
  return readAllJobRecords(service)
    .map((j) => (j.state === 'running' ? refreshJob(service, j) : j))
    .filter((j) => j.state === 'running');
}

export function listJobs(service, options = {}) {
  const raw = Number(options && options.limit);
  const limit = Number.isFinite(raw) ? Math.max(1, Math.min(50, Math.trunc(raw))) : 10;
  const jobs = readAllJobRecords(service).slice(0, limit).map((j) => (j.state === 'running' ? refreshJob(service, j) : j));
  return jobs;
}

function finalizeClosed(service, job, code, signal) {
  const entry = service.live.get(job.id);
  if (!entry || entry.finalized) return;
  entry.finalized = true;
  service.live.delete(job.id);
  job.exitCode = Number.isInteger(code) ? code : null;
  job.signal = signal || null;
  job.finishedAt = Date.now();
  job.updatedAt = job.finishedAt;
  try {
    if (job.cancelRequested) {
      job.state = 'cancelled';
      job.error = '任务已取消';
    } else if (code === 0) {
      try {
        finalizeSuccess(service, job);
      } catch (e) {
        job.state = 'failed';
        job.error = 'HairDeck 进程已结束但结果校验失败：' + errText(e);
      }
    } else {
      job.state = 'failed';
      job.error = describeFailure(service, job, code, signal);
    }
  } catch (e) {
    job.state = 'failed';
    job.error = '任务收尾异常：' + errText(e);
  }
  writeJob(service, job);
}

/* ───────────────────────── child process plumbing ───────────────────────── */

function childEnv(service, extra = {}) {
  const env = Object.assign({}, process.env, extra);
  env.PYTHONUTF8 = '1';
  env.PYTHONIOENCODING = 'utf-8';
  env.PYTHONUNBUFFERED = '1';
  env.HAIRDECK_ROOT = service.cfg.workspaceRoot;
  delete env.HAIRDECK_BLENDER;
  delete env.PYTHONPATH;
  delete env.HAIRDECK_FAST;
  if (extra && extra.HAIRDECK_FAST === '1') env.HAIRDECK_FAST = '1';
  return env;
}

function quoteArg(a) {
  const s = String(a);
  return /\s/.test(s) ? '"' + s.replace(/"/g, '\\"') + '"' : s;
}

function markFailed(service, job, text) {
  job.state = 'failed';
  job.error = text;
  job.finishedAt = Date.now();
  job.updatedAt = job.finishedAt;
  writeJob(service, job);
}

function spawnJob(service, job, args, extraEnv) {
  return new Promise((resolve) => {
    try {
      const header = '[dsh-hairdeck] ' + new Date().toISOString() + '\r\n[cmd] ' + service.cfg.pythonPath + ' ' + args.map(quoteArg).join(' ') + '\r\n\r\n';
      writeFileSync(job.logPath, header, 'utf8');
    } catch (e) {
      markFailed(service, job, '无法写任务日志：' + errText(e));
      resolve({ ok: false, error: errText(e) });
      return;
    }
    let fd;
    let child;
    try {
      fd = openSync(job.logPath, 'a');
      child = spawn(service.cfg.pythonPath, args, {
        cwd: service.cfg.repoRoot,
        env: childEnv(service, extraEnv || {}),
        stdio: ['ignore', fd, fd],
        windowsHide: true,
      });
    } catch (e) {
      try { if (fd !== undefined) closeSync(fd); } catch { /* 忽略 */ }
      markFailed(service, job, '无法启动 HairDeck 进程：' + errText(e));
      resolve({ ok: false, error: errText(e) });
      return;
    }
    try { if (fd !== undefined) closeSync(fd); } catch { /* 忽略 */ }

    const entry = { child, job, finalized: false };
    service.live.set(job.id, entry);
    let startSettled = false;
    const settle = (v) => { if (!startSettled) { startSettled = true; resolve(v); } };

    child.once('spawn', () => {
      job.pid = child.pid || null;
      job.updatedAt = Date.now();
      writeJob(service, job);
      settle({ ok: true });
    });
    child.once('error', (err) => {
      if (!entry.finalized) {
        entry.finalized = true;
        service.live.delete(job.id);
        markFailed(service, job, '无法启动 HairDeck 进程：' + errText(err));
      }
      settle({ ok: false, error: errText(err) });
    });
    child.on('close', (code, signal) => { finalizeClosed(service, job, code, signal); });
  });
}

/* ───────────────────────── public job projection ───────────────────────── */

export function publicJob(service, job, options = {}) {
  const now = Date.now();
  const p = {
    jobId: job.id,
    type: job.type,
    state: job.state,
    createdAt: job.createdAt,
    updatedAt: job.updatedAt,
    finishedAt: job.finishedAt || null,
    elapsedSeconds: Math.round((((job.finishedAt || now) - job.createdAt) / 1000) * 10) / 10,
    params: job.params || {},
    resultDir: job.resultDir || null,
    logPath: job.logPath || null,
    exitCode: job.exitCode === undefined ? null : job.exitCode,
    error: job.error || null,
    outputs: Array.isArray(job.outputs) ? job.outputs : [],
  };
  if (job.seeds) p.seeds = job.seeds;
  if (job.parentJobId) p.parentJobId = job.parentJobId;
  if (job.timings) p.timings = job.timings;
  if (job.recovered) p.recovered = true;
  if (job.cancelRequested && job.state === 'running') p.cancelRequested = true;
  const chars = Number(options.logChars);
  if (Number.isFinite(chars) && chars > 0) p.logTail = tailOfFile(job.logPath, Math.max(200, Math.min(12000, Math.trunc(chars))));
  else if (options.includeLog === true || job.state === 'failed') p.logTail = tailOfFile(job.logPath, 2000);
  return p;
}

/* ───────────────────────── tools backing API ───────────────────────── */

export async function getStatus(service) {
  refreshStaleJobs(service);
  const env = inspectEnvironment(service);
  const gpu = await queryGpu();
  const active = activeJobs(service);
  return {
    ok: true,
    plugin: '@local/dsh-hairdeck',
    version: PLUGIN_VERSION,
    ready: env.ready,
    vrmReady: env.vrmReady,
    checks: env.checks,
    missing: env.missing,
    missingForVrm: env.missingForVrm,
    blenderPath: env.blenderPath,
    paths: env.paths,
    maxConcurrent: service.cfg.maxConcurrent,
    gpu,
    activeJobIds: active.map((j) => j.id),
    activeJobs: active.map((j) => ({ jobId: j.id, type: j.type, createdAt: j.createdAt, pid: j.pid || null })),
    notes: [
      '生成使用独立 .venv；VRM 使用受管 Blender 4.2.23 与 VRM Add-on。',
      'DSH 与 ComfyUI 的 HairDeck 共用同一张 GPU，请勿同时运行两个生成任务。',
    ],
  };
}

function resolveImagePath(service, rawValue) {
  let image = rawValue.trim();
  if ((image.startsWith('"') && image.endsWith('"')) || (image.startsWith("'") && image.endsWith("'"))) image = image.slice(1, -1).trim();
  if (image === '~' || image.startsWith('~/') || image.startsWith('~\\')) image = path.join(os.homedir(), image.slice(1));
  if (path.isAbsolute(image)) return path.normalize(image);
  const cwdCandidate = path.resolve(process.cwd(), image);
  if (existsSync(cwdCandidate)) return cwdCandidate;
  return path.resolve(service.cfg.repoRoot, image);
}

function newJobId(service) {
  const d = new Date();
  const ts = String(d.getFullYear()) + pad2(d.getMonth() + 1) + pad2(d.getDate()) + '-' + pad2(d.getHours()) + pad2(d.getMinutes()) + pad2(d.getSeconds());
  for (let i = 0; i < 20; i++) {
    const id = 'hd-' + ts + '-' + randomBytes(2).toString('hex');
    if (!existsSync(jobDirOf(service, id))) return id;
  }
  throw new Error('无法分配新的任务 id');
}

export async function startGenerate(service, args = {}) {
  const a = isPlainObject(args) ? args : {};
  if (typeof a.image !== 'string' || !a.image.trim()) return { ok: false, error: 'image 必填：请给出人物图片的路径（推荐绝对路径，PNG/JPG 等）' };
  const imagePath = resolveImagePath(service, a.image);
  try {
    if (!statSync(imagePath).isFile()) return { ok: false, error: '输入图片不是文件：' + imagePath };
  } catch {
    return { ok: false, error: '输入图片不存在：' + imagePath };
  }
  const seedR = readInt(a.seed, 'seed', 0, 0, 2147483647);
  if (!seedR.ok) return seedR;
  const varR = readInt(a.variations, 'variations', 1, 1, 4);
  if (!varR.ok) return varR;
  const stepsR = readInt(a.steps, 'steps', 50, 1, 200);
  if (!stepsR.ok) return stepsR;
  const cfgR = readNumber(a.cfg, 'cfg', 2.0, 1, 10);
  if (!cfgR.ok) return cfgR;
  const chainsR = readBool(a.chains, 'chains', true);
  if (!chainsR.ok) return chainsR;
  const colorsR = readBool(a.colors, 'colors', true);
  if (!colorsR.ok) return colorsR;
  const fastR = readBool(a.fast, 'fast', false);
  if (!fastR.ok) return fastR;
  const waitR = readInt(a.waitSeconds, 'waitSeconds', 0, 0, 600);
  if (!waitR.ok) return waitR;

  const env = inspectEnvironment(service);
  if (!env.ready) {
    return { ok: false, error: 'HairDeck 环境未就绪，缺少：' + env.missing.join(', '), missing: env.missing, hint: '先调用 hairdeck_status 查看各路径。' };
  }
  refreshStaleJobs(service);
  const active = activeJobs(service);
  if (active.length >= service.cfg.maxConcurrent) {
    const busy = active[0];
    return {
      ok: false,
      error: 'HairDeck 正忙：任务 ' + busy.id + ' 仍在运行。请先 hairdeck_job(action="wait") 或 cancel，不要同时启动第二个生成任务。',
      activeJobId: busy.id,
      activeJobIds: active.map((j) => j.id),
    };
  }

  const seed = seedR.value;
  const variations = varR.value;
  const steps = stepsR.value;
  const cfg = cfgR.value;
  const chains = chainsR.value;
  const colors = colorsR.value;
  const fast = fastR.value;
  const waitSeconds = waitR.value;
  const imageStem = path.basename(imagePath, path.extname(imagePath)) || 'image';
  const seeds = Array.from({ length: variations }, (_, i) => seed + i);
  const id = newJobId(service);
  const jobDir = jobDirOf(service, id);
  mkdirSync(jobDir, { recursive: true });
  const job = {
    version: 1,
    id,
    type: 'generate',
    state: 'running',
    createdAt: Date.now(),
    updatedAt: Date.now(),
    finishedAt: null,
    pid: null,
    exitCode: null,
    signal: null,
    error: null,
    cancelRequested: false,
    image: imagePath,
    imageStem,
    seeds,
    params: { image: imagePath, seed, variations, steps, cfg, chains, colors, fast },
    jobDir,
    resultDir: path.join(jobDir, imageStem),
    logPath: path.join(jobDir, 'hairdeck.log'),
    outputs: [],
  };
  const cli = path.join(service.cfg.repoRoot, 'scripts', 'image_to_hair.py');
  const argv = [cli, imagePath, '--out', jobDir, '--seed', String(seed), '--n', String(variations), '--steps', String(steps), '--cfg', String(cfg)];
  if (!chains) argv.push('--no-chains');
  if (!colors) argv.push('--no-colors');
  writeJob(service, job);
  const started = await spawnJob(service, job, argv, fast ? { HAIRDECK_FAST: '1' } : {});
  if (!started.ok) {
    const current = getJob(service, id) || job;
    return { ok: false, error: '无法启动 HairDeck 进程：' + started.error, job: publicJob(service, current, { includeLog: true }) };
  }
  let current = getJob(service, id) || job;
  let timedOut = false;
  if (waitSeconds > 0) {
    const w = await waitForJob(service, id, waitSeconds);
    timedOut = w.timedOut;
    if (w.job) current = w.job;
  }
  const result = { ok: true, job: publicJob(service, current) };
  if (waitSeconds > 0) result.timedOut = timedOut;
  return result;
}

export async function waitForJob(service, jobId, timeoutSeconds = 30) {
  if (typeof jobId !== 'string' || !JOB_ID_RE.test(jobId)) return { job: null, timedOut: false };
  const total = Math.max(0, Math.min(600, Number(timeoutSeconds) || 0));
  const deadline = Date.now() + total * 1000;
  let job = getJob(service, jobId);
  for (;;) {
    if (!job) return { job: null, timedOut: false };
    if (TERMINAL.has(job.state)) return { job, timedOut: false };
    const left = deadline - Date.now();
    if (left <= 0) return { job, timedOut: true };
    await sleep(Math.min(300, left));
    job = getJob(service, jobId);
  }
}

async function killTree(service, pid) {
  if (!isAlive(pid)) return;
  try {
    if (process.platform === 'win32') {
      await execFileAsync('taskkill', ['/PID', String(pid), '/T', '/F'], { timeout: 8000, windowsHide: true });
    } else {
      process.kill(pid, 'SIGTERM');
    }
  } catch (e) {
    service.log('killTree pid ' + pid + ': ' + errText(e));
  }
}

export async function cancelJob(service, jobId) {
  if (typeof jobId !== 'string' || !JOB_ID_RE.test(jobId)) return { ok: false, error: '需要有效的 jobId' };
  let job = getJob(service, jobId);
  if (!job) return { ok: false, error: '未找到任务：' + jobId };
  if (TERMINAL.has(job.state)) return { ok: true, job };
  const entry = service.live.get(jobId);
  const target = entry ? entry.job : job;
  target.cancelRequested = true;
  target.updatedAt = Date.now();
  writeJob(service, target);
  const pid = Number(target.pid);
  if (pid > 0) await killTree(service, pid);
  let cur = getJob(service, jobId);
  const until = Date.now() + 4000;
  while (cur && cur.state === 'running' && Date.now() < until) {
    await sleep(200);
    cur = getJob(service, jobId);
  }
  if (cur && cur.state === 'running') {
    const e2 = service.live.get(jobId);
    if (e2) { e2.finalized = true; service.live.delete(jobId); }
    cur.cancelRequested = true;
    cur.state = 'cancelled';
    cur.error = '任务已取消（未能确认子进程退出）';
    cur.finishedAt = Date.now();
    cur.updatedAt = cur.finishedAt;
    writeJob(service, cur);
  }
  return { ok: true, job: cur };
}

export async function startVrm(service, args = {}) {
  const a = isPlainObject(args) ? args : {};
  if (typeof a.jobId !== 'string' || !a.jobId.trim()) return { ok: false, error: 'jobId 必填：先生成一个成功的生成任务' };
  const parent = getJob(service, a.jobId.trim());
  if (!parent) return { ok: false, error: '未找到父任务：' + a.jobId };
  if (parent.type !== 'generate') return { ok: false, error: '父任务 ' + parent.id + ' 不是生成任务（type=' + parent.type + '）' };
  if (parent.state !== 'succeeded') return { ok: false, error: '父任务 ' + parent.id + ' 当前状态为 ' + parent.state + '，需要先生成成功' };
  const seedR = readInt(a.seed, 'seed', undefined, 0, 2147483647);
  if (!seedR.ok) return seedR;
  const seed = seedR.value;
  const renderR = readBool(a.render, 'render', false);
  if (!renderR.ok) return renderR;
  const waitR = readInt(a.waitSeconds, 'waitSeconds', 0, 0, 600);
  if (!waitR.ok) return waitR;
  const render = renderR.value;
  const waitSeconds = waitR.value;
  const variant = Array.isArray(parent.outputs) ? parent.outputs.find((v) => Number(v.seed) === seed) : null;
  if (!variant) return { ok: false, error: '父任务 ' + parent.id + ' 没有 seed ' + seed + ' 的输出；可用 seeds: ' + String(parent.seeds || '[]') };
  if (!variant.chainsJson) return { ok: false, error: 'seed ' + seed + ' 没有 chains JSON（生成时 chains=false）；VRM 导出需要发束骨链数据，请用 chains=true 重新生成。' };

  const env = inspectEnvironment(service);
  if (!env.vrmReady) {
    return { ok: false, error: 'VRM 导出环境未就绪，缺少：' + env.missingForVrm.join(', '), missingForVrm: env.missingForVrm, hint: '受管 Blender 4.2.23 与 VRM Add-on 在 workspace/third_party/blender 下；先调用 hairdeck_status。' };
  }
  refreshStaleJobs(service);
  const active = activeJobs(service);
  if (active.length >= service.cfg.maxConcurrent) {
    const busy = active[0];
    return { ok: false, error: 'HairDeck 正忙：任务 ' + busy.id + ' 仍在运行。请先等待或取消。', activeJobId: busy.id, activeJobIds: active.map((j) => j.id) };
  }

  const id = newJobId(service);
  const jobDir = jobDirOf(service, id);
  mkdirSync(jobDir, { recursive: true });
  const job = {
    version: 1,
    id,
    type: 'vrm',
    state: 'running',
    createdAt: Date.now(),
    updatedAt: Date.now(),
    finishedAt: null,
    pid: null,
    exitCode: null,
    signal: null,
    error: null,
    cancelRequested: false,
    parentJobId: parent.id,
    image: parent.image || null,
    imageStem: parent.imageStem || null,
    seed,
    seeds: [seed],
    params: { jobId: parent.id, seed, render },
    jobDir,
    resultDir: parent.resultDir || path.join(parent.jobDir || jobDirOf(service, parent.id), parent.imageStem || ''),
    logPath: path.join(jobDir, 'hairdeck.log'),
    outputs: [],
  };
  const argv = ['-m', 'hairdeck.vrm.export', job.resultDir, String(seed), 'vrm'];
  if (!render) argv.push('--no-render');
  writeJob(service, job);
  const started = await spawnJob(service, job, argv, {});
  if (!started.ok) {
    const current = getJob(service, id) || job;
    return { ok: false, error: '无法启动 HairDeck VRM 导出：' + started.error, job: publicJob(service, current, { includeLog: true }) };
  }
  let current = getJob(service, id) || job;
  let timedOut = false;
  if (waitSeconds > 0) {
    const w = await waitForJob(service, id, waitSeconds);
    timedOut = w.timedOut;
    if (w.job) current = w.job;
  }
  const result = { ok: true, job: publicJob(service, current) };
  if (waitSeconds > 0) result.timedOut = timedOut;
  return result;
}
