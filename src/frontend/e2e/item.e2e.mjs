// The item view (self threads/board-focus design.md, distance three) on a phone: a letter that feeds two wishes shows
// both below it and files as both; Time and Related switch the order and never the selection; a new letter arriving
// while it is open moves neither the item nor the scroll; a letter's filing is said in words; ?delivery= lands on
// that delivery.
import { after, before, test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { open } from './harness.mjs';
import { at, fixture, reindex } from './fixture.mjs';

const ASK = 'letter:mine:101',
	BRAVO = 'w-bravo0000000',
	CHARLIE = 'w-charlie0000000';

const home = () => {
	const parts = fixture();
	const bw = parts['thread/bravo'].wishes[0],
		cw = parts['thread/charlie'].wishes[0];
	// charlie's wish cites bravo's ask too: one letter feeding two wishes, like 11946
	cw.says.push({ id: ASK, quote: 'please make bravo happen', cites: 'whole' });
	const fed = [bw, cw].map((w) => ({
		wish: w.wish,
		line: w.line,
		state: w.state,
		stamps: w.stamps
	}));
	const inbox = parts['thread/inbox'].letters;
	inbox.find((l) => l.id === ASK).wishes = fed;
	// three more of hers: chatter, silent, and one nobody filed
	const mine = (id, m, extra) => {
		const l = {
			id,
			at: at(m),
			from: 'person:ada',
			person: true,
			to: 'thread:inbox',
			body: id.split(':').at(-1),
			threads: ['inbox'],
			...extra
		};
		inbox.push(l);
		parts.beads[id] = [null, 'person', l.from, l.at, l.body];
		return l;
	};
	mine('letter:mine:thanks', 60, { chatter: [inbox[1].id] });
	mine('letter:mine:joke', 61, { triage: 'silent joke' });
	mine('letter:mine:loose', 62, {});
	inbox.sort((a, b) => a.at.localeCompare(b.at));
	return parts;
};

let B, parts;
before(async () => {
	parts = home();
	B = await open({ parts: reindex(parts), viewport: { width: 390, height: 844 } });
});
after(() => B?.close());

const openItem = async (id) => {
	await B.page.evaluate((id) => window.__board.openBead(id, 'keep'), id);
	await B.page.waitForSelector(`#bead.on .bd.me[data-bead="${id}"]`);
};
const order = (o) => B.page.locator(`#bead .orders button[data-order="${o}"]`).click();

test('a letter feeding two wishes: both show below it, and it files as both', async () => {
	await openItem(ASK);
	await order('related');
	deepEqual(
		await B.page
			.locator('#bead .down .bd.exchange')
			.evaluateAll((r) => r.map((x) => x.dataset.bead)),
		[BRAVO, CHARLIE]
	);
	deepEqual(
		await B.page
			.locator('#bead .me .filing [data-filing="wish"] button')
			.evaluateAll((r) => r.map((x) => x.dataset.bead)),
		[BRAVO, CHARLIE]
	);
	// charlie wears its own mark, a wish; the open ask on it is its own mark, never the wish's
	equal(
		await B.page
			.locator(`#bead .down .bd.exchange[data-bead="${CHARLIE}"] i.g svg.mark`)
			.getAttribute('data-kind'),
		'wish'
	);
	equal(await B.page.locator('#bead .me .dir').textContent(), 'ada to resident');
	const width = await B.page.locator('#bead').evaluate((e) => e.getBoundingClientRect().width);
	ok(width <= 390, `the sheet fits the phone (${width})`);
	deepEqual(B.errors, []);
});

test('Time and Related switch the order, never the selection', async () => {
	await openItem(ASK);
	await order('time');
	equal(await B.page.evaluate(() => window.__board.beadId), ASK);
	equal(await B.page.locator('#bead .bd.me').getAttribute('data-bead'), ASK);
	equal(await B.page.locator('#bead .src').textContent(), 'time · inbox');
	// the letters just before and after it on the inbox, faint, each one press away
	const before = await B.page
		.locator('#bead .up .bd.tm')
		.evaluateAll((r) => r.map((x) => x.dataset.bead));
	const later = await B.page
		.locator('#bead .down .bd.tm')
		.evaluateAll((r) => r.map((x) => x.dataset.bead));
	equal(before.length, 2);
	ok(later.length > 0 && later.length <= 5);
	ok(!before.includes(ASK) && !later.includes(ASK));
	await order('related');
	equal(await B.page.evaluate(() => window.__board.beadId), ASK);
	equal(await B.page.locator('#bead .bd.me').getAttribute('data-bead'), ASK);
	// the order is the reader's: the next item opens in it
	await order('time');
	await openItem(BRAVO);
	equal(await B.page.evaluate(() => window.__board.beadOrder), 'time');
	await order('related');
	deepEqual(B.errors, []);
});

test('a new letter while it is open moves neither the item nor the scroll', async () => {
	// a shorter phone, so the item overflows its sheet and the scroll is real
	await B.page.setViewportSize({ width: 390, height: 560 });
	await openItem(ASK);
	await order('time');
	const pane = B.page.locator('#bead .bb');
	await B.page.waitForFunction(() => {
		const e = document.querySelector('#bead .bb');
		return e && e.scrollHeight > e.clientHeight + 80;
	});
	const top = await pane.evaluate((e) => ((e.scrollTop = 80), e.scrollTop));
	ok(top > 0, 'the sheet scrolls on a phone');
	const fresh = structuredClone(parts);
	const l = {
		id: 'letter:mine:later',
		at: at(70),
		from: 'person:ada',
		person: true,
		to: 'thread:inbox',
		body: 'one more thing',
		threads: ['inbox']
	};
	fresh['thread/inbox'].letters.push(l);
	fresh.beads[l.id] = [null, 'person', l.from, l.at, l.body];
	B.loom.set(reindex(fresh));
	await B.page.waitForFunction(() => window.__board.model.byId.has('letter:mine:later'));
	equal(await B.page.evaluate(() => window.__board.beadId), ASK);
	equal(await B.page.locator('#bead .bd.me').getAttribute('data-bead'), ASK);
	equal(await B.page.evaluate(() => window.__board.beadOrder), 'time');
	equal(await pane.evaluate((e) => e.scrollTop), top);
	await order('related');
	await B.page.setViewportSize({ width: 390, height: 844 });
	deepEqual(B.errors, []);
});

test('a letter of hers says what it was filed as, in words', async () => {
	const filing = async (id) => {
		await openItem(id);
		return B.page
			.locator('#bead .me .filing .fl')
			.evaluateAll((r) => r.map((x) => [x.dataset.filing, x.querySelector('.fk')?.textContent]));
	};
	deepEqual(await filing('letter:mine:thanks'), [['chatter', 'chatter']]);
	deepEqual(await filing('letter:mine:joke'), [['silent', 'silent · joke']]);
	deepEqual(await filing('letter:mine:loose'), [['none', 'not filed']]);
	// a resident's letter is nobody's to file
	await openItem(parts['thread/inbox'].letters.find((l) => l.from.startsWith('s-')).id);
	equal(await B.page.locator('#bead .me .filing').count(), 0);
	deepEqual(B.errors, []);
});

test('a link with ?delivery= opens that delivery', async () => {
	const p = fixture(),
		delivery = 'wish.result:bravo-v1';
	p['thread/bravo'].wishes[0].results[0].delivery_id = delivery;
	const D = await open({
		parts: p,
		viewport: { width: 390, height: 844 },
		// the delivery view takes the phone's screen, so the board's columns are not the ready mark
		ready: 'body',
		path: '/?delivery=' + encodeURIComponent(delivery)
	});
	try {
		await D.page.getByText('threads/bravo/README.md', { exact: true }).waitFor();
		equal(await D.page.getByText('threads/bravo/README.md', { exact: true }).isVisible(), true);
		deepEqual(D.errors, []);
	} finally {
		await D.close();
	}
});
