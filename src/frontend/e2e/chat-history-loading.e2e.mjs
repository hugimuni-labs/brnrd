import { test } from 'node:test';
import { equal } from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';
import { webkit } from 'playwright';

for (const [width, height] of [
	[375, 812],
	[1280, 800]
]) {
	test(`chat history announces loading, can retry and accepts an empty page at ${width}px`, async (t) => {
		const parts = fixture();
		parts['conversation/0'] = [];
		parts['conversation/1'] = Array.from({ length: 30 }, (_, i) => ({
			id: 's-test-inbox/message-' + i,
			at: at(i + 100),
			body: 'Conversation message ' + i,
			from: 's-test-inbox',
			threads: ['inbox']
		}));
		const B = await open({
			parts: reindex(parts),
			viewport: { width, height },
			hasTouch: width < 800,
			navigationTimeout: 90_000
		});
		t.after(() => B.close());
		const { page } = B;
		const chat = page.locator(width < 800 ? '.conversation-sheet' : '.desk-chat');
		if (width < 800) await page.locator('#compose .face').tap();
		const editor = chat.locator('#say');
		const rows = chat.locator('.conversation-messages');
		await rows.getByText('Conversation message 29').waitFor();
		await editor.fill('A draft during history loading');
		let calls = 0;
		await page.route('**/v1/loom/conversation/0', async (route) => {
			if (++calls === 1) {
				await new Promise((resolve) => setTimeout(resolve, 5000));
				await route.fulfill({ status: 503 });
			} else await route.fulfill({ json: [] });
		});
		await rows.evaluate((pane) => {
			pane.scrollTop = 0;
		});
		const spinner = rows.getByRole('status').filter({ hasText: 'Loading older messages' });
		await spinner.waitFor();
		equal(await spinner.locator('.spinner').isVisible(), true);
		equal(await editor.evaluate((el) => el === document.activeElement), true);
		await rows.getByRole('button', { name: /Try again/ }).waitFor();
		equal(await editor.evaluate((el) => el === document.activeElement), true);
		await rows.getByRole('button', { name: /Try again/ }).click();
		await spinner.waitFor({ state: 'hidden' });
		equal(await rows.getByRole('button', { name: /Try again|Older messages/ }).count(), 0);
		equal(calls, 2);
		equal(await editor.inputValue(), 'A draft during history loading');
		equal(B.errors.length, 0, B.errors.join('\n'));
	});
}

for (const [width, height] of [
	[375, 812],
	[1280, 800]
]) {
	test(`nonempty older history preserves the visible message at ${width}px`, async (t) => {
		const parts = fixture();
		const message = (i) => ({
			id: 's-test-inbox/history-' + i,
			at: at(i + 100),
			body: 'History message ' + i,
			from: 's-test-inbox',
			threads: ['inbox']
		});
		parts['conversation/0'] = Array.from({ length: 20 }, (_, i) => message(i));
		parts['conversation/1'] = Array.from({ length: 30 }, (_, i) => message(i + 20));
		const B = await open({
			parts: reindex(parts),
			viewport: { width, height },
			hasTouch: width < 800,
			navigationTimeout: 90_000
		});
		t.after(() => B.close());
		const { page } = B;
		const chat = page.locator(width < 800 ? '.conversation-sheet' : '.desk-chat');
		if (width < 800) await page.locator('#compose .face').tap();
		const rows = chat.locator('.conversation-messages');
		const editor = chat.locator('#say');
		const anchor = rows.locator('[data-letter="s-test-inbox/history-20"]');
		await anchor.waitFor();
		await editor.fill('Keep this draft and focus');
		let release;
		const ready = new Promise((resolve) => (release = resolve));
		await page.route('**/v1/loom/conversation/0', async (route) => {
			await ready;
			await route.continue();
		});
		await rows.evaluate((pane) => {
			pane.scrollTop = 0;
		});
		const spinner = rows.getByRole('status').filter({ hasText: 'Loading older messages' });
		await spinner.waitFor();
		const top = () =>
			anchor.evaluate(
				(el) => el.getBoundingClientRect().top - el.closest('.messages').getBoundingClientRect().top
			);
		const before = await top();
		release();
		await rows.getByText('History message 0', { exact: true }).waitFor();
		await spinner.waitFor({ state: 'hidden' });
		await page.evaluate(
			() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
		);
		const after = await top();
		t.diagnostic(`anchor top ${before}px → ${after}px`);
		equal(Math.abs(after - before) <= 1, true, 'same message stays within one pixel');
		equal(await editor.inputValue(), 'Keep this draft and focus');
		equal(await editor.evaluate((el) => el === document.activeElement), true);
	});
}

for (const width of [390, 1440]) {
	test(`WebKit keeps the newest message pinned during late content growth at ${width}px`, async (t) => {
		const parts = fixture();
		parts['conversation/0'] = Array.from({ length: 8 }, (_, i) => ({
			id: 's-test-inbox/growth-' + i,
			at: at(i + 100),
			body: 'Late layout message ' + i,
			from: 's-test-inbox',
			threads: ['inbox']
		}));
		const B = await open({
			parts: reindex(parts),
			browserType: webkit,
			viewport: { width, height: 844 },
			hasTouch: width < 800
		});
		t.after(() => B.close());
		if (width < 800) await B.page.locator('#compose .face').tap();
		const rows = B.page.locator('.conversation-messages');
		await rows.getByText('Late layout message 7', { exact: true }).waitFor();
		const gaps = await rows.evaluate(async (pane) => {
			const samples = [];
			const target = pane.querySelector('[data-letter="s-test-inbox/growth-0"]');
			for (let frame = 0; frame < 24; frame++) {
				if (frame % 6 === 0) target.style.paddingBottom = (frame + 6) * 20 + 'px';
				await new Promise(requestAnimationFrame);
				samples.push(pane.scrollHeight - pane.clientHeight - pane.scrollTop);
			}
			return samples;
		});
		equal(
			gaps.every((gap) => Math.abs(gap) <= 2),
			true,
			JSON.stringify(gaps)
		);
	});
}
