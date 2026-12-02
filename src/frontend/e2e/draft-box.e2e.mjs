import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { open } from './harness.mjs';

const viewport = { width: 390, height: 844 };
const drafts = [
	'Check the invite link for Sasha',
	'Reply to the investor',
	'Trim the opening of the booth video',
	'Send the Summit follow-up',
	'Add the screenshots to the review'
];

const bottom = ({ y, height }) => y + height;
const near = (a, b, message) => assert.ok(Math.abs(a - b) <= 1, `${message}: ${a} vs ${b}`);

for (const browserType of [chromium, webkit]) {
	for (const surface of ['page', 'sheet']) {
		test(`${browserType.name()}: ${surface} keeps five drafts in three scrolling rows at 390px`, async () => {
			const B = await open({ browserType, viewport, hasTouch: true });
			try {
				const { page } = B;
				if (surface === 'sheet') {
					await page.locator('[data-phone-place="work"]').tap();
					await page.locator('#overview [data-work-rows] [data-tag="charlie"]').tap();
					await page.locator('[data-sheet="charlie"] #say').waitFor();
				}

				const editor = page.locator('#say');
				// the composer: the box, and on a phone past one line the button row beneath it (Composer's `multi`)
				const form = editor.locator('xpath=ancestor::form');
				const shelf = page.getByRole('region', { name: 'Unsent drafts' });
				const list = shelf.locator('.draft-list');
				const row = (index) =>
					shelf.getByRole('button', { name: 'Drop draft ' + drafts[index], exact: true });
				const live = shelf.getByRole('button', {
					name: 'The message you are writing',
					exact: true
				});
				const stash = page.getByRole('button', { name: 'Stash this message' });
				const above = page.locator(
					surface === 'sheet' ? '[data-sheet="charlie"] .messages' : '#overview'
				);

				for (const draft of drafts.slice(0, 3)) {
					await editor.fill(draft);
					await stash.tap();
					assert.equal(await editor.inputValue(), '');
				}
				await editor.fill(drafts[3]);
				const before = await Promise.all(
					[above, list, live, editor, form].map((el) => el.boundingBox())
				);

				await stash.tap();
				// A text that wraps costs the box a line when it is kept (P2): the pane above gives or takes exactly that
				// much, and the frame keeps its place against the box's top edge, its size untouched.
				const [kept, keptList, keptEditor, keptForm] = await Promise.all(
					[above, list, editor, form].map((el) => el.boundingBox())
				);
				near(
					kept.height + keptForm.height,
					before[0].height + before[4].height,
					'keeping the fourth draft: the pane gives or takes exactly the composer change'
				);
				near(
					keptList.y - keptEditor.y,
					before[1].y - before[3].y,
					'keeping the fourth draft leaves the frame in place against the box'
				);
				near(keptList.height, before[1].height, 'keeping the fourth draft leaves the frame height');
				await editor.fill(drafts[4]);
				await stash.tap();
				await editor.fill('The message I am working on now');

				const { clientHeight, scrollHeight, scrollTop } = await list.evaluate((el) => ({
					clientHeight: el.clientHeight,
					scrollHeight: el.scrollHeight,
					scrollTop: el.scrollTop
				}));
				assert.ok(scrollHeight > clientHeight, 'all five drafts overflow the frame');
				const count = shelf.getByText('5 kept', { exact: true });
				assert.equal(await count.textContent(), '5 kept');
				const [frame, newest, writing, countLine] = await Promise.all(
					[list, row(4), live, count].map((el) => el.boundingBox())
				);

				near(
					frame.height,
					(await row(4).locator('..').boundingBox()).height * 3,
					'three complete rows'
				);
				near(scrollTop + clientHeight, scrollHeight, 'starts scrolled to the bottom');
				near(bottom(newest), bottom(frame), 'newest draft is at the visible bottom');
				assert.ok(bottom(countLine) <= frame.y, 'count is above the scrolling frame');
				assert.ok(writing.y >= bottom(frame), 'writing row sits below the scrolling frame');
				assert.equal(
					await list
						.getByRole('button', { name: 'The message you are writing', exact: true })
						.count(),
					0
				);

				const after = await Promise.all(
					[above, list, live, editor, form].map((el) => el.boundingBox())
				);
				near(
					after[0].height + after[4].height,
					before[0].height + before[4].height,
					'adding drafts after the third: the pane gives or takes exactly the composer change'
				);
				for (const index of [1, 2]) {
					near(
						after[index].y - after[3].y,
						before[index].y - before[3].y,
						'adding drafts after the third keeps the frame and the writing row in place against the box'
					);
					near(after[index].height, before[index].height, 'and their height');
				}
				await list.evaluate((el) => (el.scrollTop = 0));
				near((await row(0).boundingBox()).y, frame.y, 'oldest draft can be reached inside the box');
				assert.deepEqual(
					await live.boundingBox(),
					writing,
					'scrolling the list leaves writing pinned'
				);
				assert.deepEqual(B.errors, []);
			} finally {
				await B.close();
			}
		});
	}
}

// P1: text that fits on one line moves nothing on the screen, every box where it was.
for (const browserType of [chromium, webkit]) {
	test(`${browserType.name()}: short drafts that never wrap move no box at 390px`, async () => {
		const B = await open({ browserType, viewport, hasTouch: true });
		try {
			const { page } = B;
			const editor = page.locator('#say');
			const shelf = page.getByRole('region', { name: 'Unsent drafts' });
			const list = shelf.locator('.draft-list');
			const stash = page.getByRole('button', { name: 'Stash this message' });
			const above = page.locator('#overview');
			const short = ['One', 'Two', 'Three', 'Four', 'Five'];
			for (const text of short.slice(0, 3)) {
				await editor.fill(text);
				await stash.tap();
			}
			await editor.fill(short[3]);
			// the box's width is the stash button's to move (it leaves with the text); its place and height are the claim
			const places = async () => {
				const [a, l, e] = await Promise.all([above, list, editor].map((el) => el.boundingBox()));
				return [a, l, { x: e.x, y: e.y, height: e.height }];
			};
			const before = await places();
			await stash.tap();
			assert.deepEqual(await places(), before, 'keeping the fourth moves no box');
			await editor.fill(short[4]);
			await stash.tap();
			await editor.fill('Six');
			assert.deepEqual(await places(), before, 'keeping the fifth moves no box');
			assert.deepEqual(B.errors, []);
		} finally {
			await B.close();
		}
	});
}
