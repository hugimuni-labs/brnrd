import { test } from 'node:test';
import assert from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';
import { chromium, webkit } from 'playwright';

// A wish follows its source in the chat at every width; desktop opens the Main conversation thread block.
function parts() {
	const p = fixture();
	const letter = (step, body, parent, person = false) => ({
		id: `glow-${step}`,
		at: at(60 + step),
		from: person ? 'person:ada' : 's-test-alpha/glow',
		to: person ? 'thread:alpha' : 'person:ada',
		person,
		body,
		re: parent == null ? undefined : `glow-${parent}`,
		threads: ['inbox', 'alpha']
	});
	const letters = [
		letter(0, 'Can you check the CSV import?', null, true),
		letter(1, 'I reproduced the issue with a blank header.', 0),
		letter(2, 'The parser case passes.', 1)
	];
	const part = p['thread/alpha'];
	part.letters.push(...letters);
	part.count = part.letters.length;
	p['thread/inbox'].letters.push(...letters);
	p['thread/inbox'].count = p['thread/inbox'].letters.length;
	const wish = part.wishes[0];
	wish.says = [{ id: letters[0].id, quote: letters[0].body, cites: 'whole' }];
	wish.letters = [letters[0].id];
	wish.line = 'CSV import handles blank headers';
	wish.at = letters[0].at;
	wish.stamps = [{ stamp: 'heard', at: letters[0].at }];
	p['conversation/0'] = letters;
	return reindex(p);
}

for (const browserType of [chromium, webkit]) {
	for (const width of [390, 1440]) {
		test(`${browserType.name()}: wishes stay inline at ${width}px and open their provenance`, async () => {
			const B = await open({
				parts: parts(),
				browserType,
				viewport: { width, height: 900 },
				hasTouch: width < 800
			});
			try {
				const page = B.page;
				if (width < 800)
					await page.getByRole('button', { name: 'Open brnrd', exact: true }).click();
				const chat = page.locator(width < 800 ? '.conversation-sheet' : '.desk-chat');
				const wish = chat.locator('.trace-item.wish-glow');
				await wish.waitFor();
				assert.match(await wish.innerText(), /CSV import handles blank headers/);
				if (process.env.DESK_SHOTS && browserType === chromium)
					await page.screenshot({
						path: `${process.env.DESK_SHOTS}/after-${width}.png`,
						animations: 'disabled'
					});
				await wish.locator('.say').click();
				if (width < 800) {
					await chat.locator('.trace-lines path').first().waitFor({ state: 'attached' });
				} else {
					const lens = page.getByRole('region', { name: 'Main conversation timeline' });
					const block = page.locator('[data-column="inbox"]');
					await block.locator('.outline-wish[data-wish="w-alpha0000000"].highlight').waitFor();
					assert.ok(await chat.isVisible());
					await page.keyboard.press('Escape');
					await block.waitFor({ state: 'detached' });
					await page.locator('.desk-chat .chat-head .face').click();
					await lens.waitFor();
				}
				assert.deepEqual(B.errors, []);
			} finally {
				await B.close();
			}
		});
	}
}
