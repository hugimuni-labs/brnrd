import { test } from 'node:test';
import { equal } from 'node:assert/strict';
import { fixture } from './fixture.mjs';
import { open } from './harness.mjs';

test('work views stay in reach on a phone and preserve the activity board', async () => {
	const parts = fixture();
	parts.index.goals = [
		{
			id: 'paid-subscriptions',
			stands: 'Find pilot prospects',
			now: 'Researching live projects',
			next: 'Invite one pilot',
			stake: 'Find a repeatable route to paid subscriptions'
		}
	];
	const delivery = 'wish.result:bravo-v1';
	parts['thread/inbox'].board.calls.find((call) => call.wish === 'w-bravo0000000').delivery_id =
		delivery;
	const B = await open({ parts, viewport: { width: 390, height: 844 } });
	try {
		const { page } = B;
		const nav = page.getByRole('navigation', { name: 'Work views' });
		const scroll = await page.locator('#board').evaluate((board) => {
			board.scrollLeft = 350;
			return board.scrollLeft;
		});
		// on a phone the overview's goal line opens the goals; the buttons show once a view is open. A tap in place:
		// Playwright's click would scroll the overview into view and move the board scroll this test keeps.
		await page
			.locator('#overview .ov-goal')
			.first()
			.evaluate((e) => e.click());
		await page.getByRole('region', { name: 'Goals', exact: true }).locator('summary').click();
		equal(await page.getByText('Researching live projects').isVisible(), true);

		await page.getByRole('button', { name: '‹ Board' }).click();
		equal(await page.locator('#board').evaluate((board) => board.scrollLeft), scroll);
		await page.locator('#overview .ov-calls').evaluate((e) => e.click());
		await page.getByRole('button', { name: 'which parser grammar?' }).click();
		await page.getByRole('button', { name: 'Wish history' }).click();
		await page.waitForSelector(
			'[data-column="charlie"] [data-item="w-charlie0000000:ask"].highlight'
		);
		await page.locator('[data-column="charlie"] .home').click();
		await page.locator('#overview .ov-calls').click();
		await nav.getByRole('button', { name: 'To judge 1' }).click();
		await page.getByRole('button', { name: 'bravo happens' }).click();
		equal(await page.getByText('threads/bravo/README.md', { exact: true }).isVisible(), true);

		let sent;
		await page.route('**/v1/loom/letters', async (route) => {
			sent = route.request().postDataJSON();
			await route.fulfill({ json: { id: 'loom:ada:review', thread: 'inbox' } });
		});
		await page.getByRole('button', { name: 'Accept', exact: true }).click();
		await page.getByText('Decision · sent').waitFor();
		equal(sent.delivery_id, delivery);

		await page.getByRole('button', { name: '‹ Board' }).click();
		equal(B.errors.length, 0, B.errors.join('\n'));
	} finally {
		await B.close();
	}
});

test('a goal shows its linked work and opens its ask and its latest delivery', async () => {
	const parts = fixture();
	const delivery = 'wish.result:bravo-v1';
	parts['thread/inbox'].board.calls.find((call) => call.wish === 'w-bravo0000000').delivery_id =
		delivery;
	Object.assign(
		parts['thread/inbox'].board.calls.find((call) => call.wish === 'w-charlie0000000'),
		{
			blocks: 'alpha pilot brief',
			meanwhile: [{ wish: 'w-foxtrot0000000', line: 'foxtrot outreach', state: 'read' }]
		}
	);
	parts.index.goals = [
		{
			id: 'growth',
			stands: 'No pipeline yet',
			now: 'Pilot outreach',
			next: 'A repeatable route',
			stake: 'Paying users',
			progress: { heard: 1, delivered: 1 },
			asks: [
				{
					wish: 'w-charlie0000000',
					line: 'which parser grammar?',
					blocks: 'w-alpha',
					waits: 'ada',
					at: '2026-11-24T20:00:00Z'
				}
			],
			blocked: true,
			delivery: {
				wish: 'w-bravo0000000',
				line: 'bravo happens',
				delivery_id: delivery,
				at: '2026-11-24T21:00:00Z'
			},
			moved: '2026-11-24T21:00:00Z',
			stalled: false
		}
	];
	const B = await open({ parts, viewport: { width: 390, height: 844 } });
	try {
		const { page } = B;
		const nav = page.getByRole('navigation', { name: 'Work views' });
		// on a phone the overview's goal line opens the goals; the buttons show once a view is open
		await page.locator('#overview .ov-goal').first().click();
		equal(
			await page
				.getByRole('region', { name: 'Goals', exact: true })
				.getByText('waits for you')
				.isVisible(),
			true
		);
		await page.getByRole('region', { name: 'Goals', exact: true }).locator('summary').click();
		equal(await page.getByText('1 not started · 1 in work', { exact: false }).isVisible(), true);

		await page.getByRole('button', { name: 'Ask · which parser grammar?' }).click();
		equal(await page.getByRole('heading', { name: 'which parser grammar?' }).isVisible(), true);
		equal(await page.getByText('Holds up · alpha pilot brief').isVisible(), true);
		equal(
			await page.getByRole('button', { name: 'foxtrot outreach · not started' }).isVisible(),
			true
		);
		equal(await nav.getByRole('button', { name: 'Asks 1' }).getAttribute('aria-pressed'), 'true');

		await nav.getByRole('button', { name: 'Goals', exact: true }).click();
		await page.getByRole('region', { name: 'Goals', exact: true }).locator('summary').click();
		await page.getByRole('button', { name: 'Latest delivery · bravo happens' }).click();
		equal(await page.getByRole('heading', { name: 'bravo happens' }).isVisible(), true);
		equal(new URL(page.url()).searchParams.get('delivery'), delivery);
		equal(await page.getByRole('button', { name: 'Accept', exact: true }).isVisible(), true);
		equal(B.errors.length, 0, B.errors.join('\n'));
	} finally {
		await B.close();
	}
});

test('a backlink to a wish opens its waiting review, or its history when none waits', async () => {
	const parts = fixture();
	parts['thread/inbox'].board.calls.find((call) => call.wish === 'w-bravo0000000').delivery_id =
		'wish.result:bravo-v1';
	const B = await open({ parts, viewport: { width: 390, height: 844 } });
	try {
		const { page } = B;
		const base = new URL(page.url());
		base.search = '?wish=w-bravo0000000';
		await page.goto(base.href);
		await page.getByRole('heading', { name: 'bravo happens' }).waitFor();
		equal(new URL(page.url()).searchParams.get('delivery'), 'wish.result:bravo-v1');
		equal(await page.getByRole('button', { name: 'Accept', exact: true }).isVisible(), true);

		base.search = '?wish=w-charlie0000000';
		await page.goto(base.href);
		await page.waitForSelector(
			'[data-column="charlie"] [data-item="w-charlie0000000:ask"].highlight'
		);
		equal(new URL(page.url()).searchParams.get('delivery'), null);
		equal(B.errors.length, 0, B.errors.join('\n'));
	} finally {
		await B.close();
	}
});
