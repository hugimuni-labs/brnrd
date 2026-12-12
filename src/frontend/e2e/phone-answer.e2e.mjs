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
	const answer = ask.getByRole('button', { name: 'other', exact: true });
	const composer = page.locator('#compose').locator('..');
	// board-lens: the answer is a dot on the ask and a stub and an x on the box, never a row
	const context = page.locator('#compose.about');
	const say = composer.locator('#say');
	await page.locator('[data-phone-goal="growth"]').tap();
	await page.getByRole('button', { name: 'Close inspector' }).tap();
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
	await ask.locator('[data-about-dot]').waitFor();
	match(await page.locator('#about-what').textContent(), /which parser grammar\?/);
	equal(await page.evaluate(() => document.activeElement?.id), 'say');
	equal(await say.getAttribute('placeholder'), 'write to brnrd…', 'the box never switches');
	equal(await say.inputValue(), '', 'nothing pasted');
	if (shots) await page.screenshot({ path: join(shots, 'ask-answer.png') });

	await composer.getByRole('button', { name: 'Drop what this is about' }).tap();
	await page.locator('#compose:not(.about)').waitFor();
	equal(await ask.locator('[data-about-dot]').count(), 0);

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
	await page.locator('#compose:not(.about)').waitFor();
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
	await page.getByRole('button', { name: 'Close inspector' }).tap();
	await page.getByRole('button', { name: 'Clear goal · growth' }).tap();
	await shelf.waitFor({ state: 'detached' });
	const ask = page.locator('.phone-feed article.ask').filter({ hasText: 'which parser grammar?' });
	await ask.getByRole('button', { name: 'other', exact: true }).tap();
	await page.locator('#compose.about').waitFor();
	equal(await page.evaluate(() => document.activeElement?.id), 'say');
	await page.waitForTimeout(200);
	equal(await shelf.count(), 0);
	// the count stays beside the box, one tap from the shelf
	await page.getByRole('button', { name: '1 draft', exact: true }).tap();
	await shelf.waitFor();
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('phone ask cards send a named reply at once, put off with later, keep feedback on reload, and show a refusal', async (t) => {
	const parts = fixture();
	const B = await open({ parts, viewport: { width: 390, height: 844 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	const target = 'w-charlie0000000';
	const ask = page.locator('.phone-feed article.ask').filter({ hasText: 'which parser grammar?' });
	const shots = process.env.BRNRD_ASK_SHOTS;
	const matchesPost = (r) =>
		r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters';
	const press = async (label) => {
		const post = page.waitForRequest(matchesPost);
		await ask.getByRole('button', { name: label, exact: true }).tap();
		return (await post).postDataJSON();
	};
	// board-lens rule 3: the named replies, then other, then later; never done or Your call
	const labels = await ask.locator('.actions button').allInnerTexts();
	equal(labels.join(' · '), 'the previous one · the new one · other · later');
	if (shots)
		await page.screenshot({ path: join(shots, 'ask-actions-390.png'), animations: 'disabled' });

	await page.route(
		'**/v1/loom/letters',
		(route) => route.fulfill({ status: 400, json: { error: 'This action was refused.' } }),
		{ times: 1 }
	);
	await press('the previous one');
	const alert = ask.getByRole('alert');
	await alert.waitFor();
	match(await alert.innerText(), /^not sent: /);
	equal(await ask.locator('.actions button').count(), 4);

	const date = await page.evaluate(() =>
		new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' }).format(
			Date.now() + 7 * 24 * 60 * 60 * 1000
		)
	);
	const later = await press('later');
	equal(later.wish, target);
	equal(later.ask_action, 'later');
	match(later.ask_request, /^[a-f0-9-]{36}$/);
	equal(later.body, 'Ask me again in a week.');
	const status = ask.getByRole('status');
	await status.waitFor();
	equal(await status.innerText(), `Put off until ${date}`);
	equal(await ask.locator('.actions button').count(), 0);
	await page.reload();
	await status.waitFor();
	equal(await status.innerText(), `Put off until ${date}`);
	equal(B.errors.length, 0, B.errors.join('\n'));

	// on a board where it was not put off, a named reply is the answer, in its words, on the ask: no box, no dot
	const C = await open({ parts, viewport: { width: 390, height: 844 }, hasTouch: true });
	t.after(() => C.close());
	const fresh = C.page
		.locator('.phone-feed article.ask')
		.filter({ hasText: 'which parser grammar?' });
	const post = C.page.waitForRequest(matchesPost);
	await fresh.getByRole('button', { name: 'the previous one', exact: true }).tap();
	const reply = (await post).postDataJSON();
	equal(reply.body, 'the previous one &' + target);
	equal(reply.wish, target);
	equal(reply.verdict, 'agree');
	equal(reply.ask_action, undefined);
	equal(await C.page.locator('#compose.about').count(), 0);
	equal(C.errors.length, 0, C.errors.join('\n'));
});

test('Made distinguishes who closed the work and reopens the resident close at 390px', async (t) => {
	const parts = fixture();
	const alpha = parts['thread/alpha'];
	const foxtrot = parts['thread/foxtrot'];
	const person = foxtrot.wishes[0];
	person.state = 'accepted';
	person.verdict = { as: 'accepted', at: '2026-07-26T14:10:00Z', writer: 'person:ada' };
	person.results = [{ delivered: true, kind: 'doc', line: 'Work you accepted' }];
	const resident = {
		...alpha.wishes[0],
		wish: 'w-resident001',
		line: 'Work the resident checked',
		state: 'accepted',
		results: [
			{
				delivered: true,
				delivery_id: 'wish.result:checked',
				kind: 'pr',
				ref: 'https://github.com/example/project/pull/42',
				line: 'Work brnrd closed'
			}
		],
		verdict: {
			as: 'accepted',
			at: '2026-07-26T14:11:00Z',
			evidence: 'implied',
			ref: 'Verified in the running build',
			writer: 'strand:s-test-alpha0',
			id: 'wish.verdict:checked'
		}
	};
	alpha.wishes.push(resident);
	reindex(parts);
	const B = await open({ parts, viewport: { width: 390, height: 844 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	await page.getByRole('heading', { name: 'Work to judge' }).first().waitFor();
	await page.getByRole('heading', { name: 'Things only you have' }).first().waitFor();
	await page.getByRole('heading', { name: 'News', exact: true }).waitFor();
	await page.locator('[data-phone-place="made"]').tap();
	const human = page.locator('[data-made-wish="' + person.wish + '"]');
	const closed = page.locator('[data-made-wish="' + resident.wish + '"]');
	// A row shows its verdict and trail once tapped open, and one row is open at a time.
	await human.locator('.meta time').tap();
	await human.getByText('agreed', { exact: true }).waitFor();
	await closed.locator('.meta time').tap();
	await closed.getByText('Verified in the running build').waitFor();
	await closed.getByText('Work brnrd closed', { exact: true }).waitFor();
	await closed.locator('[data-trail="this"]').tap();
	const sheet = page.locator('[data-sheet="alpha"]');
	await sheet.locator('a[href="https://github.com/example/project/pull/42"]').first().waitFor();
	await sheet.locator('.home').tap();
	const reopen = closed.getByRole('button', { name: 'Reopen', exact: true });
	await reopen.tap({ trial: true });
	const shots = process.env.BRNRD_ASK_SHOTS;
	if (shots) await page.screenshot({ path: join(shots, 'made-390.png'), animations: 'disabled' });
	const post = page.waitForRequest(
		(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
	);
	await reopen.tap();
	const payload = (await post).postDataJSON();
	equal(payload.wish, resident.wish);
	equal(payload.ask_action, 'reopen');
	equal(payload.ask_request, 'checked');
	await closed.getByRole('status').getByText('Reopen sent to brnrd').waitFor();
	equal(B.errors.length, 0, B.errors.join('\n'));
});

test('action asks expose copyable steps and person-only actions at 390px', async (t) => {
	const raw = fixture();
	const step = 'printf ready\n  printf done';
	const askCall = raw['thread/inbox'].board.calls.find((c) => c.kind === 'ask');
	askCall.choices = ['steps completed'];
	Object.assign(askCall, {
		ask_type: 'action',
		steps: [step],
		presentation: 'ask.presentation:step01'
	});
	const parts = reindex(raw);
	const B = await open({ parts, viewport: { width: 390, height: 844 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
	const ask = page.locator('[data-yours-wish="' + askCall.wish + '"]');
	equal(await ask.locator('pre').textContent(), step);
	equal(await ask.getByRole('button', { name: 'Your call', exact: true }).count(), 0);
	await ask.getByRole('button', { name: 'Copy step 1' }).tap();
	equal(await page.evaluate(() => navigator.clipboard.readText()), step);
	// The named press keeps its existing completion payload beside the reply path.
	equal(
		(await ask.locator('.actions button').allInnerTexts()).join(' · '),
		'steps completed · other · later'
	);
	for (const [label, action] of [['steps completed', 'done']]) {
		const post = page.waitForRequest(
			(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
		);
		await ask.getByRole('button', { name: label, exact: true }).tap();
		const data = (await post).postDataJSON();
		equal(data.ask_action, action);
		equal(data.ask_request, 'step01');
		await ask.getByRole('status').waitFor();
		const without = structuredClone(raw);
		without['thread/inbox'].board.calls = without['thread/inbox'].board.calls.filter(
			(c) => c.wish !== askCall.wish
		);
		B.loom.set(reindex(without));
		await ask.waitFor({ state: 'detached' });
		B.loom.set(parts);
		await ask.getByRole('button', { name: 'later', exact: true }).waitFor();
	}
	equal(B.errors.length, 0, B.errors.join('\n'));
});
