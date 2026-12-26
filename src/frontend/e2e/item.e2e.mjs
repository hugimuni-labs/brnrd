import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { open } from './harness.mjs';
import { fixture } from './fixture.mjs';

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
		const judge = D.page.getByLabel('To judge', { exact: true });
		const file = judge.getByText('threads/bravo/README.md', { exact: true });
		await file.waitFor();
		equal(await file.isVisible(), true);
		deepEqual(D.errors, []);
	} finally {
		await D.close();
	}
});
