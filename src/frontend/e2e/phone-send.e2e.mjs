import { webkit } from 'playwright';
import { test } from 'node:test';
import { ok, deepEqual } from 'node:assert/strict';
import { open } from './harness.mjs';
async function phone(persistent = false) {
	const B = await open({
		viewport: { width: 375, height: 812 },
		browserType: webkit,
		hasTouch: true,
		persistent
	});
	await B.page.evaluate(() => window.__board.go('inbox'));
	await B.page.locator('.conversation-sheet').waitFor();
	B.form = B.page.locator('#compose:visible');
	return B;
}
async function press(B, text) {
	await B.form.locator('textarea').fill(text);
	await B.form.locator('.send').tap();
}
async function eventually(fn, message) {
	for (let i = 0; i < 100; i++) {
		if (fn()) return;
		await new Promise((r) => setTimeout(r, 100));
	}
	ok(fn(), message);
}
test('T1 failed draft save keeps write box and status separate', async () => {
	const B = await phone();
	try {
		await B.page.route('**/v1/loom/drafts', (r) => r.fulfill({ status: 503, body: '{}' }));
		await B.form.locator('textarea').fill('hello');
		await B.form.locator('.note').waitFor();
		const box = await B.form.locator('textarea').boundingBox(),
			note = await B.form.locator('.note').boundingBox();
		ok(box.width >= 160, 'write box is at least 160px wide');
		ok(note.y >= box.y + box.height, 'status has its own line');
	} finally {
		await B.close();
	}
});
test('T2 draft warning clears after send', async () => {
	const B = await phone();
	try {
		await B.page.route('**/v1/loom/drafts', (r) => r.fulfill({ status: 503, body: '{}' }));
		await B.form.locator('textarea').fill('hello');
		await B.form.locator('.note').waitFor();
		await B.form.locator('.send').tap();
		await eventually(() => B.loom.sent.length === 1, 'letter arrived');
		await B.page.waitForTimeout(100);
		ok(!(await B.form.locator('.note').count()), 'draft warning does not outlive send');
	} finally {
		await B.close();
	}
});
test('T3 offline send resumes online', async () => {
	const B = await phone();
	try {
		await B.page.context().setOffline(true);
		await press(B, 'offline first');
		await B.page.waitForTimeout(300);
		await B.page.context().setOffline(false);
		await eventually(() => B.loom.sent.length === 1, 'offline letter arrives online');
	} finally {
		await B.close();
	}
});
test('T4 second press queues behind offline first', async () => {
	const B = await phone();
	try {
		await B.page.context().setOffline(true);
		await press(B, 'first');
		await B.page.waitForTimeout(300);
		await press(B, 'second');
		await B.page.waitForTimeout(300);
		await B.page.context().setOffline(false);
		await eventually(() => B.loom.sent.length === 2, 'both pressed letters arrive');
		deepEqual(
			B.loom.sent.map((x) => x.body),
			['first', 'second']
		);
	} finally {
		await B.close();
	}
});
test('T5 offline file survives closed page and sends on next load', async () => {
	const B = await phone(true);
	try {
		await B.page
			.locator('input[type=file]')
			.setInputFiles({ name: 'proof.txt', mimeType: 'text/plain', buffer: Buffer.from('proof') });
		await B.page.context().setOffline(true);
		await press(B, 'kept with file');
		await B.page.locator('[data-outbox]').filter({ hasText: 'kept with file' }).waitFor();
		const context = B.page.context();
		const page = await context.newPage();
		await B.page.close();
		await context.setOffline(false);
		await page.goto(B.base);
		await eventually(() => B.loom.sent.length === 1, 'queued letter resumes after page close');
		ok(B.loom.sent[0].files?.length === 1, 'file token travels with restored letter');
		deepEqual(
			B.loom.uploads.map((x) => x.body.toString()),
			['proof'],
			'restored file bytes arrive after reconnect'
		);
	} finally {
		await B.close();
	}
});
test('T6 failed send trace flushes online without message contents', async () => {
	const B = await phone(),
		traces = [];
	try {
		await B.page.route('**/v1/loom/trace', (r) => {
			traces.push(r.request().postDataJSON());
			return r.fulfill({ status: 204 });
		});
		await B.page.context().setOffline(true);
		await press(B, 'private message');
		await B.page.waitForFunction(
			() =>
				JSON.parse(localStorage.getItem('board.sendTrace') || '[]').some(
					(row) => row.step === 'owner'
				),
			null,
			{ timeout: 10000 }
		);
		await B.page.context().setOffline(false);
		await eventually(() => traces.length > 0, 'failed send trace is posted after recovery');
		ok(!JSON.stringify(traces).includes('private message'), 'trace excludes message');
	} finally {
		await B.close();
	}
});

