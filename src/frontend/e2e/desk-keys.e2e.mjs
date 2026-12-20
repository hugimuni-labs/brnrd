// The desktop's keyboard (desk-flow, design.md section 3). The list owns Tab and the arrows; a write box owns every
// key but Esc. In the list ↓ ↑ (j k) move the selection and the thread follows with no Enter; Tab, Shift Tab and
// 1 2 3 go between Work, Yours and Made; a, c, r act on the picked card; / goes to the chat's box, Enter to the thread's; Esc in a
// box comes back to the list with the selection kept, and Esc in the list closes the thread. A phone has none of it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const BRAVO = 'call:w-bravo0000000:';
const thread = '#board > .slot.opened .column.threadcol';
const selected = (B) => B.page.evaluate(() => window.__board.selected);
const shown = (B) =>
	B.page.evaluate(
		() => document.querySelector('#board > .slot.opened [data-column]')?.dataset.column ?? null
	);
const active = (B) =>
	B.page.evaluate(() => document.activeElement?.id || document.activeElement?.tagName);
const pressed = (B) =>
	B.page.evaluate(
		() =>
			document.querySelector('#overview [data-phone-place][aria-pressed="true"]')?.dataset
				.phonePlace
	);

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 1440px the arrows move the pick and its thread follows, the boxes keep their keys`, async () => {
		const B = await open({ browserType, viewport: { width: 1440, height: 900 } });
		try {
			const page = B.page;
			// nothing focused: the list takes the keys
			await page.keyboard.press('ArrowDown');
			await page.locator(`${thread}[data-column="charlie"]`).waitFor();
			assert.equal(await selected(B), 'call:w-charlie0000000:', 'the open ask comes first');
			await page.keyboard.press('j');
			await page.locator(`${thread}[data-column="bravo"]`).waitFor();
			assert.equal(await selected(B), BRAVO, 'j: the next card, no Enter');
			assert.match(
				await page.locator('#overview [data-yours-wish="w-bravo0000000"]').getAttribute('class'),
				/selected/
			);
			await page.keyboard.press('k');
			await page.locator(`${thread}[data-column="charlie"]`).waitFor();
			await page.keyboard.press('ArrowUp');
			assert.equal(await selected(B), 'call:w-charlie0000000:', 'the top holds');
			await page.keyboard.press('j');
			await page.locator(`${thread}[data-column="bravo"]`).waitFor();

			// / goes to the chat's box; there keys type, and the arrows are the box's
			await page.keyboard.press('/');
			assert.equal(await active(B), 'say');
			assert.equal(await page.locator('.desk-chat #say').inputValue(), '', 'the / is not typed');
			await page.keyboard.type('jk');
			await page.keyboard.press('ArrowDown');
			assert.equal(await page.locator('.desk-chat #say').inputValue(), 'jk');
			assert.equal(await selected(B), BRAVO, 'the box kept its keys');
			// Esc: back to the list, the pick and its thread where they were
			await page.keyboard.press('Escape');
			assert.equal(await active(B), 'overview');
			assert.equal(await selected(B), BRAVO);
			assert.equal(await shown(B), 'bravo');

			// Enter goes to the one box (board-lens: no second box for the thread), Esc comes back
			await page.keyboard.press('Enter');
			assert.equal(await active(B), 'say');
			assert.equal(await page.locator('textarea[id^="say"]').count(), 1, 'one box');
			await page.keyboard.press('Escape');
			assert.equal(await active(B), 'overview');
			assert.equal(await shown(B), 'bravo');

			// the places: Work, Yours, Made
			await page.keyboard.press('Shift+Tab');
			assert.equal(await pressed(B), 'work');
			assert.equal(await active(B), 'overview', 'Shift+Tab stays in the list');
			await page.keyboard.press('ArrowDown');
			const row = await page.evaluate(
				() => document.querySelector('#overview .work-row')?.dataset.thread ?? null
			);
			assert.ok(row, 'a Work row');
			assert.equal(await selected(B), 'thread:' + row, 'the first Work row');
			await page.getByRole('region', { name: 'Main conversation timeline' }).waitFor();
			assert.equal(row, 'inbox');
			await page.keyboard.press('Tab');
			assert.equal(await pressed(B), 'yours');
			await page.keyboard.press('3');
			assert.equal(await pressed(B), 'made');
			await page.keyboard.press('1');
			assert.equal(await pressed(B), 'work');
			await page.keyboard.press('2');
			assert.equal(await pressed(B), 'yours');

			// Esc in the list closes the thread and the mark
			await page.keyboard.press('Escape');
			await page
				.getByRole('region', { name: 'Main conversation timeline' })
				.waitFor({ state: 'detached' });
			assert.equal(await selected(B), null);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});

	test(`${browserType.name()}: at 1024px the arrows inspect the thread beside the chat, and Esc closes it`, async () => {
		const B = await open({ browserType, viewport: { width: 1024, height: 768 } });
		try {
			const page = B.page;
			await page.keyboard.press('ArrowDown');
			await page.locator(`${thread}[data-column="charlie"]`).waitFor();
			await page.keyboard.press('ArrowDown');
			await page.locator(`${thread}[data-column="bravo"]`).waitFor();
			assert.ok(await page.locator('.desk-chat').isVisible(), 'the chat stays');
			await page.keyboard.press('Enter');
			assert.equal(await active(B), 'say');
			await page.keyboard.press('Escape');
			await page.keyboard.press('Escape');
			await page.locator('.desk-chat').waitFor();
			assert.equal(await selected(B), null);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

test('chromium: a key on the picked card acts as its button does: a for Agree', async () => {
	const B = await open({ viewport: { width: 1440, height: 900 } });
	try {
		const posts = [];
		await B.page.route('**/v1/loom/letters', async (route) => {
			posts.push(route.request().postDataJSON());
			await route.continue();
		});
		await B.page.keyboard.press('ArrowDown');
		await B.page.locator(`${thread}[data-column="charlie"]`).waitFor();
		await B.page.keyboard.press('ArrowDown');
		assert.equal(await selected(B), BRAVO);
		await B.page.keyboard.press('r');
		await B.page.waitForTimeout(200);
		assert.equal(posts.length, 0, 'r is for an ask; a delivery has no answer button');
		await B.page.keyboard.press('a');
		await B.page.waitForFunction(
			() => document.querySelector('[data-yours-wish="w-bravo0000000"]') === null
		);
		assert.equal(posts.length, 1);
		assert.equal(posts[0].wish, 'w-bravo0000000');
		assert.equal(posts[0].verdict, 'agree');
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

// board-lens rule 3: an ask with no named replies still has its answer button (reply), so r answers every ask
test('chromium: r on a picked ask with no named replies puts the dot on it, and the letter sent is its answer', async () => {
	const raw = fixture();
	delete raw['thread/inbox'].board.calls.find((c) => c.kind === 'ask').choices;
	const B = await open({ parts: reindex(raw), viewport: { width: 1440, height: 900 } });
	try {
		const page = B.page;
		const ask = page.locator('#overview [data-yours-wish="w-charlie0000000"]');
		assert.deepEqual(await ask.locator('.actions button').allInnerTexts(), ['reply', 'later']);
		await ask.locator('p').first().click();
		await page.locator('#overview').focus();
		await page.keyboard.press('r');
		await ask.locator('[data-about-dot]').waitFor();
		assert.equal(await active(B), 'say');
		await page.locator('#say').fill('The grammar from the last release.');
		const post = page.waitForRequest(
			(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
		);
		await page.locator('#compose').getByRole('button', { name: 'send', exact: true }).click();
		const sent = (await post).postDataJSON();
		assert.equal(sent.body, 'The grammar from the last release.');
		assert.equal(sent.wish, 'w-charlie0000000');
		assert.equal(sent.verdict, 'agree');
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('chromium: at 390px the keys pick nothing', async () => {
	const B = await open({ viewport: { width: 390, height: 844 }, hasTouch: true });
	try {
		await B.page.keyboard.press('ArrowDown');
		await B.page.keyboard.press('j');
		await B.page.waitForTimeout(200);
		assert.equal(await selected(B), null);
		assert.equal(await B.page.locator('[data-sheet]').count(), 0);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
