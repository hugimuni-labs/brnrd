// The "You & me" tab: only his letters and the resident's letters to his channel, oldest to newest, a time on each,
// no ids until a tap, a long one clamped. It is the first view on a phone; a desktop keeps its three columns.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

const LONG = Array.from({ length: 12 }, (_, i) => `Line ${i + 1} of a long report.`).join('\n');
function talk() {
	const parts = fixture();
	const part = parts['thread/inbox'];
	const base = { threads: ['inbox'], from: 's-test-inbox0/x', to: 'channel:telegram:1' };
	part.letters.push(
		{ ...base, id: 'tg:out:1', at: at(200), body: 'I merged the first slice.' },
		{ ...base, id: 'tg:out:2', at: at(210), body: LONG },
		{ ...base, id: 'tg:notice', at: at(215), body: 'a loom notice', notice: true },
		{ ...base, id: 'tg:note', at: at(216), to: 'thread:inbox', body: 'a note to a thread' }
	);
	part.count = part.letters.length;
	return reindex(parts);
}
const shot = async (B, name) => {
	// the boot sequence covers the page for a moment
	await B.page.locator('.boot-glitch').waitFor({ state: 'detached' });
	return B.page.screenshot({ path: `${process.env.YOU_SHOTS || ''}${name}.png`, fullPage: false });
};

test('on a phone You & me opens first with only the two kinds of letter, a time each, and a tap for the rest', async () => {
	const B = await open({ parts: talk(), viewport: { width: 390, height: 844 } });
	try {
		const { page } = B;
		const region = page.getByRole('region', { name: 'You & me', exact: true });
		await region.waitFor();
		const says = region.locator('article');
		const text = await says.allInnerTexts();
		assert.ok(text.some((t) => t.includes('I merged the first slice.')));
		assert.ok(
			text.some((t) => t.includes('please make alpha happen')),
			'his letters are there'
		);
		assert.ok(!text.some((t) => t.includes('a loom notice')), 'a notice is not a message');
		assert.ok(!text.some((t) => t.includes('a note to a thread')), 'a note is not a message');
		assert.ok(!text.some((t) => t.includes('on it: thread')), 'a thread letter is not a message');
		for (const t of text) assert.match(t, /\d\d:\d\d/, 'every message shows a time');
		assert.ok(!text.some((t) => t.includes('tg:out:1')), 'no id by default');
		assert.ok(
			await region.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight < 4),
			'it opens at the bottom'
		);
		const mine = says.filter({ hasText: 'I merged the first slice.' });
		const his = says.filter({ hasText: 'please make alpha happen' });
		assert.ok(
			(await his.boundingBox()).x > (await mine.boundingBox()).x,
			'his on the right, mine on the left'
		);
		const long = says.filter({ hasText: 'Line 1 of' });
		assert.ok(
			await long.locator('.body').evaluate((el) => el.scrollHeight > el.clientHeight),
			'a long message is clamped'
		);
		await shot(B, 'you-390');
		await long.locator('button').click();
		assert.ok(await long.getByText('tg:out:2').isVisible(), 'a tap shows the id');
		await mine.locator('button').click();
		assert.ok(await long.getByText('tg:out:2').isVisible(), 'the first stays open');
		assert.ok(await mine.getByText('tg:out:1').isVisible(), 'and the second opens too');
		await long.locator('button').click();
		assert.ok(!(await long.getByText('tg:out:2').isVisible()), 'a second tap closes it');
		assert.equal(B.errors.length, 0, B.errors.join('\n'));
	} finally {
		await B.close();
	}
});

test('a desktop keeps its columns; ?view=you opens the tab', async () => {
	const plain = await open({ parts: talk(), viewport: { width: 1280, height: 800 } });
	try {
		assert.equal(await plain.page.getByRole('region', { name: 'You & me' }).count(), 0);
	} finally {
		await plain.close();
	}
	const B = await open({
		parts: talk(),
		viewport: { width: 1280, height: 800 },
		path: '/?view=you',
		opened: null
	});
	try {
		const region = B.page.getByRole('region', { name: 'You & me', exact: true });
		await region.getByText('I merged the first slice.').waitFor();
		await shot(B, 'you-1280');
		assert.equal(B.errors.length, 0, B.errors.join('\n'));
	} finally {
		await B.close();
	}
});
