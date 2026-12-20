import { apply } from '../dsh-hairdeck/index.js';

const registered = [];
const effects = [];
const ctx = {
  tools: { register(tool) { registered.push(tool); return () => {}; } },
  effect(fn, label) { const dispose = fn(); effects.push({ label, dispose }); return dispose; },
  logger: { info() {}, warn() {}, error() {} },
};
apply(ctx, {});
console.log('registered:', registered.map((t) => t.name).join(', '));
if (registered.length !== 4) throw new Error('expected 4 tools');
for (const t of registered) {
  if (!t.name || !t.description || !t.parameters || typeof t.execute !== 'function' || !t.output) throw new Error('bad tool shape: ' + (t.name || '?'));
  if (t.parameters.type !== 'object' || !t.parameters.properties) throw new Error('bad params schema: ' + t.name);
}
const byName = Object.fromEntries(registered.map((t) => [t.name, t]));
const status = await byName.hairdeck_status.execute({}, { callId: 'mock-1', signal: new AbortController().signal });
console.log(JSON.stringify(status, null, 2));