test('T7 refused storage sends directly, and keeps the editor if that fails too', async () => {
	const B = await phone();
	try {
		const refuseStorage = () => {
			window.indexedDB.open = () => {
				throw new DOMException('refused', 'QuotaExceededError');
			};
		};
		// Also on the next document, should the page reload before the press.
		await B.page.addInitScript(refuseStorage);
		await B.page.evaluate(refuseStorage);
		await B.page.route('**/v1/loom/letters', (r) =>
			r.fulfill({
				status: 403,
				body: '{"error":"test refusal"}',
				contentType: 'application/json'
			})
		);
		await press(B, 'keep me in editor');
		await B.form.locator('.err').filter({ hasText: 'test refusal' }).waitFor();
		ok((await B.form.locator('textarea').inputValue()) === 'keep me in editor', 'editor preserved');
		ok((await B.page.locator('[data-outbox]').count()) === 0, 'no queued appearance');
		ok(B.loom.sent.length === 0, 'nothing sent while the server refuses');
		await B.page.unroute('**/v1/loom/letters');
		await B.form.locator('.send').tap();
		await eventually(() => B.loom.sent.length === 1, 'letter goes out without local storage');
		ok(B.loom.sent[0].body === 'keep me in editor');
		await B.form.locator('.note').filter({ hasText: 'sent without an offline copy' }).waitFor();
		ok((await B.form.locator('textarea').inputValue()) === '', 'editor cleared once sent');
	} finally {
		await B.close();
	}
});
test('T8 held refusal is visible and dropping it releases next message', async () => {
	const B = await phone();
	try {
		await B.page.route('**/v1/loom/letters', (r) =>
			r.request().postDataJSON().body === 'refused'
				? r.fulfill({
						status: 403,
						body: '{"error":"test refusal"}',
						contentType: 'application/json'
					})
				: r.continue()
		);
		await press(B, 'refused');
		await B.page.locator('[data-outbox]').filter({ hasText: 'test refusal' }).waitFor();
		await press(B, 'after held');
		await B.page.waitForTimeout(300);
		ok(B.loom.sent.length === 0, 'later message waits behind refusal');
		await B.page
			.locator('[data-outbox]')
			.filter({ hasText: 'test refusal' })
			.getByRole('button', { name: 'drop', exact: true })
			.click();
		await eventually(() => B.loom.sent.length === 1, 'drop releases next message');
		ok(B.loom.sent[0].body === 'after held');
	} finally {
		await B.close();
	}
});
test('T9 another account never sees or sends original account outbox', async () => {
	const B = await phone(true);
	try {
		await B.page.context().setOffline(true);
		await press(B, 'account one secret');
		await B.page.locator('[data-outbox]').waitFor();
		const context = B.page.context(),
			page = await context.newPage();
		await B.page.close();
		await context.route('**/v1/loom/send-owner', (r) =>
			r.fulfill({
				status: 200,
				body: '{"owner":"second-account"}',
				contentType: 'application/json'
			})
		);
		await context.setOffline(false);
		await page.goto(B.base);
		await page.locator('#overview').waitFor();
		await page.evaluate(() => window.__board.go('inbox'));
		await page.waitForTimeout(800);
		ok(
			(await page.locator('[data-outbox]').count()) === 0,
			'other account cannot see held message'
		);
		ok(
			!(await page.locator('body').innerText()).includes('account one secret'),
			'queued text never leaks through the editor or drafts'
		);
		ok(B.loom.sent.length === 0, 'other account cannot send held message');
	} finally {
		await B.close();
	}
});

