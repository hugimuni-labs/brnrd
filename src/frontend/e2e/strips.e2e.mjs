// Delivery links use the thread timeline, with exact delivery IDs and actions at phone widths.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const BRAVO = 'w-bravo0000000';
const LONG = Array.from(
	{ length: 40 },
	(_, i) => `Step ${i + 1}: what changed in words, so the result scrolls under the two buttons.`
).join(' ');

function bravoPr() {
	const parts = fixture();
	parts['thread/bravo'].wishes[0].results = [
		{
			ref: 'threads/bravo/v1.md',
			kind: 'doc',
			line: 'bravo v1',
			at: at(24),
			delivered: true,
			delivery_id: 'd-1'
		},
		{
			ref: 'https://github.com/hugimuni-labs/brnrd/pull/7',
			kind: 'pr',
			line: LONG,
			at: at(30),
			delivered: true,
			delivery_id: 'd-2'
		}
	];
	const call = parts['thread/inbox'].board.calls.find((c) => c.wish === BRAVO);
	call.delivery_id = 'd-2';
	call.at = at(30);
	call.ref = 'https://github.com/hugimuni-labs/brnrd/pull/7';
	return reindex(parts);
}

// a second verdict in the same thread, newer than bravo's, with a file result: its strip must open its own result
const SECOND = 'w-bravo2000000';
function twoVerdicts() {
	const parts = bravoPr();
	const w = parts['thread/bravo'].wishes[0];
	parts['thread/bravo'].wishes.push({
		...w,
		wish: SECOND,
		line: 'the second page',
		results: [
			{
				ref: 'threads/bravo/page2.md',
				kind: 'file',
				line: 'page two text',
				at: at(40),
				delivered: true,
				delivery_id: 'd-9'
			}
		],
		verdict: null
	});
	parts['thread/inbox'].board.calls.push({
		kind: 'verdict',
		wish: SECOND,
		line: 'the second page',
		at: at(40),
		delivery_id: 'd-9',
		ref: 'threads/bravo/page2.md',
		result: 'page two text'
	});
	return reindex(parts);
}

// Add later letters so the delivery is above the newest part of the sheet.
function manyLetters() {
	const parts = bravoPr();
	const part = parts['thread/bravo'];
	const seed = part.letters[0];
	for (let i = 0; i < 420; i++)
		part.letters.push({
			...seed,
			id: `s-test-brav1/more${i}`,
			at: i < 200 ? at(-200 + i) : at(50 + i - 200),
			body: `a later letter, number ${i + 1}, so that the sheet has to scroll`,
			shown: undefined,
			wishes: undefined
		});
	part.letters.sort((a, b) => a.at.localeCompare(b.at));
	part.count = part.letters.length;
	return reindex(parts);
}

