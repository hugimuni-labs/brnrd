// Work lists the live threads; the settled ones wait behind one control at its end, and a settled thread the
// resident closed itself carries Reopen, as Made does (desk-flow slice c, design.md §3). Work is one component at
// every width, so the same control serves the desktop and the phone.
import { test } from 'node:test';
import { equal, match } from 'node:assert/strict';
import { join } from 'node:path';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

function parts() {
	const raw = fixture();
	const golf = raw['thread/golf'].wishes[0];
	golf.verdict = {
		as: 'accepted',
		at: '2026-07-26T14:11:00Z',
		evidence: 'implied',
		ref: 'Verified in the running build',
		writer: 'strand:s-test-golf00',
		id: 'wish.verdict:golfclosed'
	};
	return reindex(raw);
}

for (const viewport of [
	{ width: 1440, height: 900 },
	{ width: 1024, height: 768 },
	{ width: 390, height: 844 }
]) {
	test(`at ${viewport.width} settled threads wait behind "+ N settled", and the resident's close reopens`, async (t) => {
		const B = await open({ parts: parts(), viewport });
		t.after(() => B.close());
		const page = B.page;
		await page.locator('#overview [data-phone-place="work"]').click();
		const rows = page.locator('#overview [data-work-rows]');
		await rows.locator('[data-thread="alpha"]').waitFor();
		equal(await rows.locator('[data-thread="golf"]').count(), 0, 'off by default');

		const toggle = rows.locator('[data-settled-toggle]');
		const n = Number((await toggle.innerText()).match(/^\+ (\d+) settled$/)?.[1]);
		equal(n >= 1, true, 'the control names how many');
		equal(await toggle.getAttribute('aria-expanded'), 'false');
		await toggle.click();
		equal(await toggle.innerText(), `− ${n} settled`);
		equal(
			await rows
				.locator('.work-row')
				.filter({ hasText: /settled/ })
				.count(),
			n
		);
		const golf = rows.locator('.work-row[data-thread="golf"]');
		match(await golf.innerText(), /settled/);
		const reopen = rows.locator('[data-reopen="golf"]').getByRole('button', { name: 'Reopen' });
		await reopen.waitFor();
		equal(
			await rows.locator('[data-reopen]').count(),
			1,
			'only the resident close reopens from Work'
		);
		const shots = process.env.BRNRD_SHOTS;
		if (shots)
			await page.screenshot({
				path: join(shots, `work-settled-${viewport.width}.png`),
				animations: 'disabled'
			});

		const post = page.waitForRequest(
			(r) => r.method() === 'POST' && new URL(r.url()).pathname === '/v1/loom/letters'
		);
		await reopen.click();
		const payload = (await post).postDataJSON();
		equal(payload.ask_action, 'reopen');
		equal(payload.ask_request, 'golfclosed');
		equal(payload.thread, 'golf');
		await rows
			.locator('[data-reopen="golf"]')
			.getByRole('status')
			.getByText('Reopen sent')
			.waitFor();

		await toggle.click();
		equal(await golf.count(), 0, 'the control folds them away again');
		equal(B.errors.length, 0, B.errors.join('\n'));
	});
}
