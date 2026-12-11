import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';
import { fixture, reindex } from './fixture.mjs';

const wish = 'w-alpha0000000';
for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: saved disposition with repeated wish annotations loads`, async () => {
		const parts = fixture();
		const l = parts['thread/inbox'].letters.find((l) => l.id === 'letter:mine:100');
		const w = parts['thread/alpha'].wishes[0];
		l.wishes = [w, { ...w }];
		// the brnrd chat reads the conversation's pages: the letter is on its first
		parts['conversation/0'] = [l];
		const B = await open({ parts: reindex(parts), browserType });
		try {
			await B.page.addInitScript(() => {
				localStorage.setItem(
					'board.place',
					JSON.stringify({ open: ['d:letter:mine:100'], opened: 'inbox' })
				);
			});
			await B.page.reload();
			// the brnrd chat stands in its own column on a desktop and draws the letter once
			const letter = B.page.locator('.desk-chat [data-letter="letter:mine:100"]');
			await letter.waitFor();
			assert.equal(await letter.count(), 1);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}

for (const browserType of [chromium, webkit]) {
	for (const view of ['timeline', 'restart']) {
		test(`${browserType.name()}: duplicate says in ${view}`, async () => {
			const parts = fixture();
			const w = parts['thread/alpha'].wishes[0];
			w.says.push({ ...w.says[0] });
			w.letters.push(w.letters[0]);
			const B = await open({ parts: reindex(parts), browserType });
			try {
				const selector = `[data-column="alpha"]`;
				if (view === 'restart') {
					await B.page.addInitScript(
						(wish) =>
							localStorage.setItem(
								'board.place',
								JSON.stringify({ open: [`w:alpha|${wish}`], opened: 'alpha' })
							),
						wish
					);
					await B.page.reload();
				} else await B.show('alpha');
				await B.page.locator(`${selector} [data-letter="letter:mine:100"]`).first().waitFor();
				assert.equal(
					await B.page.locator(`${selector} [data-letter="letter:mine:100"]`).count(),
					1
				);
				assert.deepEqual(B.errors, []);
			} finally {
				await B.close();
			}
		});
	}
}

for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: repeated topic citations and fuel shells render`, async () => {
		const parts = fixture();
		parts.topics[0].cites.push(parts.topics[0].cites[0]);
		parts.index.fuel.push({ ...parts.index.fuel[0] });
		const B = await open({ parts: reindex(parts), browserType });
		try {
			await B.page.goto(B.base + 'topics');
			await B.page.locator('[data-topic="board"]').click();
			assert.equal(await B.page.locator('[data-topic="board"] .topic-cites button').count(), 2);
			assert.equal(await B.page.locator('#fuel [data-shell="claude"]').count(), 1);
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}
