import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import {
	BASE_SETTINGS,
	DEFAULTS,
	NO_AB,
	NO_FX,
	PALETTES,
	RANGES,
	blendFor,
	fromQuery,
	luminance,
	measure,
	pointInGlyph,
	pointInMark,
	rasterCells,
	toQuery,
	toSvg
} from './bdMarkGeometry.ts';
import type { Settings } from './bdMarkGeometry.ts';

const key = (c: { x: number; y: number }) => `${c.x},${c.y}`;
const rowSet = (cells: { x: number; y: number }[], y: number) =>
	new Set(cells.filter((c) => c.y === y).map((c) => c.x));
const range = (a: number, b: number) => Array.from({ length: b - a + 1 }, (_, i) => a + i);
const same = (a: Iterable<number>, b: number[]) => {
	assert.deepEqual(
		[...a].sort((x, y) => x - y),
		[...b].sort((x, y) => x - y)
	);
};

test("defaults reproduce Arseni's screenshot proportions (square, 52%, weight 57%)", () => {
	assert.equal(DEFAULTS.overlap, 52);
	assert.equal(DEFAULTS.construction, 'square');
	assert.equal(DEFAULTS.weight, 57);
	assert.equal(PALETTES[0].fg, '#e8e4dc');
	assert.equal(PALETTES[0].bg, '#1b1c1b');
	const m = measure(DEFAULTS);
	// measured from the 1520px screenshot: mark 352x398, stem 58, bowl 255,
	// x-height 242 above a 156 ascender, letter offset 97.
	assert.ok(Math.abs(m.t / m.H - 58 / 398) < 0.003, 'stem thickness');
	assert.ok(Math.abs(m.BW / m.H - 255 / 398) < 0.003, 'bowl width');
	assert.ok(Math.abs(m.yt / m.H - 156 / 398) < 0.004, 'x-height top');
	assert.ok(Math.abs(m.offset / m.H - 97 / 398) < 0.003, 'letter offset');
	assert.ok(Math.abs(m.markW / m.H - 352 / 398) < 0.003, 'mark width');
	// the four middle bars have nearly equal gaps (40 / 41 / 40 px in the shot)
	const g1 = m.offset - m.t;
	const g2 = m.BW - m.offset - 2 * m.t;
	assert.ok(Math.abs(g1 - g2) < 0.01 * m.H, 'evenly spaced bars');
	// the three bands: ascender-only, bowl top/bottom bar, middle bars+counters
	assert.ok(m.yt > 0 && m.yt + m.t < m.base - m.t);
});

test('at 52% square the 20-row pixel pattern matches the screenshot: stems, blocks, bars, counters', () => {
	const r = rasterCells(DEFAULTS, 20);
	assert.equal(r.rows, 20);
	assert.equal(r.cols, 18);
	const cells = r.cells;
	// ascender rows: just the two 3-cell stems at the outer edges
	for (const y of range(0, 7)) same(rowSet(cells, y), [...range(0, 2), ...range(15, 17)]);
	// bowl top and bottom bars: 5-cell blocks on each outer side, middle cancels
	for (const y of [...range(8, 10), ...range(17, 19)])
		same(rowSet(cells, y), [...range(0, 4), ...range(13, 17)]);
	// middle: four 3-cell bars separated by three 2-cell counters (XOR bars)
	for (const y of range(11, 16))
		same(rowSet(cells, y), [...range(0, 2), ...range(5, 7), ...range(10, 12), ...range(15, 17)]);
	const { markW, markH } = r;
	const m = measure(DEFAULTS);
	assert.equal(pointInMark(DEFAULTS, m.t * 0.5, markH * 0.5), true);
	assert.equal(pointInMark(DEFAULTS, markW * 0.5, markH * 0.5), false);
	// every cell key unique
	assert.equal(new Set(cells.map(key)).size, cells.length);
});

