// One word for each thing (marks.html part 6): walk the overview with its desk, a thread's outline with its history
// open, and the conversation, and read every word a person sees. None of the old ones may be there: the board says
// "waits for you", "ask", "to judge", "delivery", "verdict", "my move" and "conversation", and a wish is "not started",
// "in work" or "closed" (its five stages are the outline's history rows, with their times).
import { after, before, test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { open, show } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const OLD = [
	/needs you/i,
	/\bReady\b/,
	/ready to judge/i,
	/asks you/i,
	/artifact/i,
	/accepted/i,
	/own move/i,
	/not marked/i,
	/verdicts? to give/i
];

const home = () => {
	const parts = fixture();
	const rows = {
		alpha: [['w-alpha0000000', 'agreed']],
		bravo: [['w-bravo0000000', 'due']],
		charlie: [['w-charlie0000000', 'asked']]
	};
	for (const t of parts.index.threads) if (rows[t.id]) t.row = rows[t.id];
	return reindex(parts);
};

let B;
before(async () => {
	B = await open({ parts: home(), viewport: { width: 1200, height: 871 }, opened: null });
});
after(() => B?.close());

const seen = () =>
	B.page.evaluate(() => {
		const words = [];
		const walk = document.createTreeWalker(document.querySelector('#board'), NodeFilter.SHOW_TEXT);
		for (let n = walk.nextNode(); n; n = walk.nextNode()) {
			const e = n.parentElement;
			if (!e || !e.getClientRects().length || getComputedStyle(e).visibility === 'hidden') continue;
			words.push(n.textContent.trim());
		}
		for (const e of document.querySelectorAll('#board [title], #board [aria-label]'))
			if (e.getClientRects().length)
				words.push(e.getAttribute('title') || '', e.getAttribute('aria-label') || '');
		return words.filter(Boolean).join('\n');
	});
const clean = async (where) => {
	const text = await seen();
	for (const re of OLD) ok(!re.test(text), `${where} still says ${re}: ${text.match(re)?.[0]}`);
	return text;
};
const headings = () =>
	B.page.$$eval('#board h2, #board .badge, #board .heading', (es) =>
		es.filter((e) => e.getClientRects().length).map((e) => e.textContent.trim())
	);

test('the overview and its desk use the one words', async () => {
	await B.page.locator('#desk').waitFor();
	const text = await clean('the overview');
	ok(/waits for you/.test(text));
	ok(/to judge/.test(text));
	ok(/\basks?\b/.test(text));
});

test('a thread outline, history open, says three wish words and keeps the stages in the history', async () => {
	await show(B.page, 'bravo');
	await B.page.$$eval('[data-column="bravo"] .outline-history', (ds) =>
		ds.forEach((d) => (d.open = true))
	);
	const text = await clean('the thread outline');
	ok(/to judge|agreed|corrected|dropped/.test(text), 'a verdict word is on the outline');
	const stages = await B.page.$$eval('[data-column="bravo"] .stamp', (es) =>
		es.map((e) => e.textContent)
	);
	for (const s of stages) ok(!/\b(heard|read|granting)\b/.test(s), `a stage word on a stamp: ${s}`);
});

test('the conversation is named so, as a heading and as a tag', async () => {
	await show(B.page, 'inbox');
	await clean('the conversation');
	const named = await headings();
	ok(
		named.some((h) => /conversation/.test(h)),
		named.join(' | ')
	);
	for (const h of named) equal(/\binbox\b/i.test(h), false, `inbox as a heading or tag: ${h}`);
	const tags = await B.page.$$eval('#board .tag, #board .chip, #board .ref', (es) =>
		es.filter((e) => e.getClientRects().length).map((e) => e.textContent.trim())
	);
	for (const t of tags) equal(/^inbox$/i.test(t), false, `inbox as a tag: ${t}`);
});
