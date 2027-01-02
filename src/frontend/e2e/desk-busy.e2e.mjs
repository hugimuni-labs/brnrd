import { test } from 'node:test';
import { deepEqual, equal, ok } from 'node:assert/strict';
import { chromium, webkit } from 'playwright';
import { fixture, reindex, at } from './fixture.mjs';
import { open } from './harness.mjs';

const evidence =
	'The reading room now opens on the public network. The upstairs desk still needs a key, and the staff entrance stays locked until a second check.';
const question =
	'Which reading room? Confirm by 2027-01-08 16:00Z before the hold expires. Please read the full access instructions and check the accessibility guide first.';
const instruction =
	'Run the access check and copy the confirmation into the visitor book before leaving the building.';

function busy() {
	const data = fixture();
	data.index.desk_projects = [];
	const inbox = data['thread/inbox'];
	inbox.title = data.index.threads.find((t) => t.id === 'inbox').title =
		'Letters with no thread yet';
	const calls = (inbox.board.calls = []);
	function work(wish, line, state = 'heard', parent) {
		const w = {
			wish,
			line,
			state,
			parent,
			thread: 'inbox',
			at: at(50),
			stamps: [],
			sender: 'person'
		};
		inbox.wishes.push(w);
		return w;
	}
	work('w-resume', 'Finish the library map');
	for (let i = 1; i <= 21; i++) {
		const line = 'Room ' + i + ' access';
		const w = work('w-room' + i, line, 'delivered');
		const r = {
			delivery_id: 'wish.result:room' + i,
			kind: 'url',
			ref: 'https://example.org/rooms/' + i,
			at: at(60 + i),
			line: i === 21 ? evidence : line,
			delivered: true
		};
		w.results = [r];
		if (i === 21) {
			r.replaces = 'wish.result:old';
			w.results.unshift({
				...r,
				delivery_id: r.replaces,
				replaces: undefined,
				at: at(49),
				line: 'Earlier access notes',
				decision: 'correct'
			});
		}
		calls.push({
			kind: 'verdict',
			wish: w.wish,
			line,
			result: r.line,
			at: r.at,
			ref: r.ref,
			delivery_id: r.delivery_id
		});
	}
	work('w-step', 'Staff access', 'granting', 'w-room21').internal_assignment = true;
	function ask(id, line, parent, rank) {
		const w = work(id, line, 'heard', parent);
		w.sender = 'resident';
		const call = {
			kind: 'ask',
			wish: id,
			line,
			parent,
			rank,
			waits: 'reader',
			actionable: true,
			at: w.at
		};
		calls.push(call);
		return call;
	}
	Object.assign(ask('w-roomchoice', question, 'w-room20', 3), {
		choices: ['North', 'South'],
		steps: [instruction],
		rec: 'North has a lift.'
	});
	ask('w-key', 'Collect the staff key', 'w-step', 1);
	ask('w-other', 'brnrd runtime wish w-internal --left same', 'w-room19', 2);
	return reindex(data);
}