test('the middle of the screenshot is four bars with empty counters', () => {
	const m = measure(DEFAULTS);
	const y = m.yt + m.t + (m.H - m.yt - 2 * m.t) * 0.5;
	const bStem = pointInMark(DEFAULTS, m.t * 0.5, y);
	const dStem = pointInMark(DEFAULTS, m.markW - m.t * 0.5, y);
	const mid = pointInMark(DEFAULTS, m.markW * 0.5, y);
	const leftGap = pointInMark(DEFAULTS, (m.t + m.offset) * 0.5, y);
	const leftWall = pointInMark(DEFAULTS, m.offset + m.t * 0.5, y);
	const counter = pointInMark(DEFAULTS, (m.offset + m.t + m.BW - m.t) * 0.5, y);
	assert.ok(bStem && dStem && leftWall && !mid, 'stems and walls filled');
	assert.ok(!leftGap && !counter, 'gaps and counters empty');
	// ascender: only the outer stems exist above the bowl
	const ya = m.yt * 0.5;
	assert.ok(pointInMark(DEFAULTS, m.t * 0.5, ya));
	assert.ok(pointInMark(DEFAULTS, m.markW - m.t * 0.5, ya));
	assert.ok(!pointInMark(DEFAULTS, m.offset + m.BW * 0.5, ya));
	// and both letters are actually the same b/d shapes before XOR
	assert.ok(pointInGlyph(DEFAULTS, 'b', m.t * 0.5, ya));
	assert.ok(!pointInGlyph(DEFAULTS, 'd', m.t * 0.5, ya));
});

test('union fills the overlap; outline is a thin boundary; xor cancels at 100% overlap', () => {
	const u = rasterCells({ ...DEFAULTS, combine: 'union' }, 20);
	const x = rasterCells(DEFAULTS, 20);
	assert.ok(u.cells.length > x.cells.length);
	assert.equal(
		pointInMark(
			{ ...DEFAULTS, combine: 'union' },
			0.5 * measure(DEFAULTS).markW,
			0.5 * measure(DEFAULTS).markH
		),
		true
	);
	const o = rasterCells({ ...DEFAULTS, combine: 'outline' }, 20);
	assert.ok(o.cells.length > 0 && o.cells.length < u.cells.length);
	// at 100% overlap the symmetric bowls coincide and cancel in xor; only the
	// two opposite ascender stems remain, union still draws the whole mark
	const canc = rasterCells({ ...DEFAULTS, overlap: 100, pixel: 0 }, 20);
	assert.equal(canc.cells.length, 48);
	assert.ok(canc.cells.every((c) => c.y < 8));
	const one = rasterCells({ ...DEFAULTS, overlap: 100, combine: 'union' }, 20);
	assert.ok(one.cells.length > canc.cells.length);
});

test('every construction renders and fills a real glyph; pixel grid sizes follow the mark', () => {
	for (const construction of ['geometric', 'square', 'sans', 'serif', 'mono'] as const) {
		const p = { ...DEFAULTS, construction };
		const svg = toSvg(p, { id: construction, height: 200 });
		assert.match(svg, /^<svg /, construction);
		const r = rasterCells(p, 20);
		assert.ok(r.cells.length > 20, `${construction} has ink`);
	}
	const p8 = rasterCells({ ...DEFAULTS, pixel: 8 });
	assert.equal(p8.rows, 8);
	assert.equal(p8.cols, Math.round((8 * measure(DEFAULTS).markW) / measure(DEFAULTS).H));
	assert.equal(p8.cells.length > 0, true);
	for (const pixel of [8, 12, 16, 20, 24, 32]) {
		const r = rasterCells({ ...DEFAULTS, pixel });
		assert.equal(r.rows, pixel);
		assert.ok(r.cols >= 2);
	}
	const svgPixel = toSvg({ ...DEFAULTS, pixel: 20 }, { id: 'px', height: 200 });
	assert.ok((svgPixel.match(/<rect /g) ?? []).length > 20);
});

