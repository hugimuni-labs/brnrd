import { after, before, test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const BRAVO = 'w-bravo0000000';
const LONG_THREAD = 'a-thread-name-that-cannot-fit-on-a-phone-send-button';
function seeded() {
	const parts = fixture();
	const alpha = parts['thread/alpha'];
	const bravo = parts['thread/bravo'];
	parts.index.goals = [
		{ id: 'growth', stands: 'First outreach prepared', next: '', now: '', stake: '' }
	];
	bravo.wishes[0].goal = 'growth';
	bravo.wishes[0].yours = true;
	bravo.wishes[0].results[0].line = 'Outreach ready for review';
	alpha.wishes[1].goal = 'ownership';
	alpha.wishes[1].state = 'granting';
	const alphaRow = parts.index.threads.find((t) => t.id === 'alpha');
	alphaRow.row = [
		['w-alpha0000000', 'agreed'],
		['w-alphaassumed', 'open']
	];
	parts.index.threads.find((t) => t.id === 'bravo').row = [[BRAVO, 'due']];
	for (let i = 0; i < 20; i++) {
		bravo.letters.push({
			id: 'bravo-history-' + i,
			at: at(6 + i / 10),
			from: 'resident',
			body: 'Outreach note ' + i,
			threads: ['bravo']
		});
	}
	bravo.wishes.push(
		{
			wish: 'w-bravomove00',
			thread: 'bravo',
			goal: 'growth',
			line: 'Draft the outreach',
			at: at(8),
			state: 'accepted',
			stamps: []
		},
		{
			wish: 'w-bravoask000',
			thread: 'bravo',
			parent: BRAVO,
			line: 'Which prospects go first?',
			at: at(8.5),
			state: 'answered',
			stamps: [{ stamp: 'answered', at: at(9) }]
		}
	);
	parts['thread/inbox'].board.calls.push({
		kind: 'ask',
		wish: 'w-bravoask000',
		parent: BRAVO,
		line: 'Which prospects go first?',
		at: at(8.5),
		waits: 'ada',
		closed: { verdict: 'agree', at: at(9), letter: 'letter:mine:118' }
	});
	const longThread = { id: LONG_THREAD, title: 'Long name', board: { state: 'seated' } };
	parts.index.threads.push(longThread);
	parts['thread/' + LONG_THREAD] = { ...longThread, wishes: [], letters: [] };
	return reindex(parts);
}

let B;
before(async () => {
	B = await open({ parts: seeded(), viewport: { width: 390, height: 844 }, hasTouch: true });
	await B.page.getByRole('navigation', { name: 'Board places' }).waitFor();
});
after(() => B?.close());

const tab = (name) =>
	B.page.getByRole('navigation', { name: 'Board places' }).getByRole('button', { name });
const shot = async (name) => {
	if (!process.env.BRNRD_BOARD_SHOTS) return;
	await B.page.locator('.fixed.inset-0.z-100').waitFor({ state: 'detached' });
	await B.page.screenshot({ path: join(process.env.BRNRD_BOARD_SHOTS, name + '.png') });
};
const work = () => B.page.locator('#overview [aria-label="Work"]');
const sheet = () => B.page.locator('[data-sheet="bravo"]');
const close = () => sheet().getByRole('button', { name: 'back to the overview' }).click();

test('a phone mounts no conversation column, only the thread the reader opens', async () => {
	await B.page.locator('.fixed.inset-0.z-100').waitFor({ state: 'detached' });
	equal(await B.page.locator('#board .threadcol').count(), 0);
	equal(await B.page.locator('[data-column="inbox"]').count(), 0);
	const width = await B.page.locator('#board').evaluate((p) => [p.scrollWidth, p.clientWidth]);
	equal(width[0], width[1]);
	// Try to scroll sideways: there is nothing beside the overview (the brnrd chat opens as its own screen).
	await B.page.locator('#board').evaluate((p) => p.scrollTo({ left: 1400, behavior: 'instant' }));
	equal(await B.page.locator('#board').evaluate((p) => p.scrollLeft), 0);
	await tab('Work').click();
	await work().locator('[data-thread="bravo"]').click();
	equal(await B.page.locator('#board .threadcol').count(), 1);
	await close();
	await work().locator('[data-thread="bravo"]').waitFor();
	equal(await B.page.locator('#board .threadcol').count(), 0);
});

test('Work keeps one compact row per thread, with its newest bead at the left', async () => {
	await tab('Work').click();
	const alpha = work().locator('[data-thread="alpha"]');
	await alpha.waitFor({ timeout: 3000 });
	const beadKinds = (marks) => marks.evaluateAll((items) => items.map((m) => m.dataset.kind));
	const rowKinds = await beadKinds(alpha.locator('.beads [data-kind]'));
	await alpha.click();
	const history = B.page.locator('[data-sheet="alpha"] [aria-label="Thread history"]');
	await history.waitFor();
	const threadKinds = await beadKinds(history.locator('.thread-node > .trace-mark > [data-kind]'));
	ok(
		threadKinds.includes('letter') && threadKinds.some((kind) => kind !== 'letter'),
		JSON.stringify(threadKinds)
	);
	deepEqual(rowKinds, threadKinds.slice(-6).reverse());
	await B.page
		.locator('[data-sheet="alpha"]')
		.getByRole('button', { name: 'back to the overview' })
		.click();
	ok(await alpha.getByText('working').isVisible());
	ok(await alpha.locator('time[datetime]').isVisible());
	ok(
		await work()
			.getByRole('link', { name: /Your verdict/ })
			.isVisible()
	);
	equal(await work().getByText('foxtrot', { exact: true }).count(), 0);
	await shot('work');
	const quiet = work().getByRole('button', { name: '+ 1 quiet' });
	await quiet.click();
	ok(await work().getByText('foxtrot', { exact: true }).isVisible());
	await work().getByRole('button', { name: '− 1 quiet' }).click();
	equal(await B.page.locator('#activity').isVisible(), false);
});

test('a thread opens newest at the bottom, with one chronology and its composer', async () => {
	// from its Work row nothing is picked, so nothing folds and the whole chronology overflows the pane
	await tab('Work').click();
	await work().locator('[data-thread="bravo"]').click();
	try {
		const pane = sheet().locator('.messages');
		const history = pane.getByRole('list', { name: 'Thread history' });
		await history.waitFor({ timeout: 3000 });
		equal(await history.locator('.fold-row').count(), 0);
		await pane.evaluate((p) => {
			if (p.scrollHeight <= p.clientHeight || p.scrollHeight - p.clientHeight - p.scrollTop > 2)
				throw new Error('thread did not open at the bottom');
		});
		const times = await history
			.locator('li time')
			.evaluateAll((times) => times.map((t) => t.dateTime));
		deepEqual(times, [...times].sort());
		ok(times.length > 20);
		ok(await history.getByText('Outreach ready for review').isVisible());
		ok(await history.getByText('thread created', { exact: true }).isVisible());
		ok(await history.getByText('waiting on you', { exact: true }).isVisible());
		ok(await history.getByText('ask answered', { exact: true }).isVisible());
		ok(await history.getByText('Draft the outreach', { exact: true }).isVisible());
		ok(await sheet().locator('#say').isVisible());
		await shot('thread');
	} finally {
		await close();
	}
});

test('a Yours card opens its thread with its item picked, and what lies between its chain folds', async () => {
	await tab(/Yours/).click();
	const card = B.page.locator('[data-yours-wish="' + BRAVO + '"]');
	await card.getByRole('button', { name: 'bravo', exact: true }).click();
	try {
		const history = sheet().getByRole('list', { name: 'Thread history' });
		await history.waitFor({ timeout: 3000 });
		// trace-fold: one fold at least, then the whole chronology once every fold is opened
		const folds = history.locator('.fold-row button');
		await folds.first().waitFor({ timeout: 3000 });
		const folded = await history.locator('li time').count();
		while (await folds.count()) await folds.first().click();
		const times = await history
			.locator('li time')
			.evaluateAll((times) => times.map((t) => t.dateTime));
		deepEqual(times, [...times].sort());
		ok(times.length > 20 && times.length > folded, JSON.stringify([folded, times.length]));
	} finally {
		await close();
	}
});

test('answering an ask in the Thread timeline focuses the phone composer', async () => {
	await tab('Work').click();
	await work()
		.getByRole('button', { name: /charlie/ })
		.tap();
	const opened = B.page.locator('[data-sheet="charlie"]');
	await opened.locator('button[data-act=answer]').tap();
	const say = opened.locator('textarea#say');
	equal(await say.evaluate((input) => document.activeElement === input), true);
	// board-lens: the answer is the box's dot on the ask, never an 'Answering:' row
	await opened.locator('[data-about-dot]').first().waitFor();
	equal(await opened.getByText(/^Answering:/).count(), 0);
	await opened.getByRole('button', { name: 'Drop what this is about' }).tap();
	await opened.getByRole('button', { name: 'back to the overview' }).tap();
	await opened.waitFor({ state: 'detached' });
});

test('one goal narrows both places and clearing from Work resets Yours', async () => {
	await tab(/Yours/).click();
	const yours = B.page.locator('[aria-label="Yours"]');
	await yours.getByRole('button', { name: /growth/ }).click();
	await B.page.getByRole('button', { name: 'Close inspector' }).click();
	equal(await yours.locator('article').count(), 1);
	await tab('Work').click();
	const clear = work().getByRole('button', { name: 'Clear goal · growth' });
	await clear.waitFor({ timeout: 3000 });
	equal(await work().locator('[data-thread]').count(), 1);
	ok(await work().locator('[data-thread="bravo"]').isVisible());
	await shot('goal-picked');
	await clear.click();
	ok(await work().locator('[data-thread="alpha"]').isVisible());
	await tab(/Yours/).click();
	ok((await yours.locator('article').count()) > 1);
});

test('the same thread colour follows a name from Yours into the opened thread', async () => {
	await tab(/Yours/).click();
	const name = B.page.locator('[data-yours-wish="' + BRAVO + '"]').getByRole('button', {
		name: 'bravo',
		exact: true
	});
	const colour = await name.evaluate((e) => getComputedStyle(e).color);
	await name.click();
	try {
		const heading = sheet().locator('h2 .name');
		equal(await heading.evaluate((e) => getComputedStyle(e).color), colour);
	} finally {
		await close();
	}
	await tab('Work').click();
	const workName = work()
		.getByRole('button', { name: /bravo/ })
		.getByText('bravo', { exact: true });
	equal(await workName.evaluate((e) => getComputedStyle(e).color), colour);
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('writing to a thread explicitly routes an existing draft', async () => {
	await tab('Work').click();
	const plain = B.page.getByRole('button', { name: 'send', exact: true });
	await plain.waitFor();
	await B.page.locator('#say').fill('Already typing when I picked a thread');
	const row = work().locator('[data-thread="' + LONG_THREAD + '"]');
	const colour = await row.locator('.row-head b').evaluate((el) => getComputedStyle(el).color);
	await row.click();
	const opened = B.page.locator('[data-sheet="' + LONG_THREAD + '"]');
	await opened.locator('#compose:not(.about)').waitFor({ timeout: 3000 });
	await opened.getByRole('button', { name: 'Write to this thread' }).click();
	const dotted = opened.locator('#compose.about[data-about="' + LONG_THREAD + '"]');
	await dotted.waitFor();
	equal(await opened.locator('#compose label').textContent(), 'to brnrd');
	equal(await opened.getByRole('button', { name: 'send', exact: true }).innerText(), 'send');
	const x = opened.getByRole('button', { name: 'Drop what this is about' });
	// reply-look: the x is a glyph in the thread's colour, filled only on hover
	equal(await x.evaluate((el) => getComputedStyle(el).color), colour);
	equal(await opened.getByText('to: ' + LONG_THREAD, { exact: true }).count(), 0, 'no address row');
	equal(await opened.locator('#say').inputValue(), 'Already typing when I picked a thread');
	// x drops the dot and leaves him where he is; the text stays
	await x.click();
	await opened.locator('#compose:not(.about)').waitFor();
	equal(await opened.locator('#say').inputValue(), 'Already typing when I picked a thread');
	await opened.getByRole('button', { name: 'back to the overview' }).tap();
	await opened.waitFor({ state: 'detached' });
	equal(await B.page.locator('#say').inputValue(), 'Already typing when I picked a thread');
	await tab('Work').click();
	await work()
		.locator('[data-thread="' + LONG_THREAD + '"]')
		.click();
	await opened.getByRole('button', { name: 'Write to this thread' }).click();
	await dotted.waitFor();
	await opened.getByRole('button', { name: 'send', exact: true }).click();
	await opened.getByText('Already typing when I picked a thread', { exact: true }).waitFor();
	equal(B.loom.sent.at(-1).thread, LONG_THREAD);
});
