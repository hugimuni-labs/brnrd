// Where a message goes and what the outline sends (marks.html part 6, the review of PR 2910): the write bar names the
// thread on the screen, else the conversation; agree, correct and answer post what the loom files; a restored
// answer does not focus the box; a ref that names nothing keeps the board where it is.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const BRAVO = 'w-bravo0000000';
const CHARLIE = 'w-charlie0000000';
const label = (B, box = '') => B.page.locator('#compose' + box + ' label').textContent();
const sendText = async (B, text, area = B.page, box = '') => {
	const before = B.loom.sent.length;
	await area.locator('#say' + box).fill(text);
	await area
		.locator('#compose' + box)
		.getByRole('button', { name: 'send', exact: true })
		.click();
	for (let i = 0; i < 100 && B.loom.sent.length === before; i++) await B.page.waitForTimeout(50);
	assert.equal(B.loom.sent.length, before + 1, 'one letter posted');
	// the post has answered once the box is cleared; a send from /topics moves to the board, so the box may be
	// gone for a moment before it is back
	await B.page.waitForFunction(
		(suffix) => document.querySelector('#say' + suffix)?.value === '',
		box
	);
	return B.loom.sent.at(-1);
};

// bravo's delivery, twice: the first judged by nobody, the newest waiting with its call
function twoDeliveries() {
	const parts = fixture();
	const w = parts['thread/bravo'].wishes[0];
	w.results = [
		{
			ref: 'threads/bravo/v1.md',
			kind: 'doc',
			line: 'bravo v1',
			at: at(24),
			delivered: true,
			delivery_id: 'd-1'
		},
		{
			ref: 'threads/bravo/v2.md',
			kind: 'doc',
			line: 'bravo v2',
			at: at(30),
			delivered: true,
			delivery_id: 'd-2'
		}
	];
	const call = parts['thread/inbox'].board.calls.find((c) => c.wish === BRAVO);
	call.delivery_id = 'd-2';
	call.ref = 'threads/bravo/v2.md';
	return reindex(parts);
}

