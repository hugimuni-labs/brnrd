import { open, show } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';
import { equal } from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
const out = process.env.BRNRD_VIEWPORT_SHOTS;
mkdirSync(out, { recursive: true });
for (const width of [390, 1440]) {
	const p = fixture();

	const choices = [
		'claude/opus',
		'agy',
		'claude/fable',
		'claude/fable@key',
		'claude/haiku',
		'claude/haiku@key',
		'claude/opus@key',
		'claude/sonnet',
		'claude/sonnet@key',
		'codex/gpt-5.6-luna',
		'codex/gpt-5.6-sol',
		'codex/gpt-5.6-terra',
		'codex/gpt-6-astra',
		'codex/gpt-6-luna',
		'codex/gpt-6-sol',
		'codex/gpt-6.1-sol',
		'codex/gpt-6.1-terra',
		'codex/gpt-6.2-astra',
		'codex/gpt-6.2-sol',
		'codex/gpt-6.3-astra',
		'copilot',
		'grok/grok-4.5',
		'grok/grok-4.6',
		'grok/grok-4.7',
		'grok/grok-4.7-build-fast',
		'opencode',
		'opencode-go',
		'vibe',
		'vibe/glm-5-3',
		'vibe/local',
		'vibe/mistral-medium-3.5'
	];
	const aliases = {
		opus: 'claude-opus-5-6',
		sonnet: 'claude-sonnet-5-6',
		haiku: 'claude-haiku-5-5',
		fable: 'claude-fable-5-2'
	};
	const models = {};
	for (const c of choices) {
		const core = c.split('/')[1]?.split('@')[0];
		models[c] =
			c === 'opencode-go'
				? 'deepseek-v4.1-flash'
				: aliases[core] || (/\d/.test(core || '') ? core : null);
	}
	p.index.bodies = {
		choices,
		models,
		default: 'claude/opus',
		unavailable: {
			'claude/failed': 'failed when last tried',
			'claude/refused': 'not available on this login'
		}
	};
	p.index.fuel.push(
		{ shell: 'agy', state: 'dry', gauges: [] },
		{ shell: 'copilot', state: 'ok', gauges: [] },
		{ shell: 'opencode', state: 'unmetered' },
		{ shell: 'opencode-go', state: 'ok', gauges: [{ window: 'week', left_pct: 84 }] },
		{ shell: 'vibe', state: 'unmetered' }
	);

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
		const layers = await b.page.getByRole('menu').evaluate((menu) => {
			const heading = menu.closest('.heading');
			const rails = [...document.querySelectorAll('.trace-lines')];
			return {
				heading: heading ? Number(getComputedStyle(heading).zIndex) : null,
				rails: rails.map((rail) => Number(getComputedStyle(rail).zIndex))
			};
		});
		equal(layers.heading, 5);
		for (const z of layers.rails) equal(z < layers.heading, true);

		for (const choice of ['claude/failed', 'claude/refused'])
			equal(await b.page.locator(`[data-choice="${choice}"]`).isDisabled(), true);
		equal(
			await b.page.getByRole('menu').getByText('failed when last tried', { exact: true }).count(),
			1
		);
		equal(
			await b.page
				.getByRole('menu')
				.getByText('not available on this login', { exact: true })
				.count(),
			1
		);

		await b.page.screenshot({ path: `${out}/${process.env.SHOT_PHASE || 'after'}-${width}.png` });
		if (process.env.SHOT_PHASE !== 'before') {
			for (const body of ['claude', 'claude/opus@key']) {
				await b.page.evaluate((body) => {
					const board = window.__board;
					const model = {
						...board.model,
						threads: board.model.threads.map((t) => ({
							...t,
							strands: t.strands.map((s) => ({ ...s }))
						})),
						bodies: {
							...board.model.bodies,
							choices: [...board.model.bodies.choices],
							models: { ...board.model.bodies.models }
						}
					};
					const thread = model.threads.find((t) => t.id === 'alpha');
					thread.seat = body;
					thread.strands[thread.strands.length - 1].body = body;
					if (!model.bodies.choices.includes(body)) model.bodies.choices.push(body);
					model.bodies.models[body] = 'claude-opus-5-6';
					board.model = model;
				}, body);
				await b.page.waitForFunction(
					(body) =>
						document.querySelector(`[data-choice="${body}"]`)?.textContent.includes('current'),
					body
				);
				equal(await b.page.getByRole('menu').getByText('current', { exact: true }).count(), 1);
			}
		}
		await button.click();
		if (
			!(await b.page
				.getByRole('button', { name: 'Change the body on inbox', exact: true })
				.isVisible()
				.catch(() => false))
		)
			await b.page.locator('#compose .face').first().click();
		await b.page.getByRole('button', { name: 'Change the body on inbox', exact: true }).click();
		await b.page.getByRole('menu').waitFor();
		const fits = await b.page.getByRole('menu').evaluate((menu) => {
			const box = menu.getBoundingClientRect();
			return {
				width: box.width,
				inside: box.left >= 0 && box.right <= window.innerWidth,
				cut: menu.scrollWidth > menu.clientWidth
			};
		});
		equal(fits.width, 300);
		equal(fits.inside, true);
		equal(fits.cut, false);
		await b.page.screenshot({ path: `${out}/seat-${width}.png` });
	} finally {
		await b.close();
	}
}
