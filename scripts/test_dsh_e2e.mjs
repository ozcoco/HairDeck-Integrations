import { writeFileSync } from 'node:fs';
import path from 'node:path';
import { apply } from '../dsh-hairdeck/index.js';

const registered = [];
const ctx = {
  tools: { register(tool) { registered.push(tool); return () => {}; } },
  effect(fn) { return fn(); },
  logger: { info() {}, warn() {}, error() {} },
};
apply(ctx, {});
const t = Object.fromEntries(registered.map((x) => [x.name, x]));
const repo = process.env.HAIRDECK_REPO || 'D:/AI/HairDeck';
const image = process.env.HAIRDECK_TEST_IMAGE || path.join(repo, 'workspace', 'data', 'demo_examples', 'ex01.png');
const genStart = await t.hairdeck_generate.execute({ image, seed: 12345, variations: 1, steps: 50, cfg: 2, chains: true, colors: true, waitSeconds: 0 }, {});
console.log('generate start:', JSON.stringify(genStart.ok ? { ok: true, jobId: genStart.job.jobId, state: genStart.job.state } : genStart));
if (!genStart.ok) process.exit(2);
let gen = genStart;
while (gen.job.state === 'running') {
  gen = await t.hairdeck_job.execute({ action: 'wait', jobId: gen.job.jobId, timeoutSeconds: 60 }, {});
  console.log('generate wait:', gen.ok ? gen.job.state + ' timedOut=' + gen.timedOut + ' elapsed=' + gen.job.elapsedSeconds : JSON.stringify(gen));
}
writeFileSync(new URL('./test_dsh_e2e_gen.json', import.meta.url), JSON.stringify(gen, null, 2));
if (gen.job.state !== 'succeeded') { console.log('generate failed:', gen.job.error); console.log(gen.job.logTail); process.exit(3); }
console.log('generate outputs:', JSON.stringify(gen.job.outputs, null, 2));
console.log('timings:', JSON.stringify(gen.job.timings));
const list = await t.hairdeck_job.execute({ action: 'list', limit: 5 }, {});
console.log('list count:', list.count);
const vrStart = await t.hairdeck_vrm.execute({ jobId: gen.job.jobId, seed: 12345, render: false, waitSeconds: 0 }, {});
console.log('vrm start:', JSON.stringify(vrStart.ok ? { ok: true, jobId: vrStart.job.jobId, state: vrStart.job.state } : vrStart));
if (!vrStart.ok) process.exit(4);
let vrm = vrStart;
while (vrm.job.state === 'running') {
  vrm = await t.hairdeck_job.execute({ action: 'wait', jobId: vrm.job.jobId, timeoutSeconds: 60 }, {});
  console.log('vrm wait:', vrm.ok ? vrm.job.state + ' timedOut=' + vrm.timedOut + ' elapsed=' + vrm.job.elapsedSeconds : JSON.stringify(vrm));
}
writeFileSync(new URL('./test_dsh_e2e_vrm.json', import.meta.url), JSON.stringify(vrm, null, 2));
if (vrm.job.state !== 'succeeded') { console.log('vrm failed:', vrm.job.error); console.log(vrm.job.logTail); process.exit(5); }
console.log('vrm outputs:', JSON.stringify(vrm.job.outputs, null, 2));
