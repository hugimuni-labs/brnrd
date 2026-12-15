// A person's answer to an ask is visibly tied to it in the chat (self threads/ask-reply-link): a press shows its
// pick with a link to the ask, never "B &w-…"; an "other" answer carries the ask as `re` and quotes it; an ask asked
// in a letter shows once, as its card, with every choice it named. Shots: BRNRD_CHAT_FILES_SHOTS=<dir>, the dir CI already uploads.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { fixture, reindex, at } from './fixture.mjs';
import { open } from './harness.mjs';

const WISH = 'w-charlie0000000';
const ASK_LETTER = 's-test-inbx/ask01';

function parts() {
	const p = fixture();
	const inbox = p['thread/inbox'];
	const call = inbox.board.calls.find((c) => c.wish === WISH);
	// as raised on 2026-12-15: an action ask, answered by reply, three choices
	Object.assign(call, {
		letter: ASK_LETTER,
		ask_type: 'action',
		answered_by: 'reply',
		choices: ['Xcode signed in', 'Sasha pressed it', 'both done'],
		line: 'B needs Sasha once. Can you sign Xcode in tonight, and ask Sasha to press Request Access?'
	});
	p['conversation/0'] = [
		...(p['conversation/0'] ?? []),
		{
			id: ASK_LETTER,
			at: at(100),
			from: 's-test-inbx',
			to: 'person:ada',
			threads: ['inbox'],
			body: `ask ${WISH} from thread:inbox: ${call.line}\nrec: both`
		},
		{
			id: 'letter:mine:press',
			at: at(101),
			from: 'person:ada',
			to: 'inbox',
			person: true,
			threads: ['inbox'],
			body: `Sasha pressed it &${WISH}`,
			wish: WISH,
			verdict: 'agree'
		},
		{
			id: 'letter:mine:other',
			at: at(102),
			from: 'person:ada',
			to: 'inbox',
			person: true,
			threads: ['inbox'],
			body: "Hmm, I think I am an admin, so can't my user do that?",
			wish: WISH,
			verdict: 'agree',
			re: ASK_LETTER
		}
	];
	const wish = p['thread/charlie'].wishes.find((w) => w.wish === WISH);
	wish.says = [
		...(wish.says ?? []),
		{ id: ASK_LETTER, quote: 'B needs Sasha once', cites: 'whole' }
	];
	return reindex(p);
}

for (const [name, viewport] of [
	['phone', { width: 390, height: 844 }],
	['desktop', { width: 1440, height: 900 }]
]) {
	test(`${name}: the ask shows once with every choice; a press and an other answer point at it`, async (t) => {
		const B = await open({ parts: parts(), viewport });
		t.after(() => B.close());
		const { page } = B;
		let chat;
		if (name === 'phone') {
			await page.locator('#compose .face').click();
			chat = page.getByRole('region', { name: 'brnrd', exact: true });
		} else {
			await B.show('inbox');
			chat = page.locator('.desk-chat');
		}
		await chat.waitFor();
		// the press: its pick, and a link to the ask, never the raw tag
		const ref = chat.locator(`[data-ask-ref="${WISH}"]`);
		await ref.first().waitFor({ timeout: 8000 });
		const text = await chat.innerText();
		assert.ok(!text.includes('&w-'), 'no raw tag in the chat: ' + text);
		assert.ok(text.includes('Sasha pressed it'));
		// the ask's letter is not drawn beside its card
		assert.equal(await chat.locator(`[data-letter="${ASK_LETTER}"]`).count(), 0);
		// the other answer quotes the ask (not "ask w-…: " noise)
		const quote = await chat.locator('[data-letter="letter:mine:other"] .quote-words').innerText();
		assert.ok(quote.startsWith('B needs Sasha once'), quote);
		// the card carries every choice
		const labels = await chat.locator('.ask-buttons').first().locator('button').allInnerTexts();
		assert.deepEqual(labels.slice(0, 4), [
			'Xcode signed in',
			'Sasha pressed it',
			'both done',
			'other'
		]);
		const dir = process.env.BRNRD_CHAT_FILES_SHOTS;
		if (dir) {
			mkdirSync(dir, { recursive: true });
			await page.screenshot({ path: join(dir, `ask-reply-${name}.png`) });
		}
		assert.deepEqual(B.errors, []);
	});
}
