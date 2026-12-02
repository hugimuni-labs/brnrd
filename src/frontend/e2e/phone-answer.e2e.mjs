import { test } from 'node:test';
import { equal, match } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';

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
	await composer.getByRole('button', { name: 'send', exact: true }).tap();
	const payload = (await post).postDataJSON();
	equal(payload.body, body);
	equal(payload.wish, 'w-charlie0000000');
	equal(payload.verdict, 'agree');
	await context.waitFor({ state: 'detached' });
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('phone ask buttons send typed actions on the ask without opening the composer', async (t) => {
	const B = await open({ viewport: { width: 390, height: 844 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	const ask = page.locator('.phone-feed article.ask').filter({ hasText: 'which parser grammar?' });
	const shots = process.env.BRNRD_ASK_SHOTS;
	await ask.getByRole('button', { name: 'Your call', exact: true }).tap({ trial: true });
	if (shots)
		await page.screenshot({ path: join(shots, 'ask-actions-390.png'), animations: 'disabled' });
	for (const [label, action, body] of [
		['Your call', 'your-call', 'Your call. Please make the decision.'],
		['Later', 'later', 'Ask me again in a week.']
	]) {
		const post = page.waitForRequest(
			(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
		);
		await ask.getByRole('button', { name: label, exact: true }).tap();
		const payload = (await post).postDataJSON();
		equal(payload.wish, 'w-charlie0000000');
		equal(payload.ask_action, action);
		match(payload.ask_request, /^[a-f0-9-]{36}$/);
		equal(payload.body, body);
		equal(payload.verdict, undefined);
		equal(await page.locator('#answer-context').count(), 0);
	}
	equal(B.errors.length, 0, B.errors.join('\n'));
});
