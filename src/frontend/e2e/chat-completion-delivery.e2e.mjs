import { equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { test } from 'node:test';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';
import generated from './chat-delivery.fixture.json' with { type: 'json' };

const { wish, delivery_id: id, title, summary, ref: fileRef, body, details } = generated;
const prRef = 'https://github.com/example/a-very-long-synthetic-repository-name/pull/12345';
const proposal = [
	'Open the proposal and start with the rollout section. It describes the initial audience, the review window and the handoff to the maintainer.',
	'Then compare the checklist against the acceptance criteria. Leave any missing evidence in the review thread so we have one place to resolve it.'
];
const extra = [...details, ...proposal];
// the chat's page carries the loom's words without its ids (plain.py for_person); a fixture with the raw heading hid
// a second box for every delivery (his screenshot, 2026-12-23)
const chatBody = body.replace(`delivered &${wish}: `, 'Delivered: ');
const receipt = {
	id: 'letter:synthetic:receipt',
	from: 's-inbox/test',
	threads: ['inbox'],
	at: at(575),
	body: chatBody.replace(fileRef, prRef) + proposal.join('\n')
};
const request = {
	id: 'letter:synthetic:request',
	person: true,
	from: 'person:ada',
	threads: ['inbox'],
	at: at(574),
	body: 'Please show the release evidence.'
};
const reply = {
	id: 'letter:synthetic:reply',
	person: true,
	from: 'person:ada',
	threads: ['inbox'],
	re: receipt.id,
	at: at(576),
	body: 'I can read this reply in history.'
};
const parts = (withReceipt, withResult, tagged) => {
	const p = fixture();
	p.index.bodies = {
		commands: ['/wake', '/molt', '/reincarnate'],
		choices: ['codex/gpt-6.2-sol', 'codex/gpt-6.3-astra']
	};
	const ref = tagged ? fileRef : prRef;
	const letter = tagged
		? {
				...receipt,
				body: chatBody + proposal.join('\n'),
				delivery_receipt: id,
				blobs: [
					{ sha: 'a'.repeat(64), mime: 'application/pdf', size: 10, name: 'review-notes.pdf' }
				]
			}
		: receipt;
	p['conversation/0'] = withReceipt ? [request, letter, reply] : [request];
	const inbox = p['thread/inbox'];
	inbox.letters = p['conversation/0'];
	if (withResult) {
		inbox.wishes.push({
			wish,
			thread: 'inbox',
			line: title,
			state: 'delivered',
			stamps: [{ stamp: 'delivered', at: at(575) }],
			says: [{ id: request.id, quote: title, cites: 'whole' }],
			results: [
				{
					kind: tagged ? 'file' : 'pr',
					ref,
					line: summary,
					at: at(575),
					delivered: true,
					delivery_id: id
				}
			]
		});
		inbox.board.calls.push({
			kind: 'verdict',
			wish,
			line: title,
			result: summary,
			at: at(575),
			ref,
			delivery_id: id
		});
	}
	return reindex(p);
};

for (const narrow of [false, true]) {
	test(narrow ? 'narrow, result then receipt' : 'desktop, receipt then result', async () => {
		const baseline = !!process.env.CHAT_BASELINE;
		const B = await open({
			parts: baseline ? parts(true, true, narrow) : parts(!narrow, narrow, narrow),
			viewport: narrow ? { width: 390, height: 844 } : { width: 1440, height: 900 }
		});
		try {
			const { page } = B;
			if (narrow) await page.locator('#compose .face').click();
			const chat = narrow ? page.locator('.conversation-sheet') : page.locator('.desk-chat');
			const box = narrow ? chat.locator('#say') : page.locator('#say');
			const structured = chat.locator(`[data-item="${id}"]`);
			const raw = chat.locator(`[data-letter="${receipt.id}"]`);
			const shot = async (label) => {
				if (process.env.CHAT_SHOTS)
					await page.screenshot({
						path: join(process.env.CHAT_SHOTS, `${label}-${narrow ? 'narrow' : 'desktop'}.png`)
					});
			};
			if (baseline) {
				await structured.waitFor();
				await raw.waitFor();
				await box.fill('/mol');
				await shot('before');
				return;
			}
			if (narrow) await structured.waitFor();
			else await raw.waitFor();
			B.loom.set(parts(true, true, narrow));
			await structured.waitFor();
			await chat.getByText(reply.body, { exact: true }).waitFor();
			equal(await structured.count(), 1);
			equal(await raw.count(), 1);
			equal(await raw.getAttribute('data-item'), id);
			const expectedRef = narrow ? fileRef : prRef;
			const resultLink = structured.getByRole('link', {
				name: narrow ? /Open file/ : /Open pull request/
			});
			equal(await resultLink.getAttribute('href'), expectedRef);
			await page
				.context()
				.route(expectedRef, (route) => route.fulfill({ body: 'Synthetic result page' }));
			const popupWait = page.waitForEvent('popup');
			await resultLink.click();
			const popup = await popupWait;
			await popup.getByText('Synthetic result page').waitFor();
			equal(popup.url(), expectedRef);
			await popup.close();
			ok(await structured.getByText(summary, { exact: true }).isVisible());
			for (const line of extra)
				equal(await structured.getByText(line, { exact: false }).count(), 1);
			if (narrow) await structured.getByText('review-notes.pdf', { exact: false }).waitFor();
			equal(await chat.locator('.quote-line').innerText(), title);
			await structured.getByRole('button', { name: 'agree', exact: false }).waitFor();
			await box.fill('ordinary text /mol');
			equal(await page.getByRole('option', { name: '/molt', exact: true }).count(), 0);
			await box.fill('/mol');
			await page.getByRole('option', { name: '/molt', exact: true }).waitFor();
			await shot('after');
			await box.press('ArrowDown');
			await box.press('Enter');
			equal(await box.inputValue(), '/molt ');
			await box.fill('/molt codex/6.');
			await page.getByRole('option', { name: /gpt-6.2-sol/ }).waitFor();
			await shot('arguments');
			await box.fill('/molt codex/6.3');
			await page.getByRole('option', { name: '/molt codex/gpt-6.3-astra', exact: true }).click();
			equal(await box.inputValue(), '/molt codex/gpt-6.3-astra');
			await box.fill('/molt codex/gpt-6.2');
			await box.press('Tab');
			equal(await box.inputValue(), '/molt codex/gpt-6.2-sol');
			equal(B.loom.sent.length, 0);
			await box.fill('/molt codex/gpt-6.2-sol');
			await box.dispatchEvent('keydown', { key: 'Enter', ctrlKey: true, isComposing: true });
			equal(B.loom.sent.length, 0);
			const sentCommand = page.waitForResponse(
				(response) => response.ok() && response.url().endsWith('/v1/loom/letters')
			);
			await box.press('Control+Enter');
			await sentCommand;
			equal(await box.inputValue(), '');
			equal(B.loom.sent.at(-1)?.body, '/molt codex/gpt-6.2-sol');
			const local = parts(true, true, narrow);
			const localId = 'wish.result:local';
			const localLine = 'A local draft ready to read';
			local['thread/inbox'].wishes[0].results.push({
				kind: 'file',
				ref: '/home/review-notes.md',
				line: localLine,
				at: at(577),
				delivered: true,
				delivery_id: localId
			});
			B.loom.set(reindex(local));
			const localCard = chat.locator(`[data-item="${localId}"]`);
			await localCard.getByText(localLine, { exact: true }).waitFor();
			equal(await localCard.getByText(localLine, { exact: false }).count(), 1);
			await localCard.getByRole('button', { name: /review-notes.md/ }).waitFor();
			equal(B.errors.length, 0, B.errors.join('\n'));
		} finally {
			await B.close();
		}
	});
}

test('phone chat shows the person’s delivery and keeps legacy results visible', async (t) => {
	const fixtureParts = parts(true, true, true);
	const inbox = fixtureParts['thread/inbox'];
	const personResult = inbox.wishes[0].results[0];
	personResult.audience = 'person';
	const worker = {
		...personResult,
		delivery_id: 'wish.result:worker',
		audience: 'thread:inbox',
		line: 'Delivered to the opener',
		at: at(574)
	};
	const noted = {
		kind: 'pr',
		ref: prRef,
		line: 'Draft is green',
		at: at(577),
		delivered: false,
		delivery_id: 'wish.result:noted'
	};
	// the same kind of note once its pull request is merged and loaded: the loom counts it delivered, nobody handed it over
	const merged = {
		...worker,
		audience: undefined,
		line: 'PR #7 opened',
		at: at(578),
		held: 'f'.repeat(40),
		delivery_id: 'wish.result:landed-merged'
	};
	inbox.wishes[0].results.push(worker, noted, merged);
	inbox.board.calls.push({
		...inbox.board.calls.at(-1),
		delivery_id: merged.delivery_id,
		at: merged.at,
		result: merged.line
	});
	inbox.board.calls.push({
		...inbox.board.calls.at(-1),
		delivery_id: worker.delivery_id,
		at: worker.at,
		result: worker.line
	});
	const B = await open({
		parts: reindex(fixtureParts),
		viewport: { width: 390, height: 844 }
	});
	t.after(() => B.close());
	await B.page.locator('#compose .face').click();
	const chat = B.page.locator('.conversation-sheet');
	const personCard = chat.locator(`[data-item="${id}"]`);
	const workerCard = chat.locator(`[data-item="${worker.delivery_id}"]`);
	await personCard.waitFor();
	equal(await workerCard.count(), 0);
	equal(await chat.getByText(noted.line).count(), 0, 'a step on the way is not a delivery');
	equal(await chat.getByText(merged.line).count(), 0, 'nor is it once its pull request is merged');
	delete worker.audience;
	B.loom.set(reindex(fixtureParts));
	await workerCard.waitFor();
});
