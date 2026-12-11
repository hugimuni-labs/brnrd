import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
	bayer,
	band,
	tile,
	N,
	TEXTURE,
	GLINT_A,
	GLINT_B,
	LINE,
	LINE_GLINT_A,
	LINE_GLINT_B
} from './dither.ts';

test('bayer is the ordered-dither matrix: 4×4 by hand, 8×8 a permutation of 0…63', () => {
	assert.deepEqual(bayer(4), [
		[0, 8, 2, 10],
		[12, 4, 14, 6],
		[3, 11, 1, 9],
		[15, 7, 13, 5]
	]);
	const flat = bayer(8).flat();
	assert.deepEqual(
		[...flat].sort((a, b) => a - b),
		Array.from({ length: 64 }, (_, i) => i)
	);
});

test('a band is spread out: no two lit cells of the texture touch side by side', () => {
	const lit = new Set(band(N, ...TEXTURE).map(([x, y]) => `${x},${y}`));
	assert.equal(lit.size, 16);
	for (const cell of lit) {
		const [x, y] = cell.split(',').map(Number);
		assert.ok(!lit.has(`${(x + 1) % N},${y}`) && !lit.has(`${x},${(y + 1) % N}`), cell);
	}
});

test('the glints never land on the texture, nor on each other', () => {
	for (const bands of [
		[TEXTURE, GLINT_A, GLINT_B],
		[LINE, LINE_GLINT_A, LINE_GLINT_B]
	]) {
		const seen = new Set<string>();
		for (const b of bands)
			for (const [x, y] of band(N, ...b)) {
				const key = `${x},${y}`;
				assert.ok(!seen.has(key), key);
				seen.add(key);
			}
	}
});

test('a line texture is a checkerboard, so a 2 px stroke is lit in every row and column', () => {
	for (const [x, y] of band(N, ...LINE)) assert.equal((x + y) % 2, 0);
});

test('a tile is a css url of an svg with one rect per lit cell', () => {
	const css = tile(N, ...GLINT_A);
	assert.match(css, /^url\("data:image\/svg\+xml,/);
	const svg = decodeURIComponent(css.slice(4 + 1 + 'data:image/svg+xml,'.length, -2));
	assert.equal(svg.match(/<rect /g)?.length, 4);
	assert.match(svg, /fill="#d9a441"/);
});