test('chromatic aberration: three blended copies, auto blend follows the background, toggles drop channels', () => {
	assert.equal(luminance('#1b1c1b') < 0.5, true);
	assert.equal(blendFor('#1b1c1b', 'auto'), 'screen');
	assert.equal(blendFor('#f1ebdd', 'auto'), 'multiply');
	assert.equal(blendFor('#1b1c1b', 'multiply'), 'multiply');
	assert.equal(blendFor('#f1ebdd', 'screen'), 'screen');

	const dark = toSvg(DEFAULTS, {
		ab: { ...NO_AB, on: true },
		fg: '#e8e4dc',
		bg: '#1b1c1b',
		id: 'ab',
		height: 256
	});
	assert.equal((dark.match(/mix-blend-mode:screen/g) ?? []).length, 3);
	assert.match(dark, /fill="#ff0000"/);
	assert.match(dark, /fill="#00ff00"/);
	assert.match(dark, /fill="#0000ff"/);
	assert.ok(dark.includes('transform="translate('), 'linear split shifts channels');

	const light = toSvg(DEFAULTS, {
		ab: { ...NO_AB, on: true, blend: 'auto' },
		fg: '#1b1a17',
		bg: '#f1ebdd',
		id: 'abl',
		height: 256
	});
	assert.equal((light.match(/mix-blend-mode:multiply/g) ?? []).length, 3);

	const two = toSvg(DEFAULTS, {
		ab: { ...NO_AB, on: true, useG: false },
		id: 'ab2',
		height: 256
	});
	assert.equal((two.match(/mix-blend-mode:/g) ?? []).length, 2);
	assert.ok(!two.includes('#00ff00'));

	const radial = toSvg(DEFAULTS, {
		ab: { ...NO_AB, on: true, split: 'radial', distance: 12 },
		id: 'abr',
		height: 256
	});
	assert.ok(radial.includes('scale('), 'radial split scales channels');

	// aberration off: no blend mode, plain fg fill
	const plain = toSvg(DEFAULTS, { id: 'plain', height: 256, fg: '#e8e4dc' });
	assert.ok(!plain.includes('mix-blend-mode'));
	assert.match(plain, /fill="#e8e4dc"/);
});

test('effects are off by default and each produces the expected SVG layer', () => {
	const plain = toSvg(DEFAULTS, { id: 'fx0', height: 256 });
	assert.ok(!plain.includes('feTurbulence'));
	assert.ok(!plain.includes('<pattern'));
	assert.ok(!plain.includes('feGaussianBlur'));
	assert.ok(!plain.includes('<clipPath'));

	const grain = toSvg(DEFAULTS, { fx: { ...NO_FX, grain: 0.5 }, id: 'g', height: 256 });
	assert.ok(grain.includes('feTurbulence'));
	const scan = toSvg(DEFAULTS, { fx: { ...NO_FX, scan: 0.5 }, id: 's', height: 256 });
	assert.ok(scan.includes('<pattern'));
	const glow = toSvg(DEFAULTS, { fx: { ...NO_FX, glow: 0.5 }, id: 'gl', height: 256 });
	assert.ok(glow.includes('feGaussianBlur') && glow.includes('feMerge'));
	const blur = toSvg(DEFAULTS, { fx: { ...NO_FX, blur: 0.5 }, id: 'bl', height: 256 });
	assert.ok(blur.includes('feGaussianBlur'));
	const jitter = toSvg(DEFAULTS, { fx: { ...NO_FX, jitter: 0.5 }, id: 'j', height: 256 });
	assert.equal((jitter.match(/<clipPath/g) ?? []).length, 8);
});

test('a stage aspect widens the fit canvas so effects cover the whole frame', () => {
	const stage = toSvg(DEFAULTS, { id: 'stage', height: 440, aspect: 1.65 });
	const m = /viewBox="0 0 (\d+) (\d+)"/.exec(stage)!;
	assert.ok(Math.abs(+m[1] / +m[2] - 1.65) < 0.01);
	const fx = toSvg(DEFAULTS, {
		id: 'stagefx',
		height: 440,
		aspect: 1.65,
		fx: { ...NO_FX, grain: 0.4, scan: 0.4 }
	});
	const w = /viewBox="0 0 (\d+) (\d+)"/.exec(fx)!;
	assert.ok(
		fx.includes(`width="${w[1]}" height="${w[2]}">`),
		'grain and scanline textures cover the full stage width'
	);
});