for (const browserType of [chromium, webkit]) {
	test(
		browserType.name() + ' keeps decisions and resumable work above a busy review queue',
		async (t) => {
			const B = await open({
				parts: busy(),
				browserType,
				viewport: { width: 375, height: 812 },
				ready: '.brd:not([data-partial]) .desk5 .shelf'
			});
			t.after(B.close);
			const { page } = B;
			page.setDefaultTimeout(6000);
			const shelf = page.locator('.shelf');
			const detail = page.locator('.inspect');
			const row = (text) => shelf.locator('.entry').filter({ hasText: text });
			const decision = row('Which reading room?');
			const report = row('Room 21 access');
			const back = async () => detail.getByRole('button', { name: '‹ Back' }).click();
			const shot = async (name, width) => {
				if (process.env.DESK_SHOTS)
					await page.screenshot({
						path:
							process.env.DESK_SHOTS + '/' + browserType.name() + '-' + width + '-' + name + '.png'
					});
			};
			for (const width of [320, 375, 1829]) {
				await page.setViewportSize({ width, height: 812 });
				await decision.waitFor();
				await shelf.getByText(/Ready to review · 21/i).waitFor();
				for (const entry of [decision, row('Finish the library map')]) {
					const box = await entry.boundingBox();
					ok(
						box.y >= 0 &&
							box.y + box.height <= (await shelf.locator('.bar.bottom').boundingBox()).y,
						JSON.stringify(box)
					);
					console.log(width, await entry.locator('strong').innerText(), box.y, box.height);
				}
				ok((await decision.innerText()).includes('16:00Z'));
				ok((await decision.innerText()).includes('North / South'));
				ok(!/w-internal|brnrd runtime/.test(await shelf.innerText()));
				equal(await shelf.locator('.entry strong').first().innerText(), 'Which reading room?');
				ok(!(await shelf.innerText()).includes('Letters with no thread yet'));
				await shelf.getByRole('button', { name: /Show 1 more decision/ }).waitFor();
				await shot('overview', width);
				await decision.click();
				const title = await detail.locator('h2').innerText();
				const rest = await detail.locator('.original-letter').first().innerText();
				equal(title + ' ' + rest, question);
				equal((await detail.innerText()).split(title).length, 2);
				await detail.getByText(instruction, { exact: true }).waitFor();
				equal(await detail.getByRole('button', { name: /Discuss|Chat/ }).count(), 1);
				await detail.getByRole('button', { name: /Discuss this/ }).waitFor();
				ok(!/T[0-9]{2}:[0-9]{2}/.test(await detail.innerText()));
				await shot('request', width);
				await back();
				await report.click();
				await detail.getByText('Collect the staff key', { exact: true }).waitFor();
				equal(await detail.locator('.entry').count(), 1);
				await detail.getByRole('heading', { name: /Still open/i }).waitFor();
				equal((await detail.innerText()).split(evidence).length, 2);
				equal(
					await detail.locator('a.evidence').getAttribute('href'),
					'https://example.org/rooms/21'
				);
				equal(await detail.locator('h2').evaluate((x) => getComputedStyle(x).fontSize), '22px');
				ok(await detail.locator('.paper').evaluate((x) => x.scrollWidth <= x.clientWidth));
				await shot('delivery', width);
				if (width === 375) {
					const enlarged = await page.addStyleTag({
						content:
							'.desk5 .inspect :is(h2,p,small,button) {font-size: 150% !important;line-height:1.35 !important}'
					});
					ok(
						await detail
							.locator('.paper,.bar')
							.evaluateAll((nodes) => nodes.every((x) => x.scrollWidth <= x.clientWidth))
					);
					await shot('enlarged', width);
					await enlarged.evaluate((node) => node.remove());
				}
				await back();
				await shelf.getByRole('button', { name: 'Results', exact: true }).click();
				await report.waitFor();
				equal(await row('Earlier access notes').count(), 0);
				await shot('results', width);
				await report.click();
				await detail.getByRole('button', { name: /Replaces Earlier access notes/ }).click();
				equal(await detail.getByRole('button', { name: 'Accept delivery' }).count(), 0);
				await back();
				await detail.getByRole('button', { name: 'Accept delivery' }).waitFor();
				await back();
				await shelf.getByRole('button', { name: 'Overview', exact: true }).click();
			}
			await shelf.getByRole('button', { name: /Show 1 more decision/ }).click();
			await row('Room 19 access').waitFor();
			ok(!/w-internal|brnrd runtime/.test(await shelf.innerText()));
			await shelf.getByRole('button', { name: /All 21/ }).click();
			equal(
				await row(/Room \d+ access/)
					.filter({ hasText: 'Ready for review' })
					.count(),
				21
			);
			deepEqual(B.loom.sent, []);
			deepEqual(B.errors, []);
		}
	);
}
