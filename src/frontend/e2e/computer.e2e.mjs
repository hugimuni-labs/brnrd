import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';
for (const width of [390, 1440])
	for (const status of ['awake', 'asleep']) {
		test(`pinned computer ${width} ${status}`, async () => {
			const parts = fixture();
			parts['thread/alpha'].computer = { install: 'mac', name: 'MacBook', status };
			const B = await open({ parts: reindex(parts), viewport: { width, height: 900 } });
			try {
				await B.page.locator('[data-phone-place="work"]').click();
				const row = B.page.locator('.work-row[data-thread="alpha"]');
				assert.match(await row.innerText(), status === 'asleep' ? /MacBook · asleep/ : /MacBook/);
				await row.click();
				const head = B.page.locator('[data-column="alpha"] .heading');
				await head.waitFor();
				assert.match(await head.innerText(), status === 'asleep' ? /MacBook · asleep/ : /MacBook/);
				if (process.env.COMPUTER_SHOTS)
					await B.page.screenshot({ path: `${process.env.COMPUTER_SHOTS}/${width}-${status}.png` });
				assert.deepEqual(B.errors, []);
			} finally {
				await B.close();
			}
		});
	}
