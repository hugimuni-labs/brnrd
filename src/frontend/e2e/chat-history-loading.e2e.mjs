import { test } from 'node:test';
import { equal } from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';
import { webkit } from 'playwright';

function historyParts() {
	const parts = fixture();
	parts['conversation/0'] = [];
	parts['conversation/1'] = Array.from({ length: 30 }, (_, i) => ({
		id: 's-test-inbox/message-' + i,
		at: at(i + 100),
		body: 'Conversation message ' + i,
		from: 's-test-inbox',
		threads: ['inbox']
	}));
	return parts;
}

for (const [width, height] of [
	[375, 812],
	[1280, 800]
]) {
	test(`chat history announces loading, can retry and accepts an empty page at ${width}px`, async (t) => {
		const parts = historyParts();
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

for (const width of [390, 1440]) {
	test(`WebKit cold short chat remains still through staged page arrivals at ${width}px`, async (t) => {
		const parts = fixture();
		const message = (i) => ({
			id: 'cold-' + i,
			at: at(i + 100),
			from: 's-test-inbox',
			threads: ['inbox'],
			body: 'Cold conversation message ' + i
		});
		parts['conversation/0'] = [];
		parts['conversation/1'] = [message(49)];
		const B = await open({
			parts: reindex(parts),
			browserType: webkit,
			viewport: { width, height: 844 }
		});
		t.after(() => B.close());
		if (width < 800) await B.page.locator('#compose .face').click();
		const newest = B.page.locator('[data-letter="cold-49"]');
		await newest.waitFor();
		await B.page.evaluate(() => {
			window.chatFrames = [];
			window.chatSampling = true;
			const sample = () => {
				const row = document.querySelector('[data-letter="cold-49"]');
				if (row) window.chatFrames.push(row.getBoundingClientRect().bottom);
				if (window.chatSampling) requestAnimationFrame(sample);
			};
			requestAnimationFrame(sample);
		});
		await B.page.waitForFunction(() => window.chatFrames.length > 0);
		for (const count of [3, 15, 50]) {
			parts['conversation/1'] = Array.from({ length: count }, (_, i) => message(50 - count + i));
			B.loom.set(reindex(parts));
			await B.page.locator('[data-letter="cold-' + (50 - count) + '"]').waitFor();
			// Keep sampling for two frames after each row becomes visible.
			const sampled = await B.page.evaluate(() => window.chatFrames.length);
			await B.page.waitForFunction((previous) => window.chatFrames.length > previous + 1, sampled);
		}
		const frames = await B.page.evaluate(() => {
			window.chatSampling = false;
			return window.chatFrames;
		});
		equal(frames.length > 3, true);
		equal(Math.max(...frames) - Math.min(...frames) <= 2, true, JSON.stringify(frames));
	});
}

for (const width of [390, 1440]) {
	test(`a pressed long-chat letter holds, then folding restores arrival following at ${width}px`, async (t) => {
		const parts = fixture();
		const msg = (i, body = 'Earlier conversation message ' + i) => ({
			id: 'press-' + i,
			at: at(i + 100),
			from: 's-test-inbox',
			threads: ['inbox'],
			body
		});
		parts['conversation/0'] = Array.from({ length: 30 }, (_, i) => msg(i));
		parts['conversation/0'].push(
			msg(
				30,
				Array.from({ length: 16 }, (_, i) => 'Report line ' + i + ' with some words.').join('\n')
			),
			msg(31)
		);
		const B = await open({
			parts: reindex(parts),
			browserType: webkit,
			viewport: { width, height: 844 }
		});
		t.after(() => B.close());
		if (width < 800) await B.page.locator('#compose .face').click();
		const pane = B.page.locator('.conversation-messages');
		const row = pane.locator('[data-letter="press-30"]');
		await row.waitFor();
		await pane.evaluate((el) => {
			el.scrollTop = el.scrollHeight;
		});
		const frame = () =>
			B.page.evaluate(
				() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
			);
		await frame();
		const before = (await row.boundingBox()).y;
		await row.locator('.say').click();
		await frame();
		equal(
			Math.abs((await row.boundingBox()).y - before) <= 2,
			true,
			'pressed letter stays under the finger'
		);
		await row.locator('.say').click();
		await frame();
		parts['conversation/0'].push(msg(32, 'A new message after folding'));
		B.loom.set(reindex(parts));
		await pane.locator('[data-letter="press-32"]').waitFor();
		await frame();
		equal(
			await pane.evaluate((el) => Math.abs(el.scrollHeight - el.clientHeight - el.scrollTop) <= 2),
			true,
			'arriving content follows the bottom again'
		);
	});
}

for (const target of ['.chat-head h2', '#compose .face']) {
	test(`phone Back via ${target} keeps the draft while older chat is stalled`, async (t) => {
		const parts = historyParts();
		const B = await open({
			parts: reindex(parts),
			viewport: { width: 375, height: 812 },
			hasTouch: true,
			browserType: webkit,
			navigationTimeout: 90_000
		});
		t.after(() => B.close());
		const { page } = B;
		const chat = page.locator('.conversation-sheet');
		await page.locator('#compose .face').tap();
		await chat.getByText('Conversation message 29').waitFor();
		await chat.locator('#say').fill('keep this draft');
		const pending = page.waitForRequest('**/v1/loom/conversation/0');
		await page.route('**/v1/loom/conversation/0', () => {});
		await chat.locator('.conversation-messages').evaluate((pane) => (pane.scrollTop = 0));
		await pending;
		await chat.locator(target).tap();
		await chat.waitFor({ state: 'detached', timeout: 1500 });
		equal(await page.locator('#say').inputValue(), 'keep this draft');
	});
}