test('T10 transaction abort after put succeeds sends directly and never looks queued', async () => {
	const B = await phone(true);
	try {
		await B.page
			.locator('input[type=file]')
			.setInputFiles({ name: 'proof.txt', mimeType: 'text/plain', buffer: Buffer.from('proof') });
		await B.page.evaluate(() => {
			const put = IDBObjectStore.prototype.put;
			IDBObjectStore.prototype.put = function (...args) {
				const request = put.apply(this, args);
				request.addEventListener('success', () => {
					window.__putSucceeded = true;
					this.transaction.abort();
				});
				return request;
			};
		});
		await press(B, 'cannot commit');
		await eventually(() => B.loom.sent.length === 1, 'letter sent directly after the abort');
		ok(B.loom.sent[0].body === 'cannot commit');
		ok(B.loom.sent[0].files?.length === 1, 'file travels with the direct send');
		ok(B.loom.uploads.length === 1, 'file bytes uploaded once');
		ok((await B.page.locator('[data-outbox]').count()) === 0, 'request success is not a commit');
		ok((await B.page.locator('.attached-file').count()) === 0, 'attachment cleared once sent');
		ok(
			await B.page.evaluate(() => window.__putSucceeded === true),
			'put succeeded before the transaction aborted'
		);
		await B.form.locator('.note').filter({ hasText: 'sent without an offline copy' }).waitFor();
	} finally {
		await B.close();
	}
});

test('T11 typing during storage commit keeps the next text', async () => {
	const B = await phone();
	try {
		await B.page.context().setOffline(true);
		await B.page.evaluate(() => {
			const open = indexedDB.open.bind(indexedDB);
			indexedDB.open = (...args) =>
				new Proxy(open(...args), {
					get: (target, key) => Reflect.get(target, key, target),
					set: (target, key, value) => {
						Reflect.set(
							target,
							key,
							key === 'onsuccess'
								? (event) => setTimeout(() => value.call(target, event), 400)
								: value,
							target
						);
						return true;
					}
				});
		});
		await press(B, 'first press');
		await B.form.locator('textarea').fill('typing next');
		await B.page.locator('[data-outbox]').filter({ hasText: 'first press' }).waitFor();
		ok(
			(await B.form.locator('textarea').inputValue()) === 'typing next',
			'new text survives queue completion'
		);
	} finally {
		await B.close();
	}
});
test('T12 upload refusal is held and can be dropped', async () => {
	const B = await phone(true);
	try {
		await B.page.route('**/v1/loom/files?*', (r) =>
			r.fulfill({
				status: 413,
				body: '{"error":"test upload refused"}',
				contentType: 'application/json'
			})
		);
		await B.page
			.locator('input[type=file]')
			.setInputFiles({ name: 'proof.txt', mimeType: 'text/plain', buffer: Buffer.from('proof') });
		await press(B, 'file refused');
		const held = B.page.locator('[data-outbox]').filter({ hasText: 'test upload refused' });
		await held.waitFor();
		if (process.env.BRNRD_BOARD_SHOTS)
			await B.page.screenshot({ path: process.env.BRNRD_BOARD_SHOTS + '/held-upload.png' });
		await held.getByRole('button', { name: 'drop', exact: true }).click();
		await held.waitFor({ state: 'detached' });
		ok(B.loom.sent.length === 0);
	} finally {
		await B.close();
	}
});

test('T13 retries a broken network route without an online event', async () => {
	const B = await phone();
	try {
		await B.page.evaluate(() => window.__board.resumeOutbox());
		let attempts = 0;
		await B.page.route('**/v1/loom/send-owner', (r) =>
			++attempts <= 2 ? r.abort('failed') : r.continue()
		);
		await press(B, 'route returns later');
		await eventually(
			() => B.loom.sent.length === 1,
			'retry survives failed identity probes without online event'
		);
		ok(attempts >= 3);
	} finally {
		await B.close();
	}
});

