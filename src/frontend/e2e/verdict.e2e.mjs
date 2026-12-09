// An agree shows its press at once and takes no second one (10099: a slow agree, pressed three times, landed three
// verdict letters). The POST is held open here, as a slow cloud would hold it.
import { after, before, test } from 'node:test';
import { equal } from 'node:assert/strict';
import { open } from './harness.mjs';

let B;
before(async () => (B = await open()));
after(() => B?.close());

test('a held agree is disabled at once, and three presses send one letter', async () => {
	const posts = [];
	let release;
	const held = new Promise((r) => (release = r));
	await B.page.route('**/v1/loom/letters', async (route) => {
		posts.push(route.request().postDataJSON());
		await held;
		await route.continue();
	});
	// the phone's card, in the desktop's first column
	const wish = 'w-bravo0000000';
	const card = B.page.locator(`#overview [data-yours-wish="${wish}"]`);
	const btn = card.locator('[data-act="agree"]');
	await btn.click();
	await B.page.waitForFunction(
		(w) => document.querySelector(`[data-yours-wish="${w}"] [data-act="agree"]`)?.disabled,
		wish
	);
	await btn.click({ force: true });
	await btn.click({ force: true });
	equal(posts.length, 1, 'one POST while the first is in flight');
	release();
	await card.waitFor({ state: 'detached' });
	equal(posts.length, 1);
	equal(posts[0].wish, wish);
	equal(posts[0].verdict, 'agree');
	equal(B.errors.length, 0, B.errors.join('\n'));
});
