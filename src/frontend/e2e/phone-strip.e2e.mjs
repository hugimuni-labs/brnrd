// At 390 px the summary and the strip labels each stay on one line.
import { test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const LONG =
	'The file is ready. I can send you a file over Telegram now: a picture shows as a photo, anything else comes as a document, ' +
	'under the text it belongs to. The first one went at 17:09Z, the board picture; Telegram gave it a message id.\nThis second line stays in the delivery.';

test('a phone verdict card has a bounded summary and unbroken strip labels', async (t) => {
	const parts = fixture();
	let long = 0;
	for (const part of Object.values(parts))
		for (const w of Array.isArray(part.wishes) ? part.wishes : [])
			for (const r of w.results ?? []) if (r.delivered && ++long) r.line = LONG;
	ok(long, 'the fixture holds a delivered result');
	const B = await open({ parts: reindex(parts), viewport: { width: 390, height: 844 } });
	t.after(() => B.close());
	const card = B.page
		.locator('.phone-feed [data-yours-wish]')
		.filter({ has: B.page.locator('.phone-result') })
		.first();
	const strip = card.locator('.result-strip');
	await strip.waitFor();
	const read = (sel) =>
		card.locator(sel).evaluate((el) => {
			const lines = Math.round(
				el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight)
			);
			return { lines, text: el.textContent.trim() };
		});
	const kind = await read('.rs-kind');
	const go = await read('.rs-go');
	ok(kind.text.length > 1 && go.text.length > 1);
	equal(kind.lines, 1, `"${kind.text}" stays on one line`);
	equal(go.lines, 1, `"${go.text}" stays on one line`);
	const summary = await read('.result-summary');
	equal(summary.lines, 1);
	equal(summary.text, LONG.slice(0, 119).trimEnd() + '…');
	ok(
		!(await strip.textContent()).includes('The file is ready.'),
		'only the summary carries result prose'
	);
});
