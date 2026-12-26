import { test } from 'node:test';
import { equal } from 'node:assert/strict';
import { webkit } from 'playwright';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

test('a phone reload restores the Work tab and an older letter, and clears stale sheets', async (t) => {
	const parts = fixture();
	const thread = parts['thread/bravo'];
	for (let i = 0; i < 36; i++) {
		thread.letters.push({
			id: 'bravo-history-' + i,
			at: at(100 + i),
			from: 's-test-brav1',
			body: 'Outreach note ' + i,
			threads: ['bravo']
		});
	}
	const { page, close } = await open({
		parts: reindex(parts),
		browserType: webkit,
		hasTouch: true,
		viewport: { width: 390, height: 844 }
	});
	t.after(close);
	const work = page.getByRole('button', { name: /^Work/ });
	await work.tap();
	await page.locator('#overview [aria-label="Work"] [data-thread="bravo"]').tap();
	const sheet = page.locator('[data-sheet="bravo"]');
	const letter = sheet.locator('[data-letter="bravo-history-17"]');
	await letter.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'instant' }));
	const anchor = await sheet.locator('.messages').evaluate((pane) => {
		const bounds = pane.getBoundingClientRect();
		return [...pane.querySelectorAll('[data-letter]')].find((row) => {
			const rect = row.getBoundingClientRect();
			return rect.bottom > bounds.top && rect.top < bounds.bottom;
		}).dataset.letter;
	});
	await page.reload();
	await page.locator('[data-boot]').waitFor({ state: 'detached' });
	equal(await work.getAttribute('aria-pressed'), 'true');
	await page.waitForFunction(
		(id) => {
			const pane = document.querySelector('[data-sheet="bravo"] .messages');
			const row = pane?.querySelector('[data-letter="' + CSS.escape(id) + '"]');
			if (!row) return false;
			const bounds = pane.getBoundingClientRect();
			const rect = row.getBoundingClientRect();
			return rect.bottom > bounds.top && rect.top < bounds.bottom;
		},
		anchor,
		{ timeout: 5000 }
	);
	await sheet.getByRole('button', { name: 'back to the overview' }).tap();
	await sheet.waitFor({ state: 'detached', timeout: 5000 });
	equal(await work.getAttribute('aria-pressed'), 'true');
	await page.addInitScript(() => {
		const seed = sessionStorage.getItem('test.phone.resume');
		if (!seed) return;
		localStorage.setItem('board.place', seed);
		sessionStorage.removeItem('test.phone.resume');
	});
	for (const missing of ['bravo', 'removed-thread']) {
		await page.evaluate(
			({ id, at }) => {
				const place = JSON.parse(localStorage.getItem('board.place'));
				place.opened = id;
				place.phone = { tab: 'work', sheet: id, letter: { id: 'removed-letter', at } };
				sessionStorage.setItem('test.phone.resume', JSON.stringify(place));
			},
			{ id: missing, at: at(117) }
		);
		await page.reload();
		await page.waitForFunction(() => {
			const place = JSON.parse(localStorage.getItem('board.place'));
			return place?.phone?.tab === 'work' && place.phone.sheet === null;
		});
		equal(await work.getAttribute('aria-pressed'), 'true');
		equal(await page.locator('#board .as-sheet').count(), 0);
	}
});
