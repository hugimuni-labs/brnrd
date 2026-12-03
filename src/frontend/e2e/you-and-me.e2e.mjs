import { test } from 'node:test';
import assert from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const LONG = Array.from({ length: 12 }, (_, i) => `Line ${i + 1} of the report.`).join('\n');
function talk() {
	const parts = fixture();
	parts.index.presence = {
		state: 'working',
		body: 'codex',
		now: 'Checking the conversation sheet'
	};
	const message = (id, when, body, person = false) => ({
		id,
		at: at(when),
		from: person ? 'person:ada' : 's-inbox/x',
		body,
		person,
		threads: ['inbox']
	});
	parts['conversation/0'] = [message('old-1', 18, 'The first message is only in history.', true)];
	parts['conversation/1'] = [
		...Array.from({ length: 10 }, (_, i) => message(`mid-${i}`, 30 + i, 'An earlier message.')),
		message('out-1', 200, 'I merged the first slice.'),
		message('in-1', 202, 'Can you show me what changed?', true),
		message('out-2', 210, LONG)
	];
	return reindex(parts);
}

async function shot(B, name) {
	if (!process.env.YOU_SHOTS) return;
	await B.page.locator('.boot-glitch').waitFor({ state: 'detached' });
	await B.page.screenshot({ path: `${process.env.YOU_SHOTS}/${name}.png`, animations: 'disabled' });
}

// A desktop's chat is a standing column, not a sheet the seat opens: desk.e2e and chat.e2e read it there.
for (const width of [390]) {
	test(`The brnrd chat at ${width}px opens from the seat, starts at the newest, and loads older messages on scroll`, async () => {
		const B = await open({ parts: talk(), viewport: { width, height: 844 } });
		try {
			const { page } = B;
			const seat = page.getByRole('button', { name: 'Open brnrd', exact: true });
			const sheet = page.getByRole('region', { name: 'brnrd', exact: true });
			assert.equal(await sheet.count(), 0);
			await seat.click();
			const newest = sheet.getByText('Line 1 of the report.', { exact: false });
			await newest.waitFor();
			const scroller = sheet.locator('.messages');
			await page.waitForFunction(() => {
				const el = document.querySelector('.conversation-sheet .messages');
				return el && el.scrollHeight - el.scrollTop - el.clientHeight < 4;
			});
			assert.equal(
				B.requests.filter((p) => p.startsWith('/v1/loom/conversation/')).join(','),
				'/v1/loom/conversation/1'
			);
			const messages = sheet.locator('article');
			for (const text of await messages.allInnerTexts()) assert.match(text, /\d\d:\d\d/);
			assert.equal(await sheet.getByText('out-2', { exact: true }).count(), 0);
			await shot(B, `you-${width}`);
			await newest.click();
			assert.ok(await sheet.getByText('out-2', { exact: true }).isVisible());
			await scroller.evaluate((el) => {
				el.scrollTop = 0;
			});
			await sheet.getByText('The first message is only in history.').waitFor();
			await sheet.getByRole('button', { name: 'Close sheet' }).click();
			await sheet.waitFor({ state: 'detached' });
			const grip = page.getByRole('button', { name: 'Pull up brnrd', exact: true });
			const box = await grip.boundingBox();
			assert.ok(box);
			await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
			await page.mouse.down();
			await page.mouse.move(box.x + box.width / 2, box.y - 100, { steps: 6 });
			await page.mouse.up();
			await sheet.waitFor();
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

test('The brnrd chat at 1280px stands beside the places, starts at the newest, and loads older messages on scroll', async () => {
	const B = await open({ parts: talk(), viewport: { width: 1280, height: 844 } });
	try {
		const { page } = B;
		const chat = page.locator('.desk-chat');
		const newest = chat.getByText('Line 1 of the report.', { exact: false });
		await newest.waitFor();
		await page.waitForFunction(() => {
			const el = document.querySelector('.desk-chat .messages');
			return el && el.scrollHeight - el.scrollTop - el.clientHeight < 4;
		});
		assert.equal(
			B.requests.filter((p) => p.startsWith('/v1/loom/conversation/')).join(','),
			'/v1/loom/conversation/1'
		);
		for (const text of await chat.locator('article').allInnerTexts())
			assert.match(text, /\d\d:\d\d/);
		await shot(B, 'you-1280');
		await chat.locator('.messages').evaluate((el) => {
			el.scrollTop = 0;
		});
		await chat.getByText('The first message is only in history.').waitFor();
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

// His 12404: the loom leaves `body` out of a letter with no words, and the chat must still draw.
test('a message with no words draws in the chat at 1280px and 390px', async () => {
	const parts = talk();
	parts['conversation/1'].push({
		id: 'in-bare',
		at: at(212),
		from: 'person:ada',
		person: true,
		threads: ['inbox']
	});
	for (const viewport of [
		{ width: 1280, height: 844 },
		{ width: 390, height: 844 }
	]) {
		const B = await open({ parts: structuredClone(parts), viewport });
		try {
			const { page } = B;
			if (viewport.width < 800)
				await page.getByRole('button', { name: 'Open brnrd', exact: true }).click();
			const bare = page.locator('article[data-letter="in-bare"]');
			await bare.waitFor({ timeout: 10_000 });
			assert.equal(await bare.locator('.more').count(), 0);
			assert.equal(await page.getByText('The board could not be drawn').count(), 0);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	}
});
