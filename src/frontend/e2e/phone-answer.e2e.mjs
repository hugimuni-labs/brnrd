import { test } from 'node:test';
import { equal, match } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

test('a phone tap names the ask, focuses the answer, and sends it on that wish', async (t) => {
	const B = await open({ viewport: { width: 390, height: 844 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	const ask = page.locator('.phone-feed article.ask').filter({ hasText: 'which parser grammar?' });
	const answer = ask.getByRole('button', { name: 'Answer', exact: true });
	const composer = page.locator('#compose').locator('..');
	const context = composer.locator('#answer-context');
	const say = composer.locator('#say');
	await page.locator('[data-phone-goal="growth"]').tap();
	const clear = page.getByRole('button', { name: 'Clear goal · growth' });
	equal(await clear.evaluate((button) => getComputedStyle(button).borderTopWidth), '1px');
	await clear.tap();

	await answer.waitFor();
	equal(await ask.getByRole('button', { name: 'Not now' }).count(), 0);
	equal(await page.getByRole('button', { name: 'Show deferred asks' }).count(), 0);
	const shots = process.env.BRNRD_ASK_SHOTS;
	if (shots) {
		await answer.tap({ trial: true });
		await page.screenshot({ path: join(shots, 'ask-before.png') });
	}

	await answer.tap();
	await context.waitFor();
	match(await context.innerText(), /which parser grammar\?/);
	equal(await page.evaluate(() => document.activeElement?.id), 'say');
	equal(await say.getAttribute('placeholder'), 'write your answer…');
	if (shots) await page.screenshot({ path: join(shots, 'ask-answer.png') });

	await composer.getByRole('button', { name: 'cancel', exact: true }).tap();
	await context.waitFor({ state: 'detached' });
	equal(await say.getAttribute('placeholder'), 'write to brnrd…');

	await answer.tap();
	const body = 'Use the grammar from the previous release.';
	await say.fill(body);
	const post = page.waitForRequest(
		(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
	);
	await composer.getByRole('button', { name: /^send(?: to .+)?$/ }).tap();
	const payload = (await post).postDataJSON();
	equal(payload.body, body);
	equal(payload.wish, 'w-charlie0000000');
	equal(payload.verdict, 'agree');
	await context.waitFor({ state: 'detached' });
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('a phone answer starts with the kept-drafts shelf shut, so the ask stays in view', async (t) => {
	const B = await open({ viewport: { width: 390, height: 844 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	const say = page.locator('#say');
	const shelf = page.getByRole('region', { name: 'Unsent drafts' });
	await say.fill('Kept for later');
	await page.getByRole('button', { name: 'Stash this message', exact: true }).tap();
	await shelf.waitFor();
	await page.locator('[data-phone-goal="growth"]').tap();
	await page.getByRole('button', { name: 'Clear goal · growth' }).tap();
	await shelf.waitFor({ state: 'detached' });
	const ask = page.locator('.phone-feed article.ask').filter({ hasText: 'which parser grammar?' });
	await ask.getByRole('button', { name: 'Answer', exact: true }).tap();
	await page.locator('#answer-context').waitFor();
	equal(await page.evaluate(() => document.activeElement?.id), 'say');
	await page.waitForTimeout(200);
	equal(await shelf.count(), 0);
	// the count stays beside the box, one tap from the shelf
	await page.getByRole('button', { name: '1 draft', exact: true }).tap();
	await shelf.waitFor();
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('phone ask cards acknowledge both actions, keep feedback on reload, and show a refusal', async (t) => {
	const parts = fixture();
	const B = await open({ parts, viewport: { width: 390, height: 844 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	const ask = page.locator('.phone-feed article.ask').filter({ hasText: 'which parser grammar?' });
	const shots = process.env.BRNRD_ASK_SHOTS;
	const matchesPost = (r) =>
		r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters';
	const press = async (label) => {
		const post = page.waitForRequest(matchesPost);
		await ask.getByRole('button', { name: label, exact: true }).tap();
		return (await post).postDataJSON();
	};
	await ask.getByRole('button', { name: 'Your call', exact: true }).tap({ trial: true });
	if (shots)
		await page.screenshot({ path: join(shots, 'ask-actions-390.png'), animations: 'disabled' });

	await page.route(
		'**/v1/loom/letters',
		(route) => route.fulfill({ status: 400, json: { error: 'This action was refused.' } }),
		{ times: 1 }
	);
	const refused = await press('Your call');
	const alert = ask.getByRole('alert');
	await alert.waitFor();
	equal(await alert.innerText(), 'not sent: This action was refused.');
	equal(await ask.locator('.actions button').count(), 3);

	const date = await page.evaluate(() =>
		new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' }).format(
			Date.now() + 7 * 24 * 60 * 60 * 1000
		)
	);
	const withoutAsk = structuredClone(parts);
	const target = 'w-charlie0000000';
	for (const thread of [withoutAsk['thread/inbox'], ...withoutAsk.index.threads]) {
		if (thread.board?.calls)
			thread.board.calls = thread.board.calls.filter((call) => call.wish !== target);
	}
	for (const [label, action, body, feedback] of [
		['Your call', 'your-call', 'Your call. Please make the decision.', 'Handed back to brnrd'],
		['Later', 'later', 'Ask me again in a week.', `Put off until ${date}`]
	]) {
		const payload = await press(label);
		equal(payload.wish, target);
		equal(payload.ask_action, action);
		match(payload.ask_request, /^[a-f0-9-]{36}$/);
		if (action === 'your-call') equal(payload.ask_request, refused.ask_request);
		equal(payload.body, body);
		equal(payload.verdict, undefined);

		const status = ask.getByRole('status');
		await status.waitFor();
		equal(await status.innerText(), feedback);
		equal(await ask.locator('.actions button').count(), 0);
		equal(await page.getByRole('button', { name: 'done', exact: true }).count(), 0);
		equal(await alert.count(), 0);
		equal(await page.locator('#answer-context').count(), 0);
		if (shots)
			await page.screenshot({ path: join(shots, `ask-${action}-390.png`), animations: 'disabled' });

		await page.reload();
		await status.waitFor();
		equal(await status.innerText(), feedback);
		B.loom.set(reindex(withoutAsk));
		await ask.waitFor({ state: 'detached' });
		B.loom.set(parts);
		await ask.getByRole('button', { name: 'Later', exact: true }).waitFor();
	}
	equal(B.errors.length, 0, B.errors.join('\n'));
});
