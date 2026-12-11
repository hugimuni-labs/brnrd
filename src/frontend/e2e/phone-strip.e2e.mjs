// At 390 px a verdict card's result strip keeps its two labels on one line each, however long the result's own line is.
import { test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const LONG =
	'I can send you a file over Telegram now: a picture shows as a photo, anything else comes as a document, ' +
	'under the text it belongs to. The first one went at 17:09Z, the board picture; Telegram gave it a message id.';

test('the result strip in a phone verdict card does not break its labels a letter a line', async (t) => {
	const parts = fixture();
	let long = 0;
	for (const part of Object.values(parts))
		for (const w of Array.isArray(part.wishes) ? part.wishes : [])
			for (const r of w.results ?? []) if (r.delivered && ++long) r.line = LONG;
	ok(long, 'the fixture holds a delivered result');
	const B = await open({ parts: reindex(parts), viewport: { width: 390, height: 844 } });
	t.after(() => B.close());
	const strip = B.page.locator('.phone-feed .phone-result .result-strip').first();
	await strip.waitFor();
	const read = (sel) =>
		strip.locator(sel).evaluate((el) => {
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
	ok((await read('.rs-line')).lines > 1, 'the long line is what wraps');
});
