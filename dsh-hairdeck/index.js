/**
 * dsh-hairdeck — host-only DSH plugin exposing the locally installed HairDeck
 * capabilities as agent tools. Registers raw ToolDefinition objects; no
 * @deepseek-ai package is imported at runtime.
 */
import { mkdirSync, appendFileSync } from 'node:fs';
import path from 'node:path';
import {
  createHairDeckService, getStatus, startGenerate, waitForJob, cancelJob,
  getJob, listJobs, publicJob, startVrm, PLUGIN_VERSION,
} from './lib/core.mjs';

export const name = 'hairdeck';
export const inject = ['tools'];

const textOutput = {
  schema: { type: 'object', properties: {}, additionalProperties: true },
  render: (_args, value) => [{
    type: 'text',
    text: typeof value === 'string' ? value : JSON.stringify(value, null, 2),
  }],
};

const emptyParams = { type: 'object', properties: {}, additionalProperties: false };

const generateParams = {
  type: 'object',
  properties: {
    image: { type: 'string', description: '输入人物图路径（PNG/JPG/WebP 等）。推荐绝对路径；相对路径先按当前目录、再按 HairDeck 仓库根目录解析。' },
    seed: { type: 'integer', minimum: 0, maximum: 2147483647, description: '基础随机种子，默认 0；variations 个变体使用 seed..seed+variations-1。' },
    variations: { type: 'integer', minimum: 1, maximum: 4, description: '生成变体数（1–4，默认 1）；每个变体约多耗一份生成时间。' },
    steps: { type: 'integer', minimum: 1, maximum: 200, description: '采样步数（默认 50）。' },
    cfg: { type: 'number', minimum: 1, maximum: 10, description: 'CFG 强度（默认 2.0）。' },
    chains: { type: 'boolean', description: '是否生成发束骨链（默认 true，会生成 chains JSON 与 _chains.glb；关闭更快但之后不能导出 VRM）。' },
    colors: { type: 'boolean', description: '是否为发卡上色（默认 true）。' },
    fast: { type: 'boolean', description: '快速采样（给子进程设 HAIRDECK_FAST=1；默认 false，质量较低）。' },
    waitSeconds: { type: 'integer', minimum: 0, maximum: 600, description: '启动后最多在本次调用中等待的秒数（默认 0=立即返回 jobId；最多 600）。' },
  },
  required: ['image'],
  additionalProperties: false,
};

const jobParams = {
  type: 'object',
  properties: {
    action: { type: 'string', enum: ['status', 'wait', 'cancel', 'list'], description: 'status=读单个任务；wait=阻塞等终态；cancel=取消；list=最近任务。' },
    jobId: { type: 'string', description: 'action=status/wait/cancel 必填。由 hairdeck_generate 或 hairdeck_vrm 返回（hd-...）。' },
    timeoutSeconds: { type: 'integer', minimum: 0, maximum: 600, description: 'action=wait 的最长等待秒数，默认 60；超时返回 timedOut:true 且 job.state=running。' },
    limit: { type: 'integer', minimum: 1, maximum: 50, description: 'action=list 的返回条数，默认 10。' },
    includeLog: { type: 'boolean', description: '是否在 status/wait 结果里附带 logTail 尾部日志；失败任务总是附带。' },
  },
  required: ['action'],
  additionalProperties: false,
};

const vrmParams = {
  type: 'object',
  properties: {
    jobId: { type: 'string', description: '一个成功的 hairdeck_generate 任务 id（必须 chains=true 且该 seed 有 chains JSON）。' },
    seed: { type: 'integer', minimum: 0, maximum: 2147483647, description: '要导出哪一个 seed 的变体（必须属于父任务的 outputs）。' },
    render: { type: 'boolean', description: '是否额外渲染预览（默认 false=仅导出，更快更稳；true 时不传 --no-render）。' },
    waitSeconds: { type: 'integer', minimum: 0, maximum: 600, description: '启动后最多在本次调用中等待的秒数（默认 0=立即返回新的 VRM jobId）。' },
  },
  required: ['jobId', 'seed'],
  additionalProperties: false,
};