// a third verdict in bravo whose result is a link
const LINK = 'w-bravo3000000';
function withLink() {
	const parts = bravoPr();
	const w = parts['thread/bravo'].wishes[0];
	parts['thread/bravo'].wishes.push({
		...w,
		wish: LINK,
		line: 'the release is out',
		results: [
			{
				ref: 'https://example.test/release',
				kind: 'url',
				line: 'brnrd 0.8.0',
				at: at(41),
				delivered: true,
				delivery_id: 'd-8'
			}
		],
		verdict: null
	});
	parts['thread/inbox'].board.calls.push({
		kind: 'verdict',
		wish: LINK,
		line: 'the release is out',
		at: at(41),
		delivery_id: 'd-8',
		ref: 'https://example.test/release',
		result: 'brnrd 0.8.0'
	});
	return reindex(parts);
}

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: at 390px a link strip is a link: it opens in the browser and no sheet`, async () => {
		const B = await open({
			parts: withLink(),
			browserType,
			viewport: { width: 390, height: 844 },
			hasTouch: true,
			opened: null
		});
		try {
			await B.page
				.context()
				.route('https://example.test/**', (route) =>
					route.fulfill({ status: 200, contentType: 'text/html', body: '<p>release</p>' })
				);
			const strip = B.page.locator(`#overview [data-yours-wish="${LINK}"] [data-strip]`);
			await strip.waitFor();
			assert.equal(await strip.evaluate((el) => el.tagName), 'A');
			assert.equal(await strip.getAttribute('href'), 'https://example.test/release');
			assert.match(await strip.textContent(), /a link.*example\.test/);
			const [popup] = await Promise.all([
				B.page.waitForEvent('popup'),
				strip.tap({ timeout: 5000 })
			]);
			assert.equal(popup.url(), 'https://example.test/release');
			assert.equal(await B.page.locator('[data-sheet]').count(), 0, 'a link opens no sheet');
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
	test(`${browserType.name()}: a result opens the exact delivery without paging past its history`, async () => {
		const parts = manyLetters();
		const B = await open({ parts, browserType, viewport: { width: 390, height: 844 } });
		try {
			const pages = [];
			B.page.on('request', (request) => {
				const url = new URL(request.url());
				if (url.pathname === '/v1/loom/thread/bravo' && url.searchParams.has('before')) {
					pages.push(url);
				}
			});
			const card = B.page.locator(`#overview [data-yours-wish="${BRAVO}"]`);
			const strip = card.locator('[data-strip]');
			await strip.click();
			const panel = B.page.locator('[data-sheet="bravo"]');
			const delivery = panel.locator('[data-item="d-2"]');
			await delivery.waitFor();
			await B.page.waitForFunction(() => {
				const row = document.querySelector('[data-sheet="bravo"] [data-item="d-2"]');
				if (!row) return false;
				const pane = row.closest('.messages').getBoundingClientRect();
				const box = row.getBoundingClientRect();
				return box.top >= pane.top - 1 && box.top < pane.bottom;
			});
			assert.equal(pages.length, 1);
			const older = panel.getByRole('button', { name: 'Older messages' });
			const y = () => delivery.evaluate((row) => row.getBoundingClientRect().top);
			const before = await y();
			await older.evaluate((button) => button.click());
			await panel.locator('[data-letter="s-test-brav1/more0"]').waitFor({ state: 'attached' });
			assert.equal(pages.length, 2);
			assert.ok(Math.abs((await y()) - before) <= 1, 'prepending retains the delivery position');
			assert.doesNotMatch(await strip.textContent(), /Step 40/);
			assert.match(await delivery.textContent(), /Step 40/);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
	test(`${browserType.name()}: at 390px the strip of a second verdict in a thread opens that verdict, not the thread's first`, async () => {
		const B = await open({
			parts: twoVerdicts(),
			browserType,
			viewport: { width: 390, height: 844 },
			hasTouch: true,
			opened: null
		});
		try {
			const strip = B.page.locator(`#overview [data-yours-wish="${SECOND}"] [data-strip]`);
			await strip.waitFor();
			assert.equal(await strip.getAttribute('data-strip'), 'file');
			await strip.tap({ timeout: 5000 });
			const panel = B.page.locator('[data-sheet="bravo"]');
			const delivery = panel.locator('[data-item="d-9"]');
			await delivery.waitFor({ timeout: 5000 });
			assert.match(await delivery.textContent(), /page two text/);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
	test(`${browserType.name()}: at 390px the open sheet can correct the exact delivery`, async () => {
		const B = await open({
			parts: bravoPr(),
			browserType,
			viewport: { width: 390, height: 844 },
			hasTouch: true,
			opened: null
		});
		try {
			const card = B.page.locator(`#overview [data-yours-wish="${BRAVO}"]`);
			await card.waitFor();
			// exactly two buttons, accept then correct; the strip is one button above them, not a third answer
			assert.deepEqual(await card.locator('.actions button').allTextContents(), [
				'Agree',
				'Correct'
			]);
			const strip = card.locator('[data-strip]');
			assert.equal(await strip.getAttribute('data-strip'), 'change');
			assert.match(await strip.textContent(), /a code change/);
			await strip.tap({ timeout: 5000 });
			const panel = B.page.locator('[data-sheet="bravo"]');
			const delivery = panel.locator('[data-item="d-2"]');
			await delivery.waitFor({ timeout: 5000 });
			assert.equal(await delivery.locator('[data-result]').getAttribute('data-result'), 'change');
			assert.match(await delivery.textContent(), /Step 40/);
			await delivery.getByRole('button', { name: 'correct', exact: true }).tap({ timeout: 5000 });
			await B.page.waitForFunction(() => document.activeElement?.id === 'say');
			assert.equal(await B.page.locator('#say').inputValue(), '', 'correct pastes nothing');
			await B.page.locator('#compose.about').waitFor();
			const before = B.loom.sent.length;
			await B.page.keyboard.type('the second page is missing');
			await panel.getByRole('button', { name: /^send(?: to .+)?$/ }).tap({ timeout: 5000 });
			for (let i = 0; i < 100 && B.loom.sent.length === before; i++)
				await B.page.waitForTimeout(50);
			const sent = B.loom.sent.at(-1);
			assert.deepEqual(
				{
					thread: sent.thread,
					wish: sent.wish,
					verdict: sent.verdict,
					delivery_id: sent.delivery_id
				},
				{ thread: 'bravo', wish: BRAVO, verdict: 'correct', delivery_id: 'd-2' }
			);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

test('desktop Yours retains actions while its delivery is plain history', async () => {
	const B = await open({ parts: bravoPr(), viewport: { width: 1591, height: 825 }, opened: null });
	try {
		const card = B.page.locator(`#overview [data-yours-wish="${BRAVO}"]`);
		await card.locator('[data-strip]').click();
		const delivery = B.page.locator('[data-column="bravo"] [data-item="d-2"]');
		await delivery.waitFor();
		assert.ok(await card.getByRole('button', { name: 'Correct', exact: true }).isVisible());
		assert.equal(await delivery.locator('[data-act]').count(), 0);
		await B.page.locator('[data-phone-place="work"]').click();
		assert.ok(await delivery.getByRole('button', { name: 'correct', exact: true }).isVisible());
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
