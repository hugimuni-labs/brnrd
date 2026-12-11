import { test } from 'node:test';
import assert from 'node:assert/strict';
import { webkit } from 'playwright';
import { fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

test('Yours gives both ask types the same button treatment in WebKit', async (t) => {
	const parts = fixture();
	const calls = parts['thread/inbox'].board.calls;
	const question = calls.find((call) => call.kind === 'ask');
	delete question.choices;
	question.line = 'Which parser grammar should I use?';
	const action = {
		...question,
		wish: 'w-bravo0000000',
		ref: 's-test-brav/a1',
		ask_type: 'action',
		line: 'Run the setup once and tell me what it prints.',
		steps: ['printf "Setup ready"']
	};
	parts['thread/inbox'].board.calls = [question, action];
	const B = await open({ parts: reindex(parts), browserType: webkit });
	t.after(() => B.close());

	for (const { wish } of [question, action]) {
		const card = B.page.locator(`#overview [data-yours-wish="${wish}"]`);
		const controls = card.locator('.ask-buttons button');
		await controls
			.first()
			.waitFor({ timeout: 5000 })
			.catch(async (error) => {
				error.message += '\nYours contains: ' + (await B.page.locator('#overview').innerText());
				throw error;
			});
		assert.deepEqual(await controls.allInnerTexts(), ['reply', 'later']);
		const styles = await controls.evaluateAll((buttons) =>
			buttons.map((button) => ({
				border: getComputedStyle(button).borderTopStyle,
				padding: getComputedStyle(button).paddingInlineStart,
				left: button.getBoundingClientRect().left,
				right: button.getBoundingClientRect().right
			}))
		);
		for (const style of styles) {
			assert.equal(style.border, 'solid');
			assert.ok(parseFloat(style.padding) > 0);
		}
		assert.ok(styles[1].left - styles[0].right >= 6);
	}
	const shot = process.env.BRNRD_ASK_CARDS_SCREENSHOT;
	if (shot) await B.page.locator('#overview').screenshot({ path: shot });
	assert.deepEqual(B.errors, []);
});

test('goal and main-thread list rows open inspectors beside the same chat', async (t) => {
	const B = await open();
	t.after(() => B.close());
	const page = B.page;
	const chat = page.locator('.desk-chat');
	await chat.locator('#say').fill('draft in the conversation');
	await page.locator('[data-phone-goal="growth"]').click();
	await page.getByRole('region', { name: 'growth timeline' }).waitFor();
	assert.equal(await chat.locator('#say').inputValue(), 'draft in the conversation');

	await page.getByRole('button', { name: 'Close inspector' }).click();
	await page.getByRole('button', { name: /Clear goal/ }).click();
	await page.locator('[data-phone-place="work"]').click();
	await page.locator('#overview [data-key="thread:inbox"]').click();
	await page.getByRole('region', { name: 'Main conversation timeline' }).waitFor();
	assert.equal(await chat.locator('#say').inputValue(), 'draft in the conversation');
	assert.deepEqual(B.errors, []);
});
