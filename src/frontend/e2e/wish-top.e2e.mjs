// The thread's wish on top of its page, read as a record (12809, 12822, 12824). It is one pinned line until
// tapped, at every width. Open, its rows are numbered 1 to n on screen and met rows fold to one line. A tapped row
// stands alone with its story (asked, reworded, the earlier words struck) and draws its line to the letters behind
// it, the newest scrolled in under the pin. A letter says what it changed in the screen's numbers.
import { after, test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const ASKED = 's-test-brav1/a2';
// the newest filler letter rewords rows 1 and 2 as rows 5 and 6
const REWORDED = 's-test-brav1/f29';
// the same rewording, by a letter in the middle of the thread
const MID = 's-test-brav1/f12';
// a person's letter the page does not hold: older than the conversation's window, known only to the beads
const AWAY = 'letter:cloud:telegram:42:12777';
const parts = (reworded = REWORDED, away = false) => {
	const p = fixture();
	const wish = p['thread/bravo'].wishes[0];
	wish.state = 'granting';
	wish.needs = {
		total: 3,
		met: 1,
		open: 2,
		proposed: 0,
		checked: 1,
		rows: [
			{ n: 1, words: 'one screen', state: 'changed', by_row: 5, letter: ASKED },
			{ n: 2, words: 'a link', state: 'changed', by_row: 6, letter: ASKED },
			{ n: 3, words: 'a film', state: 'dropped', letter: ASKED },
			{ n: 4, words: 'the headline', state: 'met', met_by: 'checked', letter: ASKED },
			{ n: 5, words: 'six screens', state: 'open', letter: reworded },
			{ n: 6, words: 'a playground link', state: 'open', letter: away ? AWAY : reworded }
		]
	};
	if (away) {
		p.beads[AWAY] = [
			null,
			'person',
			'person:ada',
			'2026-10-26T09:12:00Z',
			'You are right, I was logged in as the test account'
		];
		p.index.person_names = { ada: 'Ada' };
	}
	// enough letters that the pane scrolls, so the pin is seen holding over them
	const t = p['thread/bravo'];
	const base = t.letters.find((l) => l.id === ASKED);
	for (let i = 0; i < 30; i++)
		t.letters.push({
			...base,
			id: `s-test-brav1/f${i}`,
			body: `step ${i} landed`,
			at: `2026-10-27T10:${String(i).padStart(2, '0')}:00Z`
		});
	return reindex(p);
};

let B;
after(() => B?.close());

const show = async (page) => {
	await page.evaluate(() => window.__board.go('bravo'));
	await page.waitForFunction(() => window.__board.onScreen === 'bravo');
	const top = page.locator('[data-column="bravo"] .wish-top[data-wish="w-bravo0000000"]');
	await top.waitFor({ state: 'attached' });
	return top;
};
const letter = (id) => B.page.locator(`[data-column="bravo"] [data-letter="${id}"]`);
// a letter in the pane's view below the pinned wish; with under, within a line of the pin's bottom
const inSight = ({ id, under }) => {
	const l = document.querySelector(`[data-column="bravo"] [data-letter="${id}"]`);
	const pin = l?.closest('.timeline')?.querySelector('.wish-tops');
	const pane = l?.closest('.messages');
	if (!l || !pin || !pane) return false;
	const box = l.getBoundingClientRect();
	const gap = box.top - pin.getBoundingClientRect().bottom;
	return gap >= 0 && box.bottom <= pane.getBoundingClientRect().bottom && (!under || gap < 40);
};
// every line ends on a row's own left edge, inside the wish's box (12832)
const endsOnRows = async (top) => {
	const ends = await top.evaluate((el) => {
		const svg = el.closest('.timeline').querySelector('.trace-lines svg').getBoundingClientRect();
		const paths = [...el.closest('.timeline').querySelectorAll('.trace-lines path')];
		return {
			ends: paths.map((p) => svg.left + Number(p.getAttribute('d').split(' ').at(-1))),
			lanes: paths.map((p) => p.getAttribute('d').split(' ')[4]),
			rows: [...el.querySelectorAll('li[data-row]')].map((r) => r.getBoundingClientRect().left),
			box: el.getBoundingClientRect().left
		};
	});
	assert.ok(ends.ends.length, 'lines drawn');
	// one trunk: the lines from one pick share their lane in the gutter, branching only at the rows
	assert.equal(new Set(ends.lanes).size, 1, `lanes ${ends.lanes}`);
	for (const x of ends.ends) {
		assert.ok(x > ends.box, `line ends at ${x}, inside the box from ${ends.box}`);
		assert.ok(
			ends.rows.some((r) => Math.abs(r - x) < 1),
			`line ends at ${x} on a row edge ${ends.rows}`
		);
	}
};
const texts = (l) => l.evaluateAll((xs) => xs.map((x) => x.innerText.trim()));

test('on a desktop the wish is one line until tapped, then its rows numbered 1 to n', async () => {
	B = await open({ viewport: { width: 1440, height: 900 }, parts: parts() });
	const top = await show(B.page);
	const pin = top.locator('.wish-pin');
	assert.match(await pin.innerText(), /1\/3\s+bravo happens/);
	assert.equal(await pin.getAttribute('aria-expanded'), 'false');
	assert.equal(await top.locator('.wish-body').isVisible(), false);
	await pin.click();
	const live = top.locator(':scope .wish-body > .wish-top-rows > li');
	assert.deepEqual(await live.evaluateAll((l) => l.map((x) => x.dataset.row)), ['5', '6']);
	// ledger rows 5 and 6 read as 2 and 3: the met row 4 is 1, and rows 1 to 3 live only in histories
	assert.deepEqual(await texts(live.locator('.row-pick .n')), ['2', '3']);
	assert.equal(await top.locator('.rows-met summary').innerText(), '1 met');
	assert.equal(await top.locator('.rows-gone').count(), 0);
	// each letter says what it changed, in the screen's numbers
	assert.equal(
		(await letter(ASKED).locator('.letter-change').innerText()).replace(/\s+/g, ' '),
		'→ wish: added row 1 · added rows 2, 3, reworded since · added a row since dropped'
	);
	assert.equal(
		(await letter(REWORDED).locator('.letter-change').innerText()).replace(/\s+/g, ' '),
		'→ wish: reworded rows 2, 3'
	);
});

test('a tapped row stands alone with its story and draws its line to its letters', async () => {
	const top = B.page.locator('[data-column="bravo"] .wish-top[data-wish="w-bravo0000000"]');
	await top.locator('li[data-row="5"] .row-pick').click();
	const rows = top.locator(':scope .wish-body > .wish-top-rows > li');
	assert.deepEqual(await rows.evaluateAll((l) => l.map((x) => x.dataset.row)), ['5']);
	const story = top.locator('li[data-row="5"] .row-story > li');
	const steps = await texts(story);
	assert.equal(steps.length, 2, steps.join(' | '));
	assert.match(steps[0], /^asked\b/);
	assert.match(steps[1], /^reworded\b.*step 29 landed/);
	assert.equal(await story.nth(0).locator('del').innerText(), 'one screen');
	assert.equal(await top.locator('.all-rows').innerText(), 'all 3 rows');
	assert.equal(await top.locator('.rows-met').count(), 0);
	// the two letters behind it are lit, the rest dimmed, and lines run to them through the gutter
	await letter(ASKED).and(B.page.locator('.wish-lit')).waitFor();
	await letter(REWORDED).and(B.page.locator('.wish-lit')).waitFor();
	assert.match(await letter('s-test-brav1/f5').getAttribute('class'), /trace-dim/);
	// one line, to the letter in sight: the first letter sits up under the pin, and draws none into the box (12832)
	const lines = B.page.locator('[data-column="bravo"] .trace-lines path.ancestor');
	await lines.first().waitFor({ state: 'attached' });
	await B.page.waitForFunction(inSight, { id: REWORDED, under: false });
	assert.equal(await lines.count(), 1);
	// that newest letter is in sight below the pin: here the pane's own end, so it cannot rise further
	if (process.env.HEAD_SHOTS)
		await B.page.screenshot({ path: `${process.env.HEAD_SHOTS}/wish-top-row.png` });
	await top.locator('.all-rows').click();
	assert.deepEqual(await rows.evaluateAll((l) => l.map((x) => x.dataset.row)), ['5', '6']);
	assert.equal(await B.page.locator('[data-column="bravo"] .trace-lines path.ancestor').count(), 0);
});

test('a row whose letters are far up the thread scrolls its newest letter in just under the pin', async () => {
	const top = B.page.locator('[data-column="bravo"] .wish-top[data-wish="w-bravo0000000"]');
	await top.locator('.rows-met summary').click();
	await top.locator('li[data-row="4"] .row-pick').click();
	const steps = await texts(top.locator('li[data-row="4"] .row-story > li'));
	assert.match(steps.at(-1), /^met, checked against a file$/);
	await B.page.waitForFunction(inSight, { id: ASKED, under: true });
	await top.locator('.all-rows').click();
});

test('a picked letter lights the rows it wrote', async () => {
	const top = B.page.locator('[data-column="bravo"] .wish-top[data-wish="w-bravo0000000"]');
	await letter(REWORDED).locator('.letter-change').click();
	await top.locator('li[data-row="5"].lit').waitFor();
	await top.locator('li[data-row="6"].lit').waitFor();
	// it opens the wish to those rows only, and one line runs from it into the box to each row's own edge (12832)
	const rows = top.locator(':scope .wish-body > .wish-top-rows > li');
	assert.deepEqual(await rows.evaluateAll((l) => l.map((x) => x.dataset.row)), ['5', '6']);
	assert.equal(await top.locator('.rows-met').count(), 0);
	const lines = B.page.locator('[data-column="bravo"] .trace-lines path');
	await lines.nth(1).waitFor({ state: 'attached' });
	assert.equal(await lines.count(), 2);
	await endsOnRows(top);
	await top.locator('.all-rows').click();
	await top.locator('.rows-met').waitFor();
	await B.close();
	B = undefined;
});

test('on a phone the pin holds over the newest letters, and a tap opens its rows', async () => {
	B = await open({ viewport: { width: 390, height: 844 }, hasTouch: true, parts: parts() });
	const top = await show(B.page);
	const pin = top.locator('.wish-pin');
	await pin.waitFor();
	assert.equal(await pin.getAttribute('aria-expanded'), 'false');
	assert.equal(await top.locator('.wish-body').isVisible(), false);
	const pane = await top.evaluate((el) => {
		const m = el.closest('.messages');
		return {
			scrolled: m.scrollTop > 0,
			bottom: m.scrollTop + m.clientHeight >= m.scrollHeight - 2,
			top: m.getBoundingClientRect().top
		};
	});
	assert.ok(pane.scrolled && pane.bottom, 'the thread opens scrolled to its newest letter');
	const box = await pin.boundingBox();
	assert.ok(Math.abs(box.y - pane.top) < 4, `pin at ${box.y}, pane at ${pane.top}`);
	await pin.tap();
	assert.equal(await pin.getAttribute('aria-expanded'), 'true');
	await top.locator('.wish-body li[data-row="5"]').waitFor();
	if (process.env.HEAD_SHOTS)
		await B.page.screenshot({ path: `${process.env.HEAD_SHOTS}/wish-top-phone.png` });
	await pin.tap();
	assert.equal(await top.locator('.wish-body').isVisible(), false);
	await B.close();
	B = undefined;
});

test('on a phone a picked letter opens the wish to its rows and stays in sight above the composer', async () => {
	B = await open({ viewport: { width: 390, height: 844 }, hasTouch: true, parts: parts(MID) });
	const top = await show(B.page);
	assert.equal(await top.locator('.wish-pin').getAttribute('aria-expanded'), 'false');
	// the letter read just under the closed pin, where the opening wish would cover it
	await letter(MID).evaluate((el) => {
		const pane = el.closest('.messages');
		const pin = pane.querySelector('.wish-tops').getBoundingClientRect().bottom;
		pane.scrollBy({ top: el.getBoundingClientRect().top - pin - 4 });
	});
	await letter(MID).locator('.letter-change').tap();
	await top.locator('li[data-row="5"].lit').waitFor();
	const lines = B.page.locator('[data-column="bravo"] .trace-lines path');
	await lines.nth(1).waitFor({ state: 'attached' });
	assert.equal(await lines.count(), 2);
	await endsOnRows(top);
	// below the pinned wish and wholly clear of the composer, once the scroll settles
	await B.page.waitForFunction((id) => {
		const l = document.querySelector(`[data-column="bravo"] [data-letter="${id}"]`);
		const pin = l?.closest('.timeline')?.querySelector('.wish-tops');
		const compose = document.getElementById('compose')?.closest('.write-area');
		if (!l || !pin || !compose) return false;
		const box = l.getBoundingClientRect();
		return (
			box.top >= pin.getBoundingClientRect().bottom &&
			box.bottom <= compose.getBoundingClientRect().top
		);
	}, MID);
	if (process.env.HEAD_SHOTS)
		await B.page.screenshot({ path: `${process.env.HEAD_SHOTS}/wish-top-phone-letter.png` });
});

// his draft-5c4ef2e4: a row whose letter lives in another thread drew no line and showed the letter's raw id
test('a row whose letter is in another thread names it in place; a row whose letter is here draws its line', async () => {
	await B?.close();
	B = await open({
		viewport: { width: 1440, height: 900 },
		parts: parts(REWORDED, true),
		timezoneId: 'UTC',
		fixedTime: new Date('2026-12-31T12:00:00Z')
	});
	const top = await show(B.page);
	await top.locator('.wish-pin').click();
	const lines = B.page.locator('[data-column="bravo"] .trace-lines path.ancestor');
	// row 6 was asked in this thread and reworded by a letter that is nowhere on this page: the rewording reads the
	// sender, the date and the words in place, and the one line runs to the letter that is here
	await top.locator('li[data-row="6"] .row-pick').click();
	const away = top.locator('li[data-row="6"] .row-story [data-letter-away]');
	await away.locator('q').waitFor();
	const steps = await texts(top.locator('li[data-row="6"] .row-story > li'));
	assert.equal(steps.length, 2, steps.join(' | '));
	assert.match(steps[0], /^asked .* · on it: thread bravo\b/);
	const reply = '· Ada: You are right, I was logged in as the test account';
	assert.equal(steps[1], `reworded 26 Oct 09:12 ${reply}`);
	await B.page.clock.setFixedTime(new Date('2027-01-01T12:00:00Z'));
	const crossYear = `reworded 26 Oct 2026 09:12 ${reply}`;
	await top.getByText(crossYear, { exact: true }).waitFor();
	assert.equal((await texts(top.locator('li[data-row="6"] .row-story > li')))[1], crossYear);
	assert.doesNotMatch(steps.join(' '), /letter:|telegram/);
	assert.equal(await top.locator('li[data-row="6"] .row-letter').count(), 1);
	await lines.first().waitFor({ state: 'attached' });
	assert.equal(await lines.count(), 1);
	await letter(ASKED).and(B.page.locator('.wish-lit')).waitFor();
	if (process.env.HEAD_SHOTS)
		await B.page.screenshot({ path: `${process.env.HEAD_SHOTS}/wish-top-away.png` });
	// row 5's letters are cards in this thread: the line runs to the newest
	await top.locator('.all-rows').click();
	await top.locator('li[data-row="5"] .row-pick').click();
	await lines.first().waitFor({ state: 'attached' });
	await B.page.waitForFunction(inSight, { id: REWORDED, under: false });
	assert.equal(await lines.count(), 1);
	assert.equal(await top.locator('li[data-row="5"] [data-letter-away]').count(), 0);
	await B.close();
	B = undefined;
});
