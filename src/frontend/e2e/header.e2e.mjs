// The header's items never draw over each other (w-6cqovdrttk6j, his 10403): on a phone the fuel gauges shrank
// under min-width: 0 and ran over the open count; each item keeps its own width and the header scrolls instead.
import { after, before, test } from 'node:test';
import { deepEqual, equal, match, ok } from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

// the live header's four harnesses, each with a reset dial: the width that ran over the open count
const soon = new Date(Date.now() + 53 * 60_000).toISOString();
const g = (window, left_pct) => ({
	window,
	left_pct,
	resets_at: window === 'week' ? new Date(Date.now() + 3.5 * 86400000).toISOString() : soon
});
const parts = fixture();
const four = reindex({
	...parts,
	index: {
		...parts.index,
		fuel: [
			{ shell: 'claude', gauges: [g('session', 10), g('week', 39)] },
			{ shell: 'codex', gauges: [g('session', 93), g('week', 98)] },
			{ shell: 'grok', gauges: [g('week', 32)] },
			{ shell: 'vibe', error: 'fails' }
		]
	}
});
// the live install's eight engines, in the sort's order: the week is the lowest gauge on opencode-go and
// claude, so the header bar above 799 px must draw the week there, not the 5h session
const eight = reindex({
	...parts,
	index: {
		...parts.index,
		fuel: [
			{
				shell: 'opencode-go',
				state: 'ok',
				gauges: [g('session', 84), g('week', 63), g('month', 82)]
			},
			{ shell: 'claude', state: 'credits', gauges: [g('session', 100), g('week', 2)] },
			{ shell: 'codex', state: 'dry', gauges: [g('session', 1), g('week', 8)] },
			{ shell: 'grok', state: 'dry', gauges: [g('week', 0)] },
			{ shell: 'key', tank: 'key', gauges: [], spent_usd: 54.15 },
			{ shell: 'agy', state: 'unmetered', gauges: [], reason: 'no quota gauge headless' },
			{ shell: 'copilot', state: 'unmetered', gauges: [], reason: 'no gauge headless' },
			{ shell: 'vibe', state: 'unmetered', gauges: [], reason: 'no quota API' }
		]
	}
});

let B;
before(async () => (B = await open({ parts: four, viewport: { width: 390, height: 844 } })));
after(() => B?.close());

test('on a phone, no header item overlaps the next', async () => {
	const boxes = await B.page.evaluate(() =>
		[...document.querySelectorAll('.brd header > *')]
			.filter((e) => e.offsetParent)
			.map((e) => {
				const r = e.getBoundingClientRect();
				return {
					id: e.id || e.tagName,
					left: r.left,
					right: r.right,
					width: r.width,
					inner: e.scrollWidth
				};
			})
	);
	ok(boxes.length > 1);
	for (let i = 1; i < boxes.length; i++)
		ok(boxes[i].left >= boxes[i - 1].right - 0.5, `${boxes[i - 1].id} runs over ${boxes[i].id}`);
	for (const b of boxes) ok(b.inner <= Math.ceil(b.width) + 1, `${b.id} overflows its own box`);
	equal(
		await B.page.evaluate(() => getComputedStyle(document.querySelector('.brd header')).overflowX),
		'auto'
	);
	deepEqual(B.errors, []);
});

test('the coloured fill and reset wedge follow the 5h bar, or the week when alone', async () => {
	const read = () =>
		B.page.locator('#fuel .shell').evaluateAll((shells) =>
			shells.map((shell) => {
				const track = shell.querySelector('.fuel-track');
				const fill = shell.querySelector('.fuel-fill');
				const wedge = shell.querySelector('.fuel-dial circle[stroke-dasharray]');
				const dash = wedge?.getAttribute('stroke-dasharray').split(' ').map(Number);
				return {
					bar: shell.dataset.bar,
					width: shell.getBoundingClientRect().width,
					fill: fill ? getComputedStyle(fill).backgroundColor : null,
					track: track ? getComputedStyle(track).backgroundColor : null,
					fraction: dash ? dash[0] / dash[1] : null,
					when: shell.querySelector('.fuel-when')?.textContent,
					week: shell.querySelector('.fuel-side')?.textContent.trim(),
					marks: shell.querySelectorAll('.fuel-dot, .fuel-tick').length
				};
			})
		);
	const before = await read();
	deepEqual(
		before.map((s) => s.bar),
		['session', 'session', 'week', '']
	);
	deepEqual(
		before.map((s) => s.fill),
		['rgb(156, 141, 125)', 'rgb(232, 179, 74)', 'rgb(168, 203, 219)', null]
	);
	for (const s of before.slice(0, 3)) {
		equal(s.track, 'rgb(230, 230, 230)');
		equal(s.marks, 0);
		ok(s.when.startsWith('resets in '));
	}
	ok(Math.abs(before[0].fraction - 53 / 300) < 0.01);
	ok(Math.abs(before[2].fraction - 0.5) < 0.01);
	equal(before[0].week, 'week 39%');
	equal(before[1].week, 'week 98%');
	equal(before[2].week, undefined);
	equal(before[3].fraction, null);
	await B.page.clock.install();
	await B.page.clock.fastForward(3600000);
	await B.page.waitForFunction(
		() => document.querySelector('#fuel .fuel-when')?.textContent === 'resets now'
	);
	const after = await read();
	deepEqual(
		after.map((s) => s.width),
		before.map((s) => s.width)
	);
	equal(after[0].fraction, 0);
	ok(after[2].fraction < before[2].fraction);
	deepEqual(B.errors, []);
});

