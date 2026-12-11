import { test } from 'node:test';
import assert from 'node:assert/strict';
import { at, fixture, reindex } from './fixture.mjs';
import { open } from './harness.mjs';

// wish-glow: the wish in his phone conversation and its trace lines are a dithered amber, and the shimmer only ever
// moves opacity (a compositor animation: an idle chat repaints nothing). Reduced motion holds it still.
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

async function chat(reduced) {
	const B = await open({ parts: parts(), hasTouch: true, viewport: { width: 390, height: 844 } });
	if (reduced) await B.page.emulateMedia({ reducedMotion: 'reduce' });
	await B.page.getByRole('button', { name: 'Open brnrd', exact: true }).tap();
	const wish = B.page.locator('.conversation-sheet .you .trace-item.wish-glow');
	await wish.waitFor();
	return { B, wish };
}

test('at 390 the wish and its lines are a dithered amber, and only opacity animates', async () => {
	const { B, wish } = await chat(false);
	try {
		const page = B.page;
		const edge = await wish.evaluate((el) => getComputedStyle(el, '::before').backgroundImage);
		assert.match(edge, /data:image\/svg\+xml/);
		assert.match(decodeURIComponent(edge), /fill="#d9a441"/);
		assert.equal(await wish.locator('.glint').count(), 2);
		await wish.locator('.say').tap();
		const lines = page.locator('.conversation-sheet .trace-lines.glow');
		await lines.locator('svg.texture path').first().waitFor();
		assert.equal(await lines.locator('svg').count(), 3, 'texture and two glint layers');
		const stroke = await lines
			.locator('svg.texture path')
			.first()
			.evaluate((p) => getComputedStyle(p).stroke);
		assert.match(stroke, /url\(/, 'the stroke is the dither pattern');
		const animations = await page.evaluate(() =>
			document.getAnimations().map((a) => ({
				name: a.animationName,
				props: a.effect
					.getKeyframes()
					.flatMap((k) =>
						Object.keys(k).filter(
							(x) => !['offset', 'computedOffset', 'easing', 'composite'].includes(x)
						)
					)
			}))
		);
		const glints = animations.filter((a) => /glint/.test(a.name));
		assert.equal(glints.length, 4, JSON.stringify(animations));
		for (const a of glints) assert.deepEqual([...new Set(a.props)], ['opacity'], a.name);
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});

test('at 390 with reduced motion the glitter is still: no animation, the glints held at half', async () => {
	const { B, wish } = await chat(true);
	try {
		await wish.locator('.say').tap();
		await B.page
			.locator('.conversation-sheet .trace-lines.glow svg.glint-a path')
			.first()
			.waitFor();
		const running = await B.page.evaluate(() => document.getAnimations().length);
		assert.equal(running, 0);
		const opacity = await wish
			.locator('.glint')
			.first()
			.evaluate((el) => Number(getComputedStyle(el).opacity));
		assert.ok(opacity > 0.3 && opacity < 0.6, String(opacity));
		assert.deepEqual(B.errors, []);
	} finally {
		await B.close();
	}
});