for (const [kind, start, fields] of [
	['answer', () => window.__board.startPhoneAnswer('w-askaskaskask'), ['wish', 'verdict']],
	['reply', () => window.__board.startReply({ id: 'letter-1', body: 'earlier words' }), ['re']]
])
	test(`T14 a queued ${kind} does not ride on the next message`, async () => {
		const B = await phone();
		try {
			await B.page.context().setOffline(true);
			await B.page.evaluate(start);
			await press(B, 'first');
			await B.page.locator('[data-outbox]').filter({ hasText: 'first' }).waitFor();
			await press(B, 'second');
			await B.page.locator('[data-outbox]').filter({ hasText: 'second' }).waitFor();
			await B.page.context().setOffline(false);
			await eventually(() => B.loom.sent.length === 2, 'both arrive');
			const [first, second] = B.loom.sent;
			for (const f of fields) {
				ok(first[f], `first carries ${f}`);
				ok(!second[f], `second carries no ${f}`);
			}
		} finally {
			await B.close();
		}
	});

test('T15 a page opened without send-owner queues under the kept account', async () => {
	const B = await phone(true);
	try {
		await B.page.evaluate(() => window.__board.resumeOutbox());
		const context = B.page.context();
		await context.route('**/v1/loom/send-owner', (r) => r.abort('failed'));
		const page = await context.newPage();
		await B.page.close();
		await page.goto(B.base);
		await page.locator('#overview').waitFor();
		await page.evaluate(() => window.__board.go('inbox'));
		await page.locator('.conversation-sheet').waitFor();
		await page
			.locator('input[type=file]')
			.setInputFiles({ name: 'proof.txt', mimeType: 'text/plain', buffer: Buffer.from('proof') });
		const form = page.locator('#compose:visible');
		await form.locator('textarea').fill('pressed blind');
		await form.locator('.send').tap();
		await page.locator('[data-outbox]').filter({ hasText: 'pressed blind' }).waitFor();
		ok(B.loom.sent.length === 0);
		await context.unroute('**/v1/loom/send-owner');
		await eventually(() => B.loom.sent.length === 1, 'arrives once the account answers');
		await page.waitForTimeout(500);
		ok(B.loom.sent.length === 1, 'exactly once');
		ok(B.loom.sent[0].files?.length === 1, 'with its file');
	} finally {
		await B.close();
	}
});

test('T16 outbox rows say their state once', async () => {
	const B = await phone();
	try {
		const shot = (name) =>
			process.env.BRNRD_BOARD_SHOTS &&
			B.page.screenshot({ path: `${process.env.BRNRD_BOARD_SHOTS}/${name}.png` });
		let refuse = false;
		await B.page.route('**/v1/loom/letters', (r) =>
			refuse
				? r.fulfill({
						status: 403,
						body: '{"error":"test refusal"}',
						contentType: 'application/json'
					})
				: r.abort('failed')
		);
		await press(B, 'first words');
		const rows = B.page.locator('[data-outbox]');
		await rows.first().waitFor();
		const status = rows.first().getByRole('status');
		ok((await status.count()) === 1, 'state is shown once');
		ok((await status.innerText()).includes('not sent yet'), 'queued state is visible');
		ok(
			await rows.first().getByText('first words', { exact: true }).isVisible(),
			'the same bubble holds its text'
		);
		await shot('outbox-waiting');
		refuse = true;
		await rows.filter({ hasText: 'test refusal' }).waitFor({ timeout: 20000 });
		await press(B, 'second words');
		await rows.filter({ hasText: 'second words' }).waitFor();
		ok((await rows.first().innerText()).includes('the others wait for this one'));
		await shot('outbox-held');
	} finally {
		await B.close();
	}
});