test('at 1280 px all eight engines fit in the header without scrolling, each with the sort gauge bar, percent and a title', async () => {
	const W = await open({ parts: eight, viewport: { width: 1280, height: 900 } });
	try {
		const read = await W.page.evaluate(() => {
			const header = document.querySelector('.brd header');
			return {
				overflowX: getComputedStyle(header).overflowX,
				clientWidth: header.clientWidth,
				shells: [...document.querySelectorAll('#fuel .shell')].map((shell) => {
					const r = shell.getBoundingClientRect();
					return {
						shell: shell.dataset.shell,
						bar: shell.dataset.bar,
						right: r.right,
						title: shell.getAttribute('title'),
						name: shell.querySelector('.name')?.textContent,
						pct: shell.querySelector('.fuel-pct')?.textContent ?? null,
						when: shell.querySelector('.fuel-when')?.textContent ?? null,
						side: shell.querySelector('.fuel-side')?.textContent ?? null,
						dial: shell.querySelectorAll('.fuel-dial').length,
						fill: shell.querySelector('.fuel-fill')
							? getComputedStyle(shell.querySelector('.fuel-fill')).backgroundColor
							: null
					};
				})
			};
		});
		deepEqual(
			read.shells.map((s) => s.shell),
			['opencode-go', 'claude', 'codex', 'grok', 'key', 'agy', 'copilot', 'vibe']
		);
		equal(read.overflowX, 'auto');
		for (const s of read.shells) {
			ok(
				s.right <= read.clientWidth,
				`${s.shell} ends at ${s.right}, past the ${read.clientWidth} px header`
			);
			equal(s.name, s.shell);
		}
		// one entry is name + the bar of the lowest gauge (the one the sort ranks by) + its percent
		deepEqual(
			read.shells.slice(0, 4).map((s) => [s.bar, s.pct]),
			[
				['week', '63%'],
				['week', '2%'],
				['session', '1%'],
				['week', '0%']
			]
		);
		for (const s of read.shells.slice(0, 4)) {
			ok(s.fill, `${s.shell} draws its bar fill`);
			equal(s.when, null);
			equal(s.side, null);
			equal(s.dial, 0);
		}
		match(
			read.shells[0].title,
			/^session 84% left, resets in \d+m · week 63% left, resets in 3d · month 82% left, resets in \d+m$/
		);
		match(
			read.shells[1].title,
			/^session 100% left, resets in \d+m · week 2% left, resets in 3d · on credits$/
		);
		equal(read.shells[4].title, '54.15 USD · no cap');
		match(read.shells[5].title, /^no usage readout · no quota gauge headless$/);
		deepEqual(W.errors, []);
	} finally {
		await W.close();
	}
});

test('Copilot shows the AI credit balance and monthly reset on the board', async () => {
	const credits = reindex({
		...parts,
		index: {
			...parts.index,
			fuel: [
				{
					shell: 'copilot',
					state: 'ok',
					gauges: [{ ...g('month', 99.8), ai_credit_total: 200 }]
				}
			]
		}
	});
	const W = await open({ parts: credits, viewport: { width: 1280, height: 900 } });
	try {
		const row = W.page.locator('#fuel .shell[data-shell="copilot"]');
		equal(await row.locator('.fuel-pct').textContent(), '≈199.6 / 200 AI credits left');
		match(await row.locator('.fuel-when').textContent(), /^resets in \d+m$/);
		match(await row.getAttribute('title'), /^≈199\.6 \/ 200 AI credits left, resets in \d+m$/);
		equal(await row.locator('.fuel-fill').evaluate((fill) => fill.style.width), '99.8%');
		deepEqual(W.errors, []);
	} finally {
		await W.close();
	}
});
