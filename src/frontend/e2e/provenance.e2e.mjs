import { test } from 'node:test';
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { chromium, webkit } from 'playwright';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

function conversation(thread, start) {
	const letter = (step, body, parent, person = false) => ({
		id: `trace-${thread}-${step}`,
		at: at(start + step),
		from: person ? 'person:ada' : `s-test-${thread}/trace`,
		to: person ? `thread:${thread}` : 'person:ada',
		person,
		body,
		re: parent == null ? undefined : `trace-${thread}-${parent}`,
		threads: ['inbox', thread]
	});
	return [
		letter(0, 'Can you check the CSV import?', null, true),
		letter(1, 'I reproduced the issue with a blank header.', 0),
		letter(2, 'I added a parser case for the blank header.', 1),
		letter(3, 'I checked the preview for that same file.', 1),
		letter(4, 'The parser case passes.', 2),
		letter(5, 'Can you also update the example file?', null, true)
	];
}

function provenanceFixture() {
	const parts = fixture();
	for (const [thread, start] of [
		['alpha', 60],
		['bravo', 70]
	]) {
		const part = parts[`thread/${thread}`];
		const letters = conversation(thread, start);
		part.letters.push(...letters);
		part.count = part.letters.length;
		parts['thread/inbox'].letters.push(...letters);
		if (thread === 'alpha') {
			const wish = part.wishes[0];
			wish.says = [{ id: letters[0].id, quote: letters[0].body, cites: 'whole' }];
			wish.letters = [letters[0].id];
			wish.line = 'CSV import handles blank headers';
			wish.at = letters[0].at;
			wish.stamps = [{ stamp: 'heard', at: letters[0].at }];
			parts['conversation/0'] = letters;
		}
	}
	parts['thread/inbox'].count = parts['thread/inbox'].letters.length;
	return reindex(parts);
}

const row = (timeline, thread, step) =>
	timeline.locator(`[data-trace-node="trace-${thread}-${step}"]`);
const mark = (row) => row.getByRole('button', { name: /^Trace / });
const selected = (timeline) => timeline.locator('.trace-mark[aria-pressed="true"]');
const dimmed = (timeline) => timeline.locator('.trace-dim');
const folds = (timeline) => timeline.locator('.fold-row');
// what the pick set aside, dimmed in place or folded into an 'N hidden' row between the chain's nodes (trace-fold)
const setAside = async (timeline) =>
	(await dimmed(timeline).count()) + (await folds(timeline).count());
// open every fold the pick made: the rows then stand where they stood before it
async function openFolds(timeline) {
	while (await folds(timeline).count()) await folds(timeline).first().getByRole('button').click();
}

async function layout(timeline) {
	return timeline.evaluate((list) => {
		const bounds = list.getBoundingClientRect();
		return Array.from(list.children)
			.filter((row) => !row.classList.contains('trace-lines'))
			.map((row) => {
				const rect = row.getBoundingClientRect();
				return [
					row.dataset.traceNode ?? row.textContent,
					rect.left - bounds.left,
					rect.top - bounds.top,
					rect.height,
					rect.width
				];
			});
	});
}

async function shot(page, browserType, name) {
	const dir = process.env.BRNRD_PROVENANCE_SHOTS;
	if (dir && browserType === chromium)
		await page.screenshot({ path: join(dir, `${name}.png`), animations: 'disabled' });
}

