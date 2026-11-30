import { test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

test('a display name labels the header, thread letters and conversation', async () => {
	const parts = fixture();
	parts.index.person_names = { ada: 'Ada Lovelace' };
	const B = await open({ parts: reindex(parts) });
	try {
		assert.match(await B.page.locator('#at').innerText(), /as Ada Lovelace/);
		await B.show('alpha');
		const ledger = B.page.locator(
			'[data-column="alpha"] .outline-wish[data-wish="w-alpha0000000"]'
		);
		// the wish's letters, folded under it and opened by show, name their author
		assert.match(await ledger.locator('.lg-letters .letter').first().innerText(), /Ada Lovelace/);
		await B.show('inbox');
		const letter = B.page.locator('[data-column="inbox"] [data-letter="letter:mine:100"]');
		assert.match(await letter.innerText(), /Ada Lovelace/);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
