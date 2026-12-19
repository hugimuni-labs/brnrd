import { equal, ok } from 'node:assert/strict';
import { join } from 'node:path';
import { test } from 'node:test';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const wish = 'w-synthetic123';
const id = 'wish.result:synthetic';
const title = 'Show the release evidence in chat';
const summary = 'The fix is ready for review';
const ref = 'https://github.com/example/a-very-long-synthetic-repository-name/pull/12345';
const receipt = {
	id: 'letter:synthetic:receipt',
	from: 's-inbox/test',
	threads: ['inbox'],
	at: at(575),
	body: `delivered &${wish}: ${title}\n${summary}: ${ref}\nReply ok to accept, or say what is off.`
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
	const letter = tagged ? { ...receipt, delivery_receipt: id } : receipt;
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
			results: [{ kind: 'pr', ref, line: summary, at: at(575), delivered: true, delivery_id: id }]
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
			equal(
				await structured.getByRole('link', { name: /Open pull request/ }).getAttribute('href'),
				ref
			);
			ok(await structured.getByText(summary, { exact: true }).isVisible());
			await structured.getByRole('button', { name: 'agree', exact: false }).waitFor();
			await box.fill('ordinary text /mol');
			equal(await page.getByRole('option', { name: '/molt', exact: true }).count(), 0);
			await box.fill('/mol');
			await page.getByRole('option', { name: '/molt', exact: true }).waitFor();
			await shot('after');
			await box.press('ArrowDown');
			await box.press('Enter');
			equal(await box.inputValue(), '/molt ');
			await box.fill('/molt codex/6.3');
			await page.getByRole('option', { name: '/molt codex/gpt-6.3-astra', exact: true }).click();
			equal(await box.inputValue(), '/molt codex/gpt-6.3-astra');
			await box.fill('/molt codex/gpt-6.2');
			await box.press('Tab');
			equal(await box.inputValue(), '/molt codex/gpt-6.2-sol');
			equal(B.loom.sent.length, 0);
			equal(B.errors.length, 0, B.errors.join('\n'));
		} finally {
			await B.close();
		}
	});
}