test('on /topics the write bar reads the conversation and sends there, whatever the board was left on', async () => {
	const B = await open({ path: '/topics', ready: '#say', opened: null });
	try {
		await B.page.evaluate(() =>
			localStorage.setItem('board.place', JSON.stringify({ opened: 'bravo', open: [] }))
		);
		await B.page.reload();
		await B.page.waitForSelector('#say');
		assert.equal(await label(B), 'to brnrd');
		const sent = await sendText(B, 'a note from the topics page');
		assert.equal(sent.thread, undefined);
		// the send shows where the letter went: the board, at the conversation, with the box empty and staying so
		await B.page.waitForURL(
			(u) => u.pathname === '/' && u.searchParams.get('thing') === 'thread:inbox'
		);
		await B.page.waitForSelector('[data-column="inbox"]');
		await B.page.waitForTimeout(300);
		assert.equal(await B.page.locator('#say').inputValue(), '');
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('on a desktop a thread filtered out of the middle is not the target: the conversation is', async () => {
	const B = await open({ opened: 'bravo' });
	try {
		assert.equal(await label(B, '-thread'), 'in bravo');
		await B.page.evaluate(() => window.__board.filter('your-call'));
		await B.page.waitForFunction(() => window.__board.onScreen === null);
		assert.equal(await label(B), 'to brnrd');
		const sent = await sendText(B, 'not for bravo');
		assert.equal(sent.thread, undefined);
	} finally {
		await B.close();
	}
});

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 390px a thread opens as a sheet and its composer sends there and a pull down closes it`, async () => {
		const B = await open({ browserType, viewport: { width: 390, height: 844 }, hasTouch: true });
		try {
			await B.page.locator('[data-phone-place="work"]').click();
			const tag = B.page.locator('#overview [data-work-tree] [data-tag="charlie"]');
			await tag.waitFor();
			await tag.tap({ timeout: 5000 });
			const panel = B.page.locator('[data-sheet="charlie"]');
			await panel.locator('#compose').waitFor({ timeout: 5000 });
			assert.equal(await label(B), 'in charlie');
			assert.match(await panel.locator('.sheet-call').textContent(), /which parser grammar/);
			assert.ok(await panel.locator('.sheet-letters [data-letter]').count());
			const sent = await sendText(B, 'written inside the sheet', panel);
			assert.equal(sent.thread, 'charlie');
			assert.equal(sent.body, 'written inside the sheet');
			const sw = await B.page.locator('#overview .phone-places').boundingBox();
			const sheet = await B.page.locator('[data-sheet="charlie"]').boundingBox();
			assert.ok(sw && sheet && sw.y + sw.height <= sheet.y + 2, 'the switch stays above the sheet');
			assert.equal(await B.page.evaluate(() => document.getElementById('board').scrollLeft), 0);
			await B.page.waitForFunction(() => !document.querySelector('.fixed.inset-0.z-100'));
			const grip = await B.page.locator('[data-sheet="charlie"] [data-grip]').boundingBox();
			const at = { x: grip.x + grip.width / 2, y: grip.y + 8 };
			await B.page.mouse.move(at.x, at.y);
			await B.page.mouse.down();
			await B.page.mouse.move(at.x, at.y + 120, { steps: 6 });
			await B.page.mouse.up();
			await B.page.waitForFunction(() => !window.__board.sheet);
			assert.equal(await B.page.evaluate(() => document.getElementById('board').scrollLeft), 0);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
	test(`${browserType.name()}: at 390px a swipe from the overview moves the label and the posted thread`, async () => {
		const B = await open({ browserType, viewport: { width: 390, height: 844 } });
		try {
			assert.equal(await label(B), 'to brnrd');
			assert.equal(await B.page.locator('[data-sheet]').count(), 0);
			// Land the horizontal scroller on the same snap point as a swipe.
			await B.page.evaluate(() => {
				const board = document.querySelector('#board');
				const column = board.querySelector('[data-column="bravo"]');
				board.scrollTo({
					left:
						board.scrollLeft +
						column.getBoundingClientRect().left -
						board.getBoundingClientRect().left,
					behavior: 'instant'
				});
			});
			await B.page.waitForFunction(() => window.__board.onScreen === 'bravo');
			assert.equal(await B.page.locator('[data-sheet]').count(), 0);
			assert.equal(await label(B), 'in bravo');
			const sent = await sendText(B, 'written after the swipe');
			assert.equal(sent.thread, 'bravo');
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

test('agree and correct in the outline post the wish, the verdict and the delivery they judge', async () => {
	const B = await open({ parts: twoDeliveries(), opened: 'bravo' });
	try {
		const wish = B.page.locator(`[data-column="bravo"] .outline-wish[data-wish="${BRAVO}"]`);
		await wish.locator('[data-act="agree"]').click();
		for (let i = 0; i < 100 && !B.loom.sent.length; i++) await B.page.waitForTimeout(50);
		const agreed = B.loom.sent.at(-1);
		assert.deepEqual(
			{ wish: agreed.wish, verdict: agreed.verdict, delivery_id: agreed.delivery_id },
			{ wish: BRAVO, verdict: 'agree', delivery_id: 'd-2' }
		);

		// a fresh page: the agree's pending copy would mark the delivery answered
		await B.page.reload();
		await B.show('bravo');
		await wish.locator('[data-act="correct"]').click();
		await B.page.waitForFunction(() => document.activeElement?.id === 'say-thread');
		const box = B.page.locator('#say-thread');
		assert.match(await box.inputValue(), /^Not quite on &w-bravo0000000, I think: $/);
		await box.press('End');
		await B.page.keyboard.type('the second page is missing');
		const before = B.loom.sent.length;
		await B.page
			.locator('#compose-thread')
			.getByRole('button', { name: 'send', exact: true })
			.click();
		for (let i = 0; i < 100 && B.loom.sent.length === before; i++) await B.page.waitForTimeout(50);
		const corrected = B.loom.sent.at(-1);
		assert.deepEqual(
			{
				wish: corrected.wish,
				verdict: corrected.verdict,
				delivery_id: corrected.delivery_id
			},
			{ wish: BRAVO, verdict: 'correct', delivery_id: 'd-2' }
		);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('two deliveries on one wish read in order, and only the newest carries the buttons', async () => {
	const B = await open({ parts: twoDeliveries(), opened: 'bravo' });
	try {
		const wish = B.page.locator(`[data-column="bravo"] [data-wish="${BRAVO}"]`);
		const rows = wish.locator('.outline-children > [data-item^="d-"]');
		assert.deepEqual(await rows.evaluateAll((rs) => rs.map((r) => r.dataset.item)), ['d-1', 'd-2']);
		assert.equal(await rows.nth(0).locator('[data-act]').count(), 0);
		assert.equal(await rows.nth(1).locator('[data-act="agree"]').count(), 1);
		assert.equal(await rows.nth(1).locator('[data-act="correct"]').count(), 1);
	} finally {
		await B.close();
	}
});

test('"answer" on an ask focuses the box and sends the answer as the ask\'s agree', async () => {
	const B = await open({ opened: 'charlie' });
	try {
		await B.page.locator('[data-column="charlie"] [data-act="answer"]').click();
		await B.page.waitForFunction(() => document.activeElement?.id === 'say-thread');
		assert.equal(await label(B, '-thread'), 'answer');
		const sent = await sendText(B, 'Use the grammar from the previous release.', B.page, '-thread');
		assert.deepEqual(
			{ wish: sent.wish, verdict: sent.verdict, body: sent.body },
			{ wish: CHARLIE, verdict: 'agree', body: 'Use the grammar from the previous release.' }
		);
		assert.equal(await B.page.evaluate(() => window.__board.answering), null);
	} finally {
		await B.close();
	}
});

test('a restored answer keeps its words and does not focus the box on arrival', async () => {
	const B = await open({ opened: 'charlie', viewport: { width: 390, height: 844 } });
	try {
		// at document start: the page being left writes its own (empty) draft as it goes
		await B.page.addInitScript((wish) => {
			sessionStorage.setItem(
				'board.draft',
				JSON.stringify({ body: 'half an answer', answering: wish })
			);
		}, CHARLIE);
		await B.page.reload();
		await B.page.waitForSelector('.brd:not([data-partial]) .column.threadcol', {
			state: 'attached'
		});
		assert.equal(await B.page.locator('#say').inputValue(), 'half an answer');
		assert.equal(await label(B), 'answer');
		assert.equal(await B.page.evaluate(() => sessionStorage.getItem('board.draft')), null);
		await B.page.waitForTimeout(400);
		assert.notEqual(await B.page.evaluate(() => document.activeElement?.id), 'say');
	} finally {
		await B.close();
	}
});

test('a jump opens its wish above the conversation; another jump or the close clears it', async () => {
	const B = await open();
	try {
		const column = B.page.locator('[data-column="inbox"]');
		await B.page.evaluate((w) => window.__board.openThing(w, 'inbox'), BRAVO);
		await column.locator('.conversation-wish').waitFor();
		await column.locator('.conversation-wish .close').click();
		await column.locator('.conversation-wish').waitFor({ state: 'detached' });

		await B.page.evaluate((w) => window.__board.openThing(w, 'inbox'), BRAVO);
		await column.locator('.conversation-wish').waitFor();
		await B.page.evaluate(() => window.__board.openThing('letter:mine:100'));
		await B.page.waitForFunction(() => window.__board.conversationWish === null);

		await B.page.evaluate((w) => window.__board.openThing(w, 'inbox'), BRAVO);
		await column.locator('.conversation-wish').waitFor();
		await B.show('alpha', { unfold: false });
		await B.page.waitForFunction(() => window.__board.conversationWish === null);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('a ref to a strand stays where the board is and says so on the ref', async () => {
	const parts = fixture();
	const reply = parts['thread/inbox'].letters.find((l) => l.from?.startsWith('s-test-brav'));
	reply.body = 'handed to s-test-zulu90/x1abc for the rest';
	const B = await open({ parts: reindex(parts) });
	try {
		const before = await B.page.evaluate(() => window.__board.opened);
		const ref = B.page
			.locator('[data-column="inbox"] button.ref')
			.filter({ hasText: 's-test-zulu90/x1abc' });
		await ref.click();
		await ref.filter({ hasText: 'not on the board' }).waitFor();
		assert.equal(await B.page.evaluate(() => window.__board.opened), before);
		assert.equal(
			await B.page.evaluate(() => window.__board.openThing('s-test-zulu90/x1abc')),
			false
		);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: render recovery clears a poisoned place once and does not loop`, async () => {
		const B = await open({ browserType });
		try {
			// An invalid result time throws only inside alpha's open wish (its history line); a closed one draws.
			const parts = fixture();
			parts['thread/alpha'].wishes[0].results = [{ ref: 'bad-time', at: 42 }];
			B.loom.set(reindex(parts));
			await B.page.addInitScript(() => {
				if (!sessionStorage.getItem('board.recovered'))
					localStorage.setItem(
						'board.place',
						JSON.stringify({ open: ['w:alpha|w-alpha0000000'], opened: 'alpha' })
					);
			});
			await B.page.reload();
			await B.page.waitForFunction(
				() =>
					sessionStorage.getItem('board.recovered') === '1' &&
					!!document.querySelector('.brd .column.threadcol'),
				null,
				{ timeout: 20000 }
			);
			const p = await B.page.evaluate(() => JSON.parse(localStorage.getItem('board.place')));
			assert.deepEqual(p.open, []);
			assert.equal(await B.page.locator('[data-board-error]').count(), 0);
			// A failure the place does not cause: the same tab shows the fallback once, and no reload loop.
			await B.page.goto(B.base);
			await B.page.waitForSelector('.brd .column.threadcol', { state: 'attached' });
			let loads = 0;
			B.page.on('load', () => loads++);
			// read by every paint of the thread's outline, open or shut
			parts['thread/alpha'].steps = 42;
			B.loom.set(reindex(parts));
			await B.page.evaluate(() => window.__board.load());
			await B.page.waitForSelector('[data-board-error]', { timeout: 20000 });
			await B.page.waitForTimeout(1500);
			assert.equal(loads, 0, 'no reload after the one recovery');
			assert.equal(await B.page.locator('[data-board-error]').count(), 1);
		} finally {
			await B.close();
		}
	});
}