test('a refused wish reply stays linked on Retry and lets the next letter send', async () => {
	const B = await phone();
	try {
		const wish = 'w-charlie0000000';
		const attempts = [];
		await B.page.route('**/v1/loom/letters', (route) => {
			const payload = route.request().postDataJSON();
			if (payload.body !== 'first words') return route.fallback();
			attempts.push(payload);
			return attempts.length === 1
				? route.fulfill({
						status: 400,
						json: { error: 'Value error, wish and verdict come together' }
					})
				: route.fallback();
		});
		await B.page.evaluate((id) => window.__board.startReply({ id, body: 'Earlier ask' }), wish);
		await press(B, 'first words');
		const first = B.page.locator('[data-outbox]').filter({ hasText: 'first words' });
		const status = first.getByRole('status');
		await status
			.getByText('not sent: this reply could not be linked. Reload the page, then tap Retry.', {
				exact: true
			})
			.waitFor({ timeout: 5000 });
		await press(B, 'second words');
		await eventually(
			() => B.loom.sent.some((letter) => letter.body === 'second words'),
			'second letter sends'
		);
		ok(await first.isVisible(), 'the refused reply is kept');
		await first.getByRole('button', { name: 'Retry' }).click();
		await first.waitFor({ state: 'detached' });
		deepEqual(
			attempts.map(({ wish, verdict }) => [wish, verdict]),
			[
				[wish, undefined],
				[wish, undefined]
			]
		);
		ok(attempts[0].from_draft === attempts[1].from_draft, 'Retry keeps the original press ID');
	} finally {
		await B.close();
	}
});

test('a persistent HTTP 500 leaves the letter available for Retry and lets the next letter send', async () => {
	const B = await phone();
	try {
		await B.page.route('**/v1/loom/letters', (route) =>
			route.request().postDataJSON().body === 'first words'
				? route.fulfill({ status: 500, json: {} })
				: route.fallback()
		);
		await press(B, 'first words');
		await press(B, 'second words');
		await eventually(
			() => B.loom.sent.some((letter) => letter.body === 'second words'),
			'second letter sends despite the first returning HTTP 500'
		);
		const first = B.page.locator('[data-outbox]').filter({ hasText: 'first words' });
		ok(await first.getByRole('button', { name: 'Retry' }).isVisible());
		ok((await first.getByRole('status').innerText()).includes('brnrd refused this message'));
	} finally {
		await B.close();
	}
});

test('a stalled confirmation retries the same phone draft and unblocks the next message', async () => {
	const B = await phone();
	try {
		const attempts = [];
		await B.page.route('**/v1/loom/letters', async (route) => {
			const req = route.request();
			const payload = req.postDataJSON();
			attempts.push([payload.body, payload.from_draft, req.headers()['x-pressed-at']]);
			if (attempts.length === 1) {
				// The service accepted the message but the phone never received its response.
				await route.fetch();
				return;
			}
			await route.continue();
		});
		await press(B, 'first stalled message');
		await eventually(() => B.loom.sent.length === 1, 'server accepted the first attempt');
		await press(B, 'following message');
		await B.page.waitForFunction(() => window.__board.outbox.length === 0, null, {
			timeout: 14500
		});
		deepEqual(
			attempts.map(([text]) => text),
			['first stalled message', 'first stalled message', 'following message']
		);
		ok(attempts[0][1] && attempts[0][2]);
		deepEqual(attempts[0], attempts[1]);
		ok(attempts[1][1] !== attempts[2][1]);
	} finally {
		await B.close();
	}
});

test('incomplete owner and success responses keep the phone draft until a receipt arrives', async () => {
	const B = await phone();
	try {
		await B.page.evaluate(() => window.__board.resumeOutbox());
		let owners = 0;
		const ids = [];
		await B.page.route('**/v1/loom/send-owner', (r) =>
			++owners === 1 ? r.fulfill({ json: {} }) : r.continue()
		);
		await B.page.route('**/v1/loom/letters', (route) => {
			ok(owners > 1, 'never post without verifying the owner');
			ids.push(route.request().postDataJSON().from_draft);
			return ids.length === 1 ? route.fulfill({ status: 200, body: '{"id":' }) : route.continue();
		});
		await press(B, 'need a receipt');
		await eventually(() => B.loom.sent.length === 1, 'a retried request reached the server');
		await B.page.waitForFunction(() => window.__board.outbox.length === 0);
		ok(ids[0] && ids.length === 2 && ids[0] === ids[1]);
	} finally {
		await B.close();
	}
});
