// Slice 7 of the first screen: a verdict's result as one strip (rule 8), the result opened in the thread's sheet with
// accept and correct pinned (G6), and a verdict's two buttons (rule 7). Real touches at 390 px in both browsers.
// The fixture file is untouched: this test builds its own copy of bravo with two deliveries of different kinds, so the
// strip has to follow the call's delivery_id and not the last result.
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

// bravo with its pr verdict and forty more letters under the card, so the card scrolls out of the sheet
function manyLetters() {
	const parts = bravoPr();
	const part = parts['thread/bravo'];
	const seed = part.letters[0];
	for (let i = 0; i < 40; i++)
		part.letters.push({
			...seed,
			id: `s-test-brav1/more${i}`,
			at: at(50 + i),
			body: `a later letter, number ${i + 1}, so that the sheet has to scroll`,
			shown: undefined,
			wishes: undefined
		});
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
			assert.match(await strip.textContent(), /a link.*brnrd 0\.8\.0 · example\.test/);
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
	test(`${browserType.name()}: at 390px with many letters the pinned buttons never cover the write box, which stays in view`, async () => {
		const B = await open({
			parts: manyLetters(),
			browserType,
			viewport: { width: 390, height: 844 },
			hasTouch: true,
			opened: null
		});
		try {
			await B.page
				.locator(`#overview [data-yours-wish="${BRAVO}"] [data-strip]`)
				.tap({ timeout: 5000 });
			const panel = B.page.locator('[data-sheet="bravo"]');
			await panel.locator('.opened-result').waitFor({ timeout: 5000 });
			const scroller = panel.locator('.messages');
			assert.ok(
				(await scroller.evaluate((el) => el.scrollHeight - el.clientHeight)) > 600,
				'the sheet has letters enough to scroll well past the card'
			);
			const view = B.page.viewportSize();
			const seen = [];
			for (const at of [0, 0.25, 0.5, 1]) {
				// scrolling is the thing under test, not a tap
				await scroller.evaluate(
					(el, f) => (el.scrollTop = (el.scrollHeight - el.clientHeight) * f),
					at
				);
				const write = await panel.locator('#say').boundingBox();
				assert.ok(
					write && write.y >= 0 && write.y + write.height <= view.height,
					`write box in view at ${at}`
				);
				const btns = panel.locator('.btns.pinned-btns button');
				const first = (await btns.count()) ? await btns.nth(0).boundingBox() : null;
				const second = (await btns.count()) ? await btns.nth(1).boundingBox() : null;
				const shown = (b) => b && b.y < view.height && b.y + b.height > 0;
				for (const b of [first, second])
					if (shown(b))
						assert.ok(
							b.y + b.height <= write.y + 1,
							`pinned buttons end above the write box at ${at}`
						);
				seen.push([at, !!shown(first)]);
			}
			// at the top the buttons are in view; at the very end the card has scrolled away and its buttons went with it
			assert.deepEqual(seen[0], [0, true]);
			assert.deepEqual(seen.at(-1), [1, false]);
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
			await panel.locator('.opened-result').waitFor({ timeout: 5000 });
			assert.equal(
				await panel.locator('.sheet-call [data-wish]').getAttribute('data-wish'),
				SECOND
			);
			assert.match(await panel.locator('.opened-result').textContent(), /page two text/);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
	test(`${browserType.name()}: at 390px a strip opens its thread's sheet with the result, accept and correct stay pinned, correct writes to that thread`, async () => {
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
			await panel.locator('.opened-result').waitFor({ timeout: 5000 });
			assert.equal(await panel.locator('.opened-result').getAttribute('data-result'), 'change');
			assert.match(await panel.locator('.opened-result').textContent(), /Step 40/);
			const scroller = panel.locator('.messages');
			// The result is taller than the sheet, so its buttons are pinned for as long as the card is on the screen.
			// Past the card they leave with it: the many-letters test below holds that end.
			const over = await scroller.evaluate((el) => {
				const card = el.querySelector('.sheet-call').getBoundingClientRect();
				return card.bottom - el.getBoundingClientRect().top + el.scrollTop - el.clientHeight;
			});
			assert.ok(over > 100, 'the card runs past the foot of the sheet');
			const view = B.page.viewportSize();
			const btns = panel.locator('.btns.pinned-btns button');
			assert.deepEqual(await btns.allTextContents(), ['accept', 'correct']);
			for (const place of ['mid', 'end']) {
				// scrolling is the thing under test, not a tap
				await scroller.evaluate(
					(el, top) => (el.scrollTop = top),
					place === 'mid' ? over / 2 : over
				);
				for (let i = 0; i < 2; i++) {
					const box = await btns.nth(i).boundingBox();
					assert.ok(
						box &&
							box.y >= 0 &&
							box.y + box.height <= view.height &&
							box.x + box.width <= view.width,
						`button ${i} inside the viewport (${place})`
					);
				}
			}
			await scroller.evaluate((el) => (el.scrollTop = 0));
			const top = await btns.nth(1).boundingBox();
			assert.ok(top.y + top.height <= view.height, 'correct is in view at the top too');
			await btns.nth(1).tap({ timeout: 5000 });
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
