import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

test('a native alert opens its exact call without submitting a response', async (t) => {
	const parts = fixture();
	const [ask, delivery, answered] = parts['thread/inbox'].board.calls;
	const deliveryId = 'wish.result:delivery-alert';
	answered.kind = 'ask';
	answered.closed.verdict = 'answered';
	delivery.delivery_id = deliveryId;
	parts['thread/bravo'].wishes.find((wish) => wish.wish === delivery.wish).results[0].delivery_id =
		deliveryId;
	parts.index.ios_alerts = {
		[ask.wish]: { kind: 'ask', thread: 'inbox', wish: ask.wish },
		[deliveryId]: { kind: 'delivery', thread: 'inbox', wish: delivery.wish },
		[answered.wish]: { kind: 'ask', thread: 'inbox', wish: answered.wish }
	};
	const B = await open({ parts: reindex(parts), viewport: { width: 390, height: 844 } });
	t.after(() => B.close());

	let posts = 0;
	B.page.on('request', (request) => {
		if (request.method() === 'POST' && request.url().endsWith('/v1/loom/letters')) posts++;
	});
	const tap = (kind, ref) =>
		B.page.evaluate(([kind, ref]) => window.__board.openAlert(kind, ref), [kind, ref]);
	await tap('ask', ask.wish);
	await B.page.getByRole('button', { name: 'the new one', exact: true }).first().waitFor();
	await tap('delivery', deliveryId);
	const accept = B.page
		.locator(`[data-item="${deliveryId}"]`)
		.getByRole('button', { name: 'Accept', exact: true });
	await accept.waitFor({ timeout: 5000 });
	assert.equal(posts, 0);
	const sent = B.page.waitForRequest(
		(request) => request.method() === 'POST' && request.url().endsWith('/v1/loom/letters')
	);
	await accept.click();
	assert.equal((await sent).postDataJSON().delivery_id, deliveryId);
	assert.equal(posts, 1);

	await tap('ask', answered.wish);
	await B.page.getByText('This alert is no longer waiting for you.', { exact: true }).waitFor();
	assert.equal(posts, 1);
	assert.deepEqual(B.errors, []);
});
