// The header's loom clock, `loom HH:MM:SSZ`, which moves when the index comes back. (A letter's stamps lived in the
// thread ledger, which the phone's timeline replaced on the desktop too: desk-flow.)
import { after, before, test } from 'node:test';
import { match, notEqual } from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

let B;
before(async () => (B = await open({ parts: fixture() })));
after(() => B?.close());

test('the header carries the loom clock and it moves with the index', async () => {
	const clock = () => B.page.$eval('#at', (e) => e.textContent.trim());
	const was = await clock();
	match(was, /^loom \d\d:\d\d:\d\dZ · \d+ letters · as /);
	await B.page.waitForTimeout(1100);
	const parts = fixture();
	parts['thread/alpha'].strands.slice(-1)[0].state = 'parked';
	B.loom.set(reindex(parts));
	await B.page.waitForFunction((w) => document.querySelector('#at').textContent.trim() !== w, was);
	notEqual(await clock(), was);
});
