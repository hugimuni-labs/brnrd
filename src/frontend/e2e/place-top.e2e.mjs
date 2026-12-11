// At 390 px a tap on the place he is already in takes its list back to the top; a tap on another place only switches.
import { test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { open } from './harness.mjs';

test('a tap on the selected place scrolls its list to the top', async (t) => {
	// A short screen, so the fixture's lists are longer than the pane.
	const B = await open({ viewport: { width: 390, height: 420 }, hasTouch: true });
	t.after(() => B.close());
	const page = B.page;
	const pane = page.locator('#overview .messages:visible');
	const top = () => pane.evaluate((el) => el.scrollTop);
	const down = async () => {
		await pane.evaluate((el) => (el.scrollTop = el.scrollHeight));
		const at = await top();
		ok(at > 0, 'the list is long enough to scroll');
		return at;
	};

	for (const place of ['yours', 'work']) {
		const tab = page.locator(`[data-phone-place="${place}"]`);
		await tab.tap();
		equal(await tab.getAttribute('aria-pressed'), 'true');
		await down();
		await tab.tap();
		await page.waitForFunction(
			() => [...document.querySelectorAll('#overview .messages')].every((el) => !el.scrollTop),
			null,
			{ timeout: 3000 }
		);
		equal(await top(), 0, `${place} is back at the top`);
		equal(await tab.getAttribute('aria-pressed'), 'true');
	}
});
