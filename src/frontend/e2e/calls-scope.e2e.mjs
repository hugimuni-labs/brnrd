// Yours counts what waits on him over every thread, in one number on its tab: an ask raised in a thread counts beside
// the conversation's, and a stale delivery waits behind nothing (live board, 2026-11-28: 18 and 15 at two scopes; the
// desktop now shows the phone's one list, desk-flow).
import { after, before, test } from 'node:test';
import { equal } from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const parts = () => {
	const p = fixture();
	p['thread/delta'].board = {
		...p['thread/delta'].board,
		calls: [
			{
				kind: 'ask',
				wish: 'w-delta0000000',
				line: 'which door?',
				at: '2026-10-27T09:00:00Z',
				waits: 'ada'
			}
		]
	};
	const stale = (n) => ({
		kind: 'verdict',
		wish: `w-stale${n}0000000`,
		line: `old delivery ${n}`,
		at: '2026-10-01T09:00:00Z',
		stale: true
	});
	p['thread/inbox'].board.calls.push(stale(1), stale(2));
	return reindex(p);
};

let B;
before(async () => {
	B = await open({ parts: parts() });
	await B.page.locator('#overview [data-yours-wish]').first().waitFor();
});
after(() => B?.close());

test('Yours counts the asks and the delivery over every thread, and no stale one', async () => {
	const yours = B.page.locator('#overview [data-phone-place="yours"]');
	equal(await yours.locator('strong').innerText(), '3');
	const cards = await B.page
		.locator('#overview [data-yours-wish]')
		.evaluateAll((cs) => cs.map((c) => c.dataset.yoursWish).sort());
	equal(cards.join(), ['w-bravo0000000', 'w-charlie0000000', 'w-delta0000000'].join());
	equal(await B.page.locator('#overview [data-yours-wish^="w-stale"]').count(), 0);
	equal(B.errors.length, 0, B.errors.join('\n'));
});
