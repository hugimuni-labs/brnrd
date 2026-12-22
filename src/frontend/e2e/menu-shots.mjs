import { open, show } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';
import { mkdirSync } from 'node:fs';
const out = process.env.BRNRD_VIEWPORT_SHOTS;
mkdirSync(out, { recursive: true });
for (const width of [390, 1440]) {
	const p = fixture();
	p.index.bodies = {
		choices: [
			'claude/opus',
			'claude/sonnet',
			'codex/gpt-5.6',
			'codex/gpt-6.1',
			'claude/opus@key',
			'grok/grok-4.7'
		],
		models: {
			'claude/opus': 'claude-opus-5-6',
			'claude/sonnet': 'claude-sonnet-5-5',
			'codex/gpt-5.6': 'gpt-5.6',
			'codex/gpt-6.1': 'gpt-6.1',
			'claude/opus@key': 'claude-opus-5-6',
			'grok/grok-4.7': 'grok-4.7'
		}
	};
	p.index.bodies.choices.push(
		'claude/fable',
		'claude/haiku',
		'claude/unknown',
		'codex/gpt-6.1-sol',
		'codex/gpt-6.0',
		'codex/gpt-5.8',
		'codex/gpt-5.7',
		'codex/gpt-5.6-mini',
		'claude/sonnet@key',
		'claude/haiku@key'
	);
	Object.assign(p.index.bodies.models, {
		'claude/fable': 'claude-fable-5-2',
		'claude/haiku': 'claude-haiku-5-5',
		'claude/sonnet@key': 'claude-sonnet-5-6',
		'claude/haiku@key': 'claude-haiku-5-5'
	});
	for (const choice of p.index.bodies.choices.filter((x) => x.startsWith('codex/')))
		p.index.bodies.models[choice] = choice.split('/')[1];

	p.index.fuel.push(
		{ shell: 'codex', state: 'ok', gauges: [{ window: 'week', left_pct: 78 }] },
		{ shell: 'key', tank: 'key', state: 'ok', spent_usd: 0 },
		{ shell: 'grok', state: 'error', error: 'sign in required' }
	);
	const b = await open({ parts: reindex(p), viewport: { width, height: 900 } });
	try {
		await show(b.page, 'alpha');
		const button = b.page.getByRole('button', { name: 'Change the body on alpha' });
		await button.click();
		await b.page.getByRole('menu').waitFor();
		await b.page.screenshot({ path: `${out}/${process.env.SHOT_PHASE || 'after'}-${width}.png` });
	} finally {
		await b.close();
	}
}
