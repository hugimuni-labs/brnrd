import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

function historyParts() {
	const parts = fixture();
	parts.index.desk_projects = [];
	const thread = parts['thread/bravo'];
	const work = thread.wishes[0];
	work.needs = {
		total: 6,
		met: 1,
		checked: 0,
		proposed: 0,
		open: 5,
		rows: Array.from({ length: 6 }, (_, i) => ({
			n: i + 1,
			words: 'Requirement ' + (i + 1),
			state: i === 0 ? 'met' : 'open',
			letter: work.says[0].id
		}))
	};
	const delivery = work.results[0];
	delivery.delivery_id = 'wish.result:bulletin';
	delivery.line = 'Bulletin draft';
	const call = parts['thread/inbox'].board.calls.find((c) => c.wish === work.wish);
	call.delivery_id = delivery.delivery_id;
	const ask = {
		kind: 'ask',
		wish: 'w-paper0000000',
		line: 'Which paper?',
		parent: work.wish,
		at: at(12),
		actionable: true,
		waits: 'person'
	};
	thread.board.calls = [ask];
	thread.wishes.push({
		wish: ask.wish,
		at: ask.at,
		thread: thread.id,
		line: ask.line,
		state: 'read',
		parent: work.wish,
		sender: 'resident',
		stamps: [{ stamp: 'heard', at: ask.at }]
	});
	for (let i = 0; i < 7; i++)
		thread.letters.push({
			id: 'letter:progress:' + i,
			at: at(13 + i),
			from: thread.strands[0].id,
			threads: [thread.id],
			body: 'Progress ' + i
		});
	thread.count = thread.letters.length;
	return reindex(parts);
}

for (const browserType of [chromium, webkit]) {
	test(
		browserType.name() + ': a necklace opens history, linked outcomes and the same folded trace',
		async () => {
			const B = await open({
				browserType,
				parts: historyParts(),
				viewport: { width: 375, height: 812 },
				ready: '.brd:not([data-partial]) .desk5'
			});
			try {
				const { page } = B;
				page.setDefaultTimeout(6000);
				await page.getByRole('button', { name: 'Threads', exact: true }).click();
				const necklace = page.getByRole('button', { name: /History for bravo/ });
				await necklace.waitFor();
				assert.equal(await necklace.locator('.mark').count(), 6);
				await necklace.click();
				const pane = page.locator('.inspect');
				const history = pane.locator('ol.timeline');
				const ask = history.locator('[data-item="w-paper0000000:ask"]');
				await ask.locator('.trace-mark').click();
				await ask.locator('.trace-mark[aria-pressed=true]').waitFor();
				await ask.locator('[data-act=answer]').waitFor();
				await ask.locator('[data-act=later]').waitFor();
				const pin = history.locator('.wish-pin');
				assert.match(await pin.innerText(), /0 of 6 checked/i);
				await pin.click();
				await history.locator('.rows-met summary').click();
				assert.equal(await history.locator('.row-pick').count(), 6);
				const folded = history.locator('.fold-row').filter({ hasText: '8 hidden' });
				await folded.getByRole('button').click();
				await history.getByText('Progress 6').waitFor();
				await pane.getByRole('button', { name: 'All events' }).click();
				const result = history.locator('[data-item="wish.result:bulletin"]');
				await result.locator('.trace-mark').click();
				await result.locator('.trace-mark[aria-pressed=true]').waitFor();
				assert.equal(await result.count(), 1);
				const source = history.locator('[data-letter="letter:mine:101"]');
				await source.getByRole('button', { name: /what followed/i }).click();
				const outcomes = source.locator('.history-followed > div');
				assert.equal(await outcomes.count(), 2);
				await source.getByRole('button', { name: /Which paper/ }).click();
				await pane.locator('[data-act=later]').waitFor();
				await page.goBack();
				await result.locator('.trace-mark[aria-pressed=true]').waitFor();
				assert.equal(await outcomes.count(), 2);
				assert.deepEqual(B.loom.sent, []);
				assert.deepEqual(B.errors, []);
			} finally {
				await B.close();
			}
		}
	);
}
