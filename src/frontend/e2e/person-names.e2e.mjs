import { test } from 'node:test';
import assert from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

// The thread ledger and the conversation column that named a letter's author are cut on the desktop (desk-flow); the
// phone's timeline and chat say "you" and brnrd, so the name stands in the header.
test('a display name labels the header', async () => {
	const parts = fixture();
	parts.index.person_names = { ada: 'Ada Lovelace' };
	const B = await open({ parts: reindex(parts) });
	try {
		assert.match(await B.page.locator('#at').innerText(), /as Ada Lovelace/);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
