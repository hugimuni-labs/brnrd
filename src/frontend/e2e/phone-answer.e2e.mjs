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