export function apply(ctx, config = {}) {
  let service;
  const log = (message) => {
    try {
      const root = service && service.cfg ? service.cfg.outputRoot : '';
      if (root) {
        mkdirSync(root, { recursive: true });
        appendFileSync(path.join(root, 'dsh-hairdeck.log'), '[' + new Date().toISOString() + '] ' + String(message) + String.fromCharCode(10));
      }
    } catch { /* 日志写失败不能影响插件 */ }
    try { if (ctx && ctx.logger && typeof ctx.logger.info === 'function') ctx.logger.info('dsh-hairdeck: ' + String(message)); } catch { /* 忽略 */ }
  };
  service = createHairDeckService(config, { log });
  log('plugin ' + PLUGIN_VERSION + ' apply; repoRoot=' + service.cfg.repoRoot + '; outputRoot=' + service.cfg.outputRoot);

  const err = (message) => ({ ok: false, error: message });

  const tools = [
    {
      name: 'hairdeck_status',
      description: '只读检查本机 HairDeck 安装是否可用：Python、权重文件、受管 Blender、GPU 显存、当前活跃的 HairDeck 后台任务。返回 ready（能否生成）与 vrmReady（能否导出 VRM）、missing/missingForVrm、各路径。不加载模型、不占显存。生成前或排查显存/缺文件时先调用。',
      parameters: emptyParams,
      output: textOutput,
      async execute() {
        try { return await getStatus(service); }
        catch (e) { log('hairdeck_status failed: ' + String(e && e.message ? e.message : e)); return err('hairdeck_status 内部错误：' + String(e && e.message ? e.message : e)); }
      },
    },
    {
      name: 'hairdeck_generate',
      description: '用本地 HairDeck 把一张人物图变成风格化发丝卡片（hair cards）3D 模型：后台启动官方独立 CLI，默认立即返回 jobId；生成通常约 15–90 秒（首次加载更久）。同一时刻只允许一个 HairDeck 任务；与 ComfyUI 的 HairDeck 共用 8GB GPU，勿并行。用 hairdeck_job(action="wait") 等结果；成功后 job.outputs[] 给出每个 seed 的 GLB 与 JSON 绝对路径（glb=含头部代理；noheadGlb=无头；chainsGlb/noheadChainsGlb=带骨链、供 Blender/VRM 使用）。不要重复提交同一张图。',
      parameters: generateParams,
      output: textOutput,
      async execute(args) {
        try { return await startGenerate(service, args || {}); }
        catch (e) { log('hairdeck_generate failed: ' + String(e && e.message ? e.message : e)); return err('hairdeck_generate 内部错误：' + String(e && e.message ? e.message : e)); }
      },
    },
    {
      name: 'hairdeck_job',
      description: '管理 HairDeck 后台任务。action=status 读单个任务的 state/输出/错误；wait 最多等 timeoutSeconds 到终态（超时 timedOut:true）；cancel 终止任务子进程树；list 列最近任务。状态只有 running / succeeded / failed / cancelled。成功结果在 job.outputs（GLB/JSON 绝对路径；nCards、nChains）；失败时带 error 与 logTail；用 resultDir/logPath 定位完整文件与日志。',
      parameters: jobParams,
      output: textOutput,
      async execute(args) {
        try {
          const a = args && typeof args === 'object' ? args : {};
          const action = String(a.action || '');
          if (action === 'list') {
            const jobs = listJobs(service, { limit: a.limit === undefined ? 10 : a.limit });
            return { ok: true, count: jobs.length, jobs: jobs.map((j) => publicJob(service, j, { includeLog: false })) };
          }
          if (action === 'status') {
            if (!a.jobId) return err('action=status 需要 jobId');
            const job = getJob(service, String(a.jobId));
            if (!job) return err('未找到任务：' + String(a.jobId));
            return { ok: true, job: publicJob(service, job, { includeLog: a.includeLog === true }) };
          }
          if (action === 'wait') {
            if (!a.jobId) return err('action=wait 需要 jobId');
            const timeout = a.timeoutSeconds === undefined ? 60 : a.timeoutSeconds;
            const w = await waitForJob(service, String(a.jobId), timeout);
            if (!w.job) return err('未找到任务：' + String(a.jobId));
            return { ok: true, timedOut: w.timedOut, job: publicJob(service, w.job, { includeLog: a.includeLog === true }) };
          }
          if (action === 'cancel') {
            if (!a.jobId) return err('action=cancel 需要 jobId');
            const r = await cancelJob(service, String(a.jobId));
            if (!r.ok) return r;
            return { ok: true, job: publicJob(service, r.job, { includeLog: a.includeLog === true }) };
          }
          return err('未知 action：' + action + '（可用 status / wait / cancel / list）');
        } catch (e) { log('hairdeck_job failed: ' + String(e && e.message ? e.message : e)); return err('hairdeck_job 内部错误：' + String(e && e.message ? e.message : e)); }
      },
    },
    {
      name: 'hairdeck_vrm',
      description: '把已成功的 HairDeck 生成任务的某个 seed 头发通过头发卡+骨链、受管 Blender 4.2.23 与 VRM Add-on 导出为 VRM 0.x 角色（后台任务）。返回新的 VRM jobId（带 parentJobId）；用 hairdeck_job(action="wait"/"status") 查该新任务。默认 render=false 仅导出（--no-render，推荐）；render=true 额外渲染预览。成功后 job.outputs[0].vrm 是主 VRM 绝对路径；VRM 任务不重新生成头发。导出前请先确认 hairdeck_status 的 vrmReady 为 true。',
      parameters: vrmParams,
      output: textOutput,
      async execute(args) {
        try { return await startVrm(service, args || {}); }
        catch (e) { log('hairdeck_vrm failed: ' + String(e && e.message ? e.message : e)); return err('hairdeck_vrm 内部错误：' + String(e && e.message ? e.message : e)); }
      },
    },
  ];

  for (const tool of tools) {
    if (typeof ctx.effect === 'function') ctx.effect(() => ctx.tools.register(tool), 'dsh-hairdeck: tool ' + tool.name);
    else ctx.tools.register(tool);
  }
  if (typeof ctx.effect === 'function') {
    ctx.effect(() => () => { service.disposed = true; log('plugin disposed (running child processes, if any, are left to finish)'); }, 'dsh-hairdeck: dispose');
  }
}
