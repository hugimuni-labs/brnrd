import { test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { fixture, reindex, at } from './fixture.mjs';
import { open } from './harness.mjs';

function replay() {
	const data = fixture();
	const t = data['thread/bravo'],
		w = t.wishes[0];
	const calls = data['thread/inbox'].board.calls;
	const guide = 'Reader handbook';
	t.title = 'Prepare the reading room';
	data.index.threads.find((x) => x.id === t.id).title = t.title;
	t.work = {
		owner: 'me',
		line: 'Check access before opening.',
		plan: 'The shelves are ready. The door is still locked.'
	};
	Object.assign(w.results[0], {
		delivery_id: 'wish.result:book',
		line: guide,
		replaces: 'wish.result:earlier'
	});
	w.results.unshift({
		...w.results[0],
		at: at(4),
		delivery_id: 'wish.result:earlier',
		replaces: undefined,
		decision: 'correct'
	});
	w.line = 'Make the handbook available before opening the doors.';
	data['thread/echo'].title = 'Reading group';
	data.index.threads.find((x) => x.id === 'echo').title = 'Reading group';
	Object.assign(calls[1], {
		delivery_id: 'wish.result:book',
		result: guide,
		ref: w.results[0].ref
	});
	const ask = {
		wish: 'w-door000000000',
		line: 'Unlock the door',
		thread: t.id,
		parent: w.wish,
		sender: 'resident',
		at: at(12),
		stamps: [],
		state: 'heard'
	};
	t.wishes.push(ask);
	calls.push({
		kind: 'ask',
		wish: ask.wish,
		line: ask.line,
		at: ask.at,
		parent: w.wish,
		actionable: true
	});
	data.index.desk_projects = [
		{
			id: 'Library',
			threads: ['bravo', 'alpha', 'echo'],
			goals: ['readership'],
			aim: 'A second visit'
		}
	];
	data.index.goals = [
		{
			id: 'readership',
			trying: [
				{
					wish: data['thread/alpha'].wishes[0].wish,
					by: '2027-02-01',
					expect: 'Look for a second visit.',
					because: 'The reading room opened.',
					line: 'Review attendance',
					overdue: true
				}
			]
		}
	];
	data['conversation/0'] = [
		{
			id: w.says[0].id,
			body: 'Prepare a handbook and open the reading room.',
			person: true,
			at: at(1),
			from: 'person:reader',
			threads: ['inbox']
		},
		{
			id: 'out-book',
			delivery_receipt: 'wish.result:book',
			body: 'The handbook is ready to read.',
			from: 's-test/a',
			at: at(8),
			threads: ['inbox']
		}
	];
	return reindex(data);
}
for (const browserType of [chromium, webkit])
	test(
		browserType.name() +
			' replays existing records without writing and retains the route at every breakpoint',
		async (t) => {
			const B = await open({
				parts: replay(),
				browserType,
				viewport: { width: 375, height: 812 },
				ready: '.brd:not([data-partial]) .desk5 .shelf'
			});
			t.after(B.close);
			const { page } = B;
			page.setDefaultTimeout(5000);
			const writes = [];
			page.on('request', (req) => {
				if (req.method() === 'POST' && /\/send|\/letter/.test(req.url())) writes.push(req.url());
			});
			const shot = async (name) => {
				if (process.env.DESK_SHOTS && browserType === webkit)
					await page.screenshot({ path: process.env.DESK_SHOTS + '/' + name + '.png' });
			};
			const button = (name) => page.getByRole('button', { name, exact: true });
			const click = async (name) => button(name).click();
			const entry = (name, root = '.shelf') =>
				page.locator(root + ' .entry').filter({ hasText: name });
			const back = async () => {
				await page.goBack();
			};
			const topic = page.locator('.topic').filter({ hasText: 'Prepare the reading room' });
			await entry('Unlock the door').waitFor();
			await shot('desk');
			ok(!/no body|wake or settle/i.test(await page.locator('.shelf').innerText()));
			await click('Threads');
			await shot('threads');
			ok(!/no body|wake or settle/i.test(await page.locator('.shelf').innerText()));
			await topic.click();
			await shot('thread');
			for (const width of [799, 800, 960, 1199, 1200, 1440, 375]) {
				await page.setViewportSize({ width, height: 812 });
				await entry('Reader handbook', '.inspect').waitFor();
				equal(await page.locator('.shelf').isVisible(), width >= 800);
				equal(await page.locator('.talk').isVisible(), width >= 1200);
				ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
				if (width === 1440 || width === 960) await shot(width === 1440 ? 'wide' : 'mid');
			}
			await entry('Reader handbook', '.inspect').click();
			await button('Accept delivery').waitFor();
			await shot('guide');
			await click('Trace this delivery →');
			await button('All events').waitFor();
			await page.locator('.history-followed .disclosure').first().click();
			await shot('history');
			await back();
			await click('Discuss in chat ↗');
			const editor = page.locator('#say');
			await page
				.getByText('About Reader handbook · Revision 2', { exact: true })
				.filter({ visible: true })
				.first()
				.waitFor();
			await editor.fill('Can we add a diagram?');
			await shot('chat');
			await back();
			await button('Accept delivery').waitFor();
			await back();
			await entry('Reader handbook', '.inspect').waitFor();
			await back();
			await topic.waitFor();
			await click('Results');
			await shot('results');
			equal(await entry('Reader handbook').count(), 1);
			equal(await entry('Unlock the door').count(), 0);
			await entry('Reader handbook').click();
			await page.getByRole('button', { name: /Replaces Reader handbook · Revision 1/ }).click();
			equal(await button('Accept delivery').count(), 0);
			await back();
			await button('Accept delivery').waitFor();
			await back();
			await click('Overview');
			await page.getByLabel('Project', { exact: true }).selectOption('Library');
			await shot('scope');
			await page
				.locator('.shelf .undertaking')
				.filter({ hasText: 'Reading group' })
				.filter({ hasText: 'Waiting' })
				.waitFor();
			await entry('Review attendance').click();
			await shot('review');
			await back();
			await click('Threads');
			equal(await page.locator('.topic').count(), 3);
			await click('Chat');
			equal(await editor.inputValue(), 'Can we add a diagram?');
			deepEqual(writes, []);
			deepEqual(B.errors, []);
		}
	);

for (const browserType of [chromium, webkit]) {
	test(
		browserType.name() + ' scopes a deep-linked approval and keeps outstanding work visible',
		async (t) => {
			const B = await open({
				parts: replay(),
				browserType,
				path: '/?thing=wish.result%3Abook',
				viewport: { width: 375, height: 812 },
				ready: '.brd:not([data-partial]) .desk5 .inspect'
			});
			t.after(B.close);
			const { page } = B;
			page.setDefaultTimeout(8000);
			const inspect = page.locator('.inspect');
			const approve = inspect.getByRole('button', { name: 'Accept delivery' });
			await approve.waitFor();
			deepEqual(B.loom.sent, []);
			await approve.click();
			await approve.waitFor({ state: 'detached' });
			equal(B.loom.sent.length, 1);
			equal(B.loom.sent[0].delivery_id, 'wish.result:book');
			equal(B.loom.sent[0].verdict, 'agree');
			await inspect.locator('.entry').filter({ hasText: 'Unlock the door' }).waitFor();
			await page.goBack();
			await page.locator('.shelf .entry').filter({ hasText: 'Unlock the door' }).waitFor();
			equal(await page.locator('.shelf .entry').filter({ hasText: 'Reader handbook' }).count(), 0);
			await page.getByRole('button', { name: 'Results', exact: true }).click();
			await page.locator('.shelf .entry').filter({ hasText: 'Reader handbook' }).waitFor();
			await page.getByRole('button', { name: 'Overview', exact: true }).click();
			await page.locator('.shelf .entry').filter({ hasText: 'Review attendance' }).click();
			await page.getByRole('button', { name: 'Review now' }).click();
			await page.getByRole('button', { name: 'Draft request ↗' }).click();
			await page.locator('#say').waitFor();
			ok((await page.locator('#say').inputValue()).includes('Keep the scheduled report'));
			equal(B.loom.sent.length, 1);
			await page.goto(B.base + '?board=classic');
			await page.locator('.brd:not([data-partial]) #overview').waitFor();
			equal(await page.locator('.desk5').count(), 0);
			equal(B.loom.sent.length, 1);
			deepEqual(B.errors, []);
		}
	);
}

for (const browserType of [chromium, webkit])
	test(browserType.name() + ' resumes individual open inbox work by identity', async (t) => {
		const data = replay();
		const inbox = data['thread/inbox'];
		for (const [id, line] of [
			['plants', 'Water the plants'],
			['lamps', 'Replace the lamps']
		]) {
			inbox.wishes.push({
				wish: 'w-' + id,
				thread: 'inbox',
				sender: 'person',
				state: 'heard',
				at: at(12),
				line,
				stamps: [],
				says: [{ id: 'letter-' + id, quote: 'Please ' + line, cites: 'whole' }]
			});
		}
		const B = await open({
			parts: reindex(data),
			browserType,
			viewport: { width: 375, height: 812 },
			ready: '.brd:not([data-partial]) .desk5 .shelf'
		});
		t.after(B.close);
		const { page } = B;
		page.setDefaultTimeout(5000);
		const entry = (line) => page.locator('.shelf .entry').filter({ hasText: line });
		await entry('Water the plants').waitFor();
		await page.getByRole('button', { name: 'Find', exact: true }).click();
		await page.getByLabel('Find on Desk').fill('lamps');
		equal(await entry('Water the plants').count(), 0);
		await entry('Replace the lamps').click();
		await page.getByText('Please Replace the lamps', { exact: true }).waitFor();
		await page.getByRole('button', { name: 'Discuss in chat ↗', exact: true }).click();
		await page
			.getByText('About Replace the lamps', { exact: true })
			.filter({ visible: true })
			.first()
			.waitFor();
		await page.locator('#say').fill('Use warm white bulbs.');
		const sent = page.waitForRequest('**/v1/loom/letters');
		await page.locator('#compose .send').click();
		const body = (await sent).postDataJSON();
		deepEqual(body.desk.about, {
			kind: 'wish',
			thread: 'inbox',
			id: 'w-lamps',
			label: 'Replace the lamps'
		});
		equal(body.verdict, undefined);
	});

for (const browserType of [chromium, webkit])
	test(
		browserType.name() + ' scopes a shared inbox across search, details, history and results',
		async (t) => {
			const data = replay(),
				inbox = data['thread/inbox'];
			for (const [id, goal] of [
				['Cedar', 'a'],
				['Birch', 'b'],
				['Fern', undefined]
			]) {
				const letter = {
					id: 'source-' + id,
					at: at(12),
					from: 'person:reader',
					body: id + ' source',
					person: true,
					threads: ['inbox']
				};
				inbox.letters.push(letter);
				inbox.wishes.push({
					wish: 'w-' + id,
					thread: 'inbox',
					sender: 'person',
					state: 'granting',
					at: at(12),
					line: id + ' plan',
					goal,
					stamps: [],
					says: [{ id: letter.id, quote: letter.body, cites: 'whole' }],
					results: [
						{
							delivery_id: 'wish.result:' + id,
							kind: 'url',
							line: id + ' report',
							ref: 'https://example.org/' + id,
							delivered: true,
							at: at(14),
							decision: 'agree'
						}
					]
				});
			}
			inbox.wishes.push({
				wish: 'w-child',
				thread: 'inbox',
				sender: 'resident',
				parent: 'w-Cedar',
				line: 'Approve planting',
				state: 'heard',
				at: at(15),
				stamps: []
			});
			inbox.board.calls.push({
				kind: 'ask',
				wish: 'w-child',
				parent: 'w-Cedar',
				line: 'Approve planting',
				at: at(15)
			});
			data.index.desk_projects.push(
				{
					id: 'a',
					threads: ['inbox'],
					goals: ['a'],
					whole_threads: [],
					wishes: ['w-Cedar', 'w-child']
				},
				{ id: 'b', threads: ['inbox'], goals: ['b'], whole_threads: [], wishes: ['w-Birch'] },
				{ id: 'whole', threads: ['inbox'], goals: [] }
			);
			const B = await open({
				parts: reindex(data),
				browserType,
				viewport: { width: 960, height: 812 },
				ready: '.brd:not([data-partial]) .desk5 .shelf'
			});
			t.after(B.close);
			const { page } = B;
			page.setDefaultTimeout(5000);
			const choose = (id) => page.getByLabel('Project', { exact: true }).selectOption(id);
			const click = (name) => page.getByRole('button', { name, exact: true }).click();
			const shelf = page.locator('.shelf'),
				detail = page.locator('.inspect');
			const check = async (root, word, excluded) => {
				await root.getByText(word, { exact: false }).first().waitFor();
				ok(!excluded.test(await root.innerText()), await root.innerText());
			};
			await choose('a');
			await check(shelf, 'Cedar plan', /Birch|Fern/);
			await check(shelf, 'Approve planting', /Birch|Fern/);
			await click('Find');
			const search = page.getByLabel('Find on Desk');
			await search.fill('source');
			await check(shelf, 'Cedar source', /Birch|Fern/);
			await shelf.getByText(/Cedar source/).click();
			await check(detail, 'Cedar source', /Birch|Fern/);
			await click('What followed →');
			await check(detail, 'Cedar', /Birch|Fern/);
			await page.goBack();
			await check(detail, 'Cedar source', /Birch|Fern/);
			await search.fill('Birch');
			ok(!/Birch|Fern/.test(await shelf.innerText()));
			await search.fill('');
			await click('Threads');
			await shelf.locator('.topic').filter({ hasText: 'inbox' }).click();
			await check(detail, 'Cedar plan', /Birch|Fern/);
			await click('Results');
			await check(shelf, 'Cedar report', /Birch|Fern/);
			await choose('b');
			await check(shelf, 'Birch report', /Cedar|Fern|Approve planting/);
			await click('Overview');
			await check(shelf, 'Birch plan', /Cedar|Fern|Approve planting/);
			await choose('whole');
			await shelf.getByText('Fern plan', { exact: true }).waitFor();
			await click('Results');
			for (const name of ['Cedar', 'Birch', 'Fern'])
				await shelf.getByText(name + ' report', { exact: true }).waitFor();
		}
	);

for (const browserType of [chromium, webkit]) {
	test(
		browserType.name() +
			' separates Desk speakers and keeps the writing page control outside the input',
		async (t) => {
			const data = replay();
			data['conversation/0'].push({
				id: 'answer',
				at: at(12),
				from: 's-test/a',
				threads: ['inbox'],
				body: 'I checked the room and the first stack of books is ready. The second stack still needs labels. Let me know if you want to review the list together.'
			});
			const B = await open({
				parts: reindex(data),
				browserType,
				viewport: { width: 1829, height: 951 },
				ready: '.brd:not([data-partial]) .desk5 .shelf'
			});
			t.after(B.close);
			const { page } = B;
			page.setDefaultTimeout(5000);
			const mine = page.locator('.desk-messages article.his').first();
			const reply = page.locator('.desk-messages article').filter({ hasText: 'second stack' });
			for (const width of [1829, 1200, 820, 375, 320]) {
				await page.setViewportSize({ width, height: 812 });
				if (width === 375)
					await page.locator('.shelf').getByRole('button', { name: 'Chat', exact: true }).click();
				await reply.waitFor();
				const input = page.locator('#compose #say');
				await input.fill('This draft should fit beside the open button.');
				await page.waitForFunction(() => {
					const box = document.querySelector('#compose #say');
					return box && box.scrollHeight <= box.clientHeight + 1;
				});
				const field = await input.boundingBox();
				const expand = await page.locator('#compose .say-expand').boundingBox();
				const a = await mine.boundingBox(),
					b = await reply.boundingBox();
				ok(a.x > b.x && a.x + a.width > b.x + b.width && b.width <= 860, JSON.stringify({ a, b }));
				ok(
					field.x + field.width <= expand.x &&
						expand.x + expand.width <= width &&
						expand.height >= 40,
					JSON.stringify({ field, expand })
				);
				if (process.env.DESK_SHOTS && browserType === webkit)
					await page.screenshot({ path: process.env.DESK_SHOTS + '/chat-' + width + '.png' });
				if (width === 375) {
					await page.setViewportSize({ width, height: 407 });
					await input.fill(
						'Could we move the line to the other side of the message too? I wonder which way feels more natural when reading a long conversation.'
					);
					// The short draft can already be multiline before the board receives the resize.
					await page.waitForFunction(
						() => document.documentElement.style.getPropertyValue('--phone-height') === '407px'
					);
					await page.locator('#compose.multi').waitFor();
					const tall = await input.boundingBox();
					ok(tall.width > 0.78 * width && tall.height > field.height, JSON.stringify(tall));
					for (const selector of ['.keep-draft', '.send']) {
						const action = await page.locator('#compose ' + selector).boundingBox();
						ok(
							action.y >= tall.y + tall.height && action.y + action.height <= 407,
							JSON.stringify({ action, tall })
						);
					}
					if (process.env.DESK_SHOTS && browserType === webkit)
						await page.screenshot({ path: process.env.DESK_SHOTS + '/chat-tall.png' });
				}
			}
			deepEqual(B.errors, []);
		}
	);
}