test('frames and shapes: fit, square, wide banner and circle avatar all render', () => {
	for (const opts of [
		{ frame: 'fit' as const },
		{ frame: 'square' as const },
		{ frame: 'square' as const, shape: 'circle' as const },
		{ frame: 'wide' as const }
	]) {
		const svg = toSvg(DEFAULTS, { ...opts, id: `fr${opts.frame}${opts.shape ?? ''}`, height: 64 });
		assert.match(svg, /^<svg /);
		assert.match(svg, /viewBox="0 0 \d+ \d+"/);
	}
	const square = toSvg(DEFAULTS, { frame: 'square', id: 'sq', height: 512 });
	const m = /viewBox="0 0 (\d+) (\d+)"/.exec(square)!;
	assert.equal(m[1], m[2]);
});

test('settings survive the URL round trip; defaults give an empty query', () => {
	assert.equal(toQuery(BASE_SETTINGS, BASE_SETTINGS), '');
	const s: Settings = {
		p: {
			...DEFAULTS,
			overlap: 71,
			construction: 'serif',
			weight: 80,
			xh: 0.55,
			asc: 0.45,
			bowl: 0.7,
			corner: 0.3,
			pixel: 16,
			combine: 'union'
		},
		ab: {
			on: true,
			distance: 12,
			angle: 45,
			r: '#ff2200',
			g: '#00ff44',
			b: '#0000ff',
			useR: true,
			useG: false,
			useB: true,
			split: 'radial',
			blend: 'multiply'
		},
		fx: { grain: 0.4, scan: 0.2, glow: 0.1, jitter: 0.3, blur: 0.25 },
		fg: '#112233',
		bg: '#f0ead8'
	};
	const back = fromQuery(new URLSearchParams(toQuery(s, BASE_SETTINGS)), BASE_SETTINGS);
	assert.deepEqual(back, s);
});

test('ranges cover the six form sliders and palette list starts with the screenshot colours', () => {
	assert.deepEqual(
		RANGES.map((r) => r.key),
		['overlap', 'weight', 'xh', 'asc', 'bowl', 'corner']
	);
	assert.ok(PALETTES.length >= 4);
});

test('the settled final mark source SVGs stay in step with the bench code', () => {
	const url =
		'https://brnrd.dev/bd-bench?overlap=46&construction=sans&weight=45&xh=0.8&asc=0.44&bowl=0.62&corner=0.61&ca=1&cd=15.5&cang=117&cr=4a6cf0&cg=ed719e&cb=ffaa00&scan=0.08&blur=0.08&fg=f5f5f5&bg=fffdf5';
	const s = fromQuery(new URL(url).searchParams, structuredClone(BASE_SETTINGS));
	const read = (name: string) =>
		readFileSync(
			fileURLToPath(new URL(`../../../../media/brand/bd/${name}`, import.meta.url)),
			'utf8'
		);
	const base = {
		ab: s.ab,
		fx: s.fx,
		fg: s.fg,
		bg: s.bg,
		height: 512,
		frame: 'fit' as const,
		id: 'bd'
	};
	assert.equal(read('bd-mark.svg'), toSvg(s.p, base));
	assert.equal(read('bd-mark-dark.svg'), toSvg(s.p, { ...base, bg: '#0c0906', fg: '#f5f5f5' }));
	assert.equal(
		read('bd-mark-flat.svg'),
		toSvg(s.p, {
			ab: { ...s.ab, on: false },
			fx: { ...NO_FX },
			fg: '#000000',
			bg: '#000000',
			height: 512,
			frame: 'fit',
			id: 'bd',
			background: false
		})
	);
});