function verdictFixture() {
	const parts = fixture();
	const wish = parts['thread/bravo'].wishes[0];
	wish.thread = 'inbox'; // The thread was opened for a wish kept in the main conversation.
	const delivery = 'd-fixture-bravo';
	wish.results[0].delivery_id = delivery;
	const verdict = parts['thread/inbox'].board.calls.find((call) => call.wish === wish.wish);
	verdict.delivery_id = delivery;
	return { parts, wish, verdict, delivery };
}

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 390 a reply expands in place in the phone chat and traces in the thread`, async () => {
		const B = await open({
			parts: provenanceFixture(),
			browserType,
			hasTouch: true,
			viewport: { width: 390, height: 844 }
		});
		try {
			const page = B.page;
			const seat = page.getByRole('button', { name: 'Open brnrd', exact: true });
			await seat.tap();
			const chat = page.locator('.conversation-sheet .you');
			const reply = row(chat, 'alpha', 1);
			await reply.waitFor();
			const before = await layout(chat);
			await reply.locator('.say').tap();
			assert.equal(await reply.locator('.say').getAttribute('aria-expanded'), 'true');
			assert.ok(await reply.locator('.details').isVisible());
			// a letter grows where it stands (letter-grow): no trace is drawn from it, and nothing dims
			assert.equal(await chat.locator('.trace-lines path').count(), 0);
			assert.equal(await dimmed(chat).count(), 0);
			assert.equal((await layout(chat))[0][2], before[0][2], 'the rows above stay');
			await reply.locator('.say').tap();
			assert.equal(await reply.locator('.say').getAttribute('aria-expanded'), 'false');
			assert.deepEqual(await layout(chat), before);
			await reply.locator('.say').tap();
			await page.getByRole('button', { name: 'Back', exact: true }).tap();
			await chat.waitFor({ state: 'detached' });
			await seat.tap();
			await reply.waitFor();
			assert.equal(await reply.locator('.say').getAttribute('aria-expanded'), 'false');
			await page.getByRole('button', { name: 'Back', exact: true }).tap();
			await chat.waitFor({ state: 'detached' });
			await page.locator('#overview [data-phone-place="work"]').tap();
			await page.locator('#overview .work-row[data-thread="alpha"]').tap();
			const thread = page.locator('[data-sheet="alpha"] .timeline');
			const threadReply = row(thread, 'alpha', 1);
			await threadReply.waitFor();
			const threadBefore = await layout(thread);
			await threadReply
				.getByText('I reproduced the issue with a blank header.', { exact: true })
				.tap();
			assert.equal(await mark(threadReply).getAttribute('aria-expanded'), 'true');
			assert.ok(await threadReply.locator('.expanded-letter').isVisible());
			assert.match(await row(thread, 'alpha', 0).getAttribute('class'), /trace-parent/);
			assert.match(await row(thread, 'alpha', 5).getAttribute('class'), /trace-dim/);
			await shot(page, browserType, 'thread-390');
			// the wish beside the chain, between two of its letters, folds out of the way
			assert.equal(await thread.locator('[data-fold="w-alpha0000000"]').innerText(), '1 hidden');
			await openFolds(thread);
			assert.deepEqual(await layout(thread), threadBefore);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: at 390 tapping a verdict opens its thread with the delivery selected`, async () => {
		const { parts, wish, verdict, delivery } = verdictFixture();
		parts['conversation/0'] = parts['thread/inbox'].letters.filter((letter) =>
			wish.letters.includes(letter.id)
		);
		const B = await open({
			parts: reindex(parts),
			browserType,
			hasTouch: true,
			viewport: { width: 390, height: 844 }
		});
		try {
			const card = B.page.locator(`#overview [data-yours-wish="${wish.wish}"]`);
			await card.getByText(verdict.line, { exact: true }).tap();
			const thread = B.page.locator('[data-sheet="bravo"] .timeline');
			const target = thread.locator(`[data-trace-node="${delivery}"]`);
			await target.locator('.trace-mark[aria-pressed="true"]').waitFor();
			assert.ok(await target.getByRole('button', { name: 'agree', exact: true }).isVisible());
			assert.ok(await target.getByRole('button', { name: 'correct', exact: true }).isVisible());
			assert.equal(await thread.locator('.trace-parent').count(), 2);
			assert.ok((await setAside(thread)) > 0);
			await mark(target).tap();
			assert.equal(await selected(thread).count(), 0);
			assert.equal(await dimmed(thread).count(), 0);
			await B.page.getByRole('button', { name: 'back to the overview' }).tap();
			await thread.waitFor({ state: 'detached' });
			await B.page.getByRole('button', { name: 'Open brnrd', exact: true }).tap();
			const chatDelivery = B.page.locator(`.conversation-sheet [data-item="${delivery}"]`);
			await chatDelivery.getByRole('button', { name: /bravo done/ }).tap();
			await target.locator('.trace-mark[aria-pressed="true"]').waitFor();

			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: a verdict picked at 1280 opens its delivery trace beside the chat`, async () => {
		const { parts, wish, verdict, delivery } = verdictFixture();
		const B = await open({
			parts: reindex(parts),
			browserType,
			viewport: { width: 1280, height: 860 }
		});
		try {
			const chat = B.page.locator('.desk-chat');
			const card = B.page.locator(`#overview [data-yours-wish="${wish.wish}"]`);
			await card.getByText(verdict.line, { exact: true }).click();
			const timeline = B.page.locator('#board > .slot.opened [data-column="bravo"] .timeline');
			const picked = timeline.locator(`[data-trace-node="${delivery}"]`);
			await picked.locator('.trace-mark[aria-pressed="true"]').waitFor();
			assert.equal(await timeline.locator(`[data-wish="${wish.wish}"].trace-parent`).count(), 1);
			const ancestors = timeline.locator('.trace-lines path.ancestor');
			await ancestors.first().waitFor({ state: 'attached' });
			assert.equal(await ancestors.count(), 2);
			assert.ok((await setAside(timeline)) > 0);
			assert.equal(await picked.locator('[data-act]').count(), 0);
			assert.ok(await card.getByRole('button', { name: 'Agree', exact: true }).isVisible());
			assert.ok(await card.getByRole('button', { name: 'Correct', exact: true }).isVisible());
			assert.ok(await chat.isVisible());
			assert.equal(await chat.locator('.conversation-wish').count(), 0);
			assert.equal(await B.page.getByRole('region', { name: 'the picked card' }).count(), 0);
			await B.page.keyboard.press('Escape');
			assert.equal(await selected(timeline).count(), 0);
			assert.ok(await timeline.isVisible());
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: main conversation traces ancestry and forks, keeping every row in place`, async () => {
		const B = await open({
			parts: provenanceFixture(),
			browserType,
			viewport: { width: 1280, height: 860 }
		});
		try {
			// the face opens the main conversation's lens (board-lens PR 3)
			await B.page.locator('.desk-chat .chat-head .face').click();
			const timeline = B.page
				.getByRole('region', { name: 'Main conversation timeline' })
				.locator('.timeline');
			const reply = row(timeline, 'alpha', 1);
			await reply.waitFor();
			const before = await layout(timeline);
			const padding = await timeline.evaluate((list) =>
				parseFloat(getComputedStyle(list).paddingLeft)
			);
			assert.ok(padding > 0 && padding < 52, 'linked rows reserve a narrower gutter at rest');
			await shot(B.page, browserType, 'main-conversation');

			await mark(reply).click();
			assert.equal(await mark(reply).getAttribute('aria-pressed'), 'true');
			assert.match(await row(timeline, 'alpha', 0).getAttribute('class'), /trace-parent/);
			for (const step of [2, 3, 4])
				assert.doesNotMatch(await row(timeline, 'alpha', step).getAttribute('class'), /trace-dim/);
			assert.match(await row(timeline, 'alpha', 5).getAttribute('class'), /trace-dim/);
			assert.equal(await folds(timeline).count(), 1, 'the wish beside the chain folds');

			const fork = timeline.locator('.trace-lines path.split');
			const continuation = timeline.locator('.trace-lines path:not(.split, .ancestor)');
			await fork.first().waitFor({ state: 'attached' });
			assert.equal(await timeline.locator('.trace-lines path.ancestor').count(), 1);
			assert.equal(await fork.count(), 2);
			assert.equal(await continuation.count(), 1);
			assert.equal(
				await fork.first().evaluate((path) => getComputedStyle(path).strokeDasharray),
				'2px, 5px'
			);
			assert.equal(
				await continuation.evaluate((path) => getComputedStyle(path).strokeDasharray),
				'none'
			);
			await shot(B.page, browserType, 'fork');
			await openFolds(timeline);
			assert.deepEqual(await layout(timeline), before);

			await mark(reply).click();
			assert.equal(await selected(timeline).count(), 0);
			assert.equal(await dimmed(timeline).count(), 0);
			assert.equal(await timeline.locator('.trace-lines').count(), 0);
			const wish = timeline.locator('[data-trace-node="w-alpha0000000"]');
			await mark(wish).click();
			assert.match(await row(timeline, 'alpha', 0).getAttribute('class'), /trace-parent/);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: a row click traces within whichever conversation is open and Escape clears the selection`, async () => {
		const B = await open({
			parts: provenanceFixture(),
			browserType,
			viewport: { width: 1280, height: 860 }
		});
		try {
			for (const thread of ['alpha', 'bravo']) {
				await B.show(thread);
				const timeline = B.page.locator(
					`#board > .slot.opened [data-column="${thread}"] .timeline`
				);
				const leaf = row(timeline, thread, 4);
				await leaf.waitFor();
				const before = await layout(timeline);
				await leaf.getByText('The parser case passes.').click();
				assert.equal(await mark(leaf).getAttribute('aria-pressed'), 'true');
				for (const step of [0, 1, 2])
					assert.match(await row(timeline, thread, step).getAttribute('class'), /trace-parent/);
				// trace-fold: the unrelated letter between two of the chain's nodes folds into one row, as the chat does
				const fold = timeline.locator(`[data-fold="trace-${thread}-3"]`);
				assert.equal(await fold.innerText(), '1 hidden');
				assert.equal(await row(timeline, thread, 3).count(), 0);
				if (thread === 'alpha') {
					await timeline
						.locator('.trace-lines path.ancestor')
						.first()
						.waitFor({ state: 'attached' });
					await shot(B.page, browserType, 'thread-ancestry');
				}
				await fold.getByRole('button', { name: '1 hidden' }).click();
				assert.equal(
					await mark(leaf).getAttribute('aria-pressed'),
					'true',
					'opening keeps the pick'
				);
				assert.match(await row(timeline, thread, 3).getAttribute('class'), /trace-dim/);
				await openFolds(timeline);
				assert.deepEqual(await layout(timeline), before);

				const sibling = row(timeline, thread, 3);
				await mark(sibling).click();
				assert.equal(await mark(sibling).getAttribute('aria-pressed'), 'true');
				assert.match(await leaf.getAttribute('class'), /trace-dim/);
				assert.equal(
					await timeline.locator(`[data-fold="trace-${thread}-2"]`).innerText(),
					'1 hidden'
				);
				await B.page.keyboard.press('Escape');
				assert.ok(await timeline.isVisible(), 'Escape leaves the conversation open');
				assert.equal(await selected(timeline).count(), 0);
				assert.equal(await dimmed(timeline).count(), 0);
				assert.deepEqual(await layout(timeline), before);
			}
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

test('a conversation without links stays flush when a letter is selected', async () => {
	const parts = fixture();
	const letters = conversation('delta', 60).map((letter) => ({ ...letter, re: undefined }));
	parts['conversation/0'] = letters;
	const B = await open({ parts: reindex(parts), viewport: { width: 1280, height: 860 } });
	try {
		await B.page.locator('.desk-chat .chat-head .face').click();
		const timeline = B.page
			.getByRole('region', { name: 'Main conversation timeline' })
			.locator('.timeline');
		const reply = row(timeline, 'delta', 1);
		await reply.waitFor();
		const before = await layout(timeline);
		assert.ok(
			before.every(([, left]) => left === 0),
			'unlinked rows start at the left edge'
		);
		await mark(reply).click();
		assert.equal(await mark(reply).getAttribute('aria-pressed'), 'true');
		assert.equal(await timeline.locator('.trace-lines').count(), 0);
		assert.deepEqual(await layout(timeline), before);
		await B.page.keyboard.press('Escape');
		assert.equal(await selected(timeline).count(), 0);
		assert.deepEqual(await layout(timeline), before);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
