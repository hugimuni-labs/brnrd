import { test } from 'node:test';
import { equal, ok } from 'node:assert/strict';
import { webkit } from 'playwright';
import { mkdir } from 'node:fs/promises';
import { fixture, reindex, at } from './fixture.mjs';
import { open } from './harness.mjs';
for (const width of [390, 1440]) {
	test(`chat decision semantics and markdown preview at ${width}px`, async (t) => {
		const parts = fixture();
		const wish = 'w-chatdecision1';
		parts['thread/inbox'].wishes.push({
			wish,
			thread: 'inbox',
			line: 'The model menu names every version clearly',
			state: 'accepted',
			stamps: [],
			results: [
				{
					kind: 'file',
					ref: 'review.md',
					line: 'The model menu review',
					at: at(599),
					delivered: true,
					delivery_id: 'wish.result:decision-test'
				}
			]
		});
		parts['conversation/0'] = ['agree', 'correct', 'drop'].map((verdict, i) => ({
			id: 'decision-' + i,
			at: at(600 + i),
			from: 'person:ada',
			person: true,
			threads: ['inbox'],
			wish,
			verdict,
			delivery_id: 'wish.result:decision-test',
			body:
				verdict === 'correct'
					? 'Please keep the model version visible.'
					: verdict === 'agree'
						? 'Thanks, the labels are clear.'
						: ''
		}));
		parts['conversation/0'].push({
			id: 'preview-example',
			at: at(604),
			from: 's-test-inbox',
			threads: ['inbox'],
			body: '**Do these first.** ' + 'The next step is ready for review. '.repeat(12)
		});
		const B = await open({
			parts: reindex(parts),
			browserType: webkit,
			viewport: { width, height: 844 }
		});
		t.after(() => B.close());
		if (width < 800) await B.page.locator('#compose .face').click();
		const pane = B.page.locator('.conversation-messages');
		await pane.locator('[data-letter="preview-example"]').waitFor();
		const decisions = pane.locator('.decision');
		if (!process.env.CHAT_BEFORE) {
			equal(await decisions.count(), 3);
			const remark = await pane.locator('[data-letter="decision-0"] .say').boundingBox();
			const row = await pane.locator('[data-letter="decision-0"]').boundingBox();
			const decision = await decisions.first().boundingBox();
			ok(remark.width < row.width - 16, 'remark bubble hugs its own words');
			ok(
				Math.abs(remark.y - decision.y - decision.height - 4) <= 1,
				'four pixels separate decision and remark'
			);

			equal(await pane.locator('[data-letter="decision-2"] .say').count(), 0);
			await pane.getByText('Please keep the model version visible.', { exact: true }).waitFor();
			await pane.getByText('Thanks, the labels are clear.', { exact: true }).waitFor();
			for (const [i, label] of [
				'You accepted',
				'You asked for a change',
				'You dropped'
			].entries()) {
				ok((await decisions.nth(i).innerText()).includes(label));
				ok((await decisions.nth(i).boundingBox()).height <= 60);
			}
			equal(
				(await pane.locator('[data-letter="preview-example"] .body').innerText()).includes('**'),
				false
			);
		}
		if (process.env.CHAT_SCREEN_DIR) {
			await mkdir(process.env.CHAT_SCREEN_DIR, { recursive: true });
			await B.page.screenshot({
				path:
					process.env.CHAT_SCREEN_DIR +
					'/chat-' +
					(process.env.CHAT_BEFORE ? 'before-' : 'after-') +
					width +
					'.png'
			});
		}
		if (!process.env.CHAT_BEFORE) {
			await decisions.first().click();
			await B.page.locator('[data-item="wish.result:decision-test"]').first().waitFor();
		}
	});
}
