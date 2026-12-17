// The bd mark: the letters b and d mirrored, slid into each other and XOR-ed
// (even-odd), so where the two fills overlap they cancel into a checker of
// stems, bowls and counters. Pure functions, no DOM, so a page, an export or a
// test can all call the same geometry.
//
// Defaults reproduce Arseni's screenshot (2026-12-16 23:19Z): overlap 52%,
// square construction, weight 57%, off-white #e8e4dc on near-black #1b1c1b.
// At those values the mark is:
//   two outer stems (t = 0.1457 H), x-height 0.61 H, bowl width 0.64 H,
//   letters offset by 0.2438 H, and the four middle bars are evenly spaced.
// The same shape can be rasterised onto an N-row pixel grid like the brnrd
// wordmark. Settings ride in the URL; only values differing from DEFAULTS are
// written.

export type Construction = 'geometric' | 'square' | 'sans' | 'serif' | 'mono';
export type Combine = 'xor' | 'union' | 'outline';
export type SplitMode = 'linear' | 'radial';
export type BlendMode = 'auto' | 'screen' | 'multiply';

export interface Params {
	overlap: number; // 0 separated .. 100 superimposed (coincident fills cancel in xor)
	construction: Construction;
	weight: number; // 0..100, stroke thickness
	xh: number; // x-height, fraction of normalised height
	asc: number; // ascender above the x-height, fraction of normalised height
	bowl: number; // bowl outer width, fraction of total height
	corner: number; // extra corner rounding, 0..1
	pixel: number; // 0 = vector, else grid height in cells
	combine: Combine;
}

export const DEFAULTS: Params = {
	overlap: 52,
	construction: 'square',
	weight: 57,
	xh: 0.61,
	asc: 0.39,
	bowl: 0.64,
	corner: 0,
	pixel: 0,
	combine: 'xor'
};

export const CONSTRUCTIONS: Construction[] = ['geometric', 'square', 'sans', 'serif', 'mono'];
export const COMBINES: Combine[] = ['xor', 'union', 'outline'];
export const PIXEL_OPTIONS = [0, 8, 12, 16, 20, 24, 32];

export interface Range {
	key: 'overlap' | 'weight' | 'xh' | 'asc' | 'bowl' | 'corner';
	label: string;
	min: number;
	max: number;
	step: number;
}

export const RANGES: Range[] = [
	{ key: 'overlap', label: 'overlap %', min: 0, max: 100, step: 1 },
	{ key: 'weight', label: 'weight %', min: 5, max: 100, step: 1 },
	{ key: 'xh', label: 'x-height', min: 0.3, max: 0.8, step: 0.01 },
	{ key: 'asc', label: 'ascender', min: 0.1, max: 0.7, step: 0.01 },
	{ key: 'bowl', label: 'bowl width', min: 0.35, max: 0.85, step: 0.01 },
	{ key: 'corner', label: 'corner radius', min: 0, max: 1, step: 0.01 }
];

export interface Aberration {
	on: boolean;
	distance: number; // px at a 512 px output height (scales with output)
	angle: number; // degrees
	r: string;
	g: string;
	b: string;
	useR: boolean;
	useG: boolean;
	useB: boolean;
	split: SplitMode;
	blend: BlendMode;
}

export const NO_AB: Aberration = {
	on: false,
	distance: 6,
	angle: 0,
	r: '#ff0000',
	g: '#00ff00',
	b: '#0000ff',
	useR: true,
	useG: true,
	useB: true,
	split: 'linear',
	blend: 'auto'
};

// every effect amount is 0..1, off at 0
export interface Fx {
	grain: number;
	scan: number;
	glow: number;
	jitter: number;
	blur: number;
}

export const NO_FX: Fx = { grain: 0, scan: 0, glow: 0, jitter: 0, blur: 0 };
export const FX_KEYS: (keyof Fx)[] = ['grain', 'scan', 'glow', 'jitter', 'blur'];

export interface Palette {
	name: string;
	fg: string;
	bg: string;
}

export const PALETTES: Palette[] = [
	{ name: 'form study', fg: '#e8e4dc', bg: '#1b1c1b' },
	{ name: 'ink on paper', fg: '#1b1a17', bg: '#f1ebdd' },
	{ name: 'amber on near-black', fg: '#ffb000', bg: '#0d0b07' },
	{ name: 'blue on dark', fg: '#bfe0ff', bg: '#060a14' },
	{ name: 'mono', fg: '#f5f5f5', bg: '#000000' },
	{ name: 'orange on cream', fg: '#e04a12', bg: '#fff4e8' }
];

export interface Settings {
	p: Params;
	ab: Aberration;
	fx: Fx;
	fg: string;
	bg: string;
}

export const BASE_SETTINGS: Settings = {
	p: { ...DEFAULTS },
	ab: { ...NO_AB },
	fx: { ...NO_FX },
	fg: PALETTES[0].fg,
	bg: PALETTES[0].bg
};

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

/** Normalise a param set so every value is in range and valid. */
export function fit(p: Params): Params {
	return {
		overlap: clamp(Number.isFinite(p.overlap) ? p.overlap : DEFAULTS.overlap, 0, 100),
		construction: CONSTRUCTIONS.includes(p.construction) ? p.construction : DEFAULTS.construction,
		weight: clamp(Number.isFinite(p.weight) ? p.weight : DEFAULTS.weight, 5, 100),
		xh: clamp(Number.isFinite(p.xh) ? p.xh : DEFAULTS.xh, 0.3, 0.8),
		asc: clamp(Number.isFinite(p.asc) ? p.asc : DEFAULTS.asc, 0.1, 0.7),
		bowl: clamp(Number.isFinite(p.bowl) ? p.bowl : DEFAULTS.bowl, 0.35, 0.85),
		corner: clamp(Number.isFinite(p.corner) ? p.corner : DEFAULTS.corner, 0, 1),
		pixel:
			Number.isFinite(p.pixel) && p.pixel >= 4
				? Math.round(clamp(p.pixel, 4, 48))
				: p.pixel === 0
					? 0
					: DEFAULTS.pixel,
		combine: COMBINES.includes(p.combine) ? p.combine : DEFAULTS.combine
	};
}

export function fitAb(ab: Aberration): Aberration {
	const validHex = (v: string) => (/^#[0-9a-f]{6}$/i.test(v) ? v : '#000000');
	return {
		on: !!ab.on,
		distance: clamp(Number.isFinite(ab.distance) ? ab.distance : NO_AB.distance, 0, 40),
		angle: clamp(Number.isFinite(ab.angle) ? ab.angle : NO_AB.angle, 0, 360),
		r: validHex(ab.r),
		g: validHex(ab.g),
		b: validHex(ab.b),
		useR: !!ab.useR,
		useG: !!ab.useG,
		useB: !!ab.useB,
		split: ab.split === 'radial' ? 'radial' : 'linear',
		blend: ab.blend === 'screen' || ab.blend === 'multiply' ? ab.blend : 'auto'
	};
}

export function fitFx(fx: Fx): Fx {
	const amt = (v: number) => clamp(Number.isFinite(v) ? v : 0, 0, 1);
	return {
		grain: amt(fx.grain),
		scan: amt(fx.scan),
		glow: amt(fx.glow),
		jitter: amt(fx.jitter),
		blur: amt(fx.blur)
	};
}

export interface Measure {
	H: number; // total height (asc + xh)
	BW: number; // bowl outer width
	t: number; // stroke thickness
	yt: number; // x-height top (from ascender top)
	base: number; // baseline (equals H)
	offset: number; // how far d's box is shifted right from b's box
	markW: number; // total mark width = BW + offset
	markH: number; // equals H
}

/**
 * The mark's measurements in normalised units. At DEFAULTS:
 * H=1, t=0.1457, BW=0.64, yt=0.39, offset=0.2438, markW=0.8838.
 * Overlap 0 is separated (gap 0.093 H); overlap 100 has the boxes coincident
 * (in XOR the identical mirror shapes cancel). The curve is slightly convex so
 * 52% lands on the evenly spaced four-bar checker in Arseni's screenshot.
 */
export function measure(params: Params): Measure {
	const p = fit(params);
	const H = p.asc + p.xh;
	const t = (0.02 + 0.2205 * (p.weight / 100)) * H;
	const BW = p.bowl * H;
	const offset = (BW + 0.093 * H) * Math.pow(1 - p.overlap / 100, 1.5);
	return { H, BW, t, yt: p.asc, base: H, offset, markW: BW + offset, markH: H };
}

export type Shape =
	| { kind: 'rect'; x: number; y: number; w: number; h: number; r: number }
	| { kind: 'ellipse'; cx: number; cy: number; rx: number; ry: number };

export interface GlyphShapes {
	solids: Shape[];
	outer: Shape | null;
	hole: Shape | null;
}

function rect(x: number, y: number, w: number, h: number, r = 0): Shape {
	const rr = w > 0 && h > 0 ? clamp(r, 0, Math.min(w, h) / 2) : 0;
	return { kind: 'rect', x, y, w, h, r: rr };
}

function ellipse(cx: number, cy: number, rx: number, ry: number): Shape {
	return { kind: 'ellipse', cx, cy, rx, ry };
}

function mirrorShape(s: Shape, bw: number): Shape {
	if (s.kind === 'rect') return { ...s, x: bw - s.x - s.w };
	return { ...s, cx: bw - s.cx };
}

function moveShape(s: Shape, dx: number): Shape {
	if (s.kind === 'rect') return { ...s, x: s.x + dx };
	return { ...s, cx: s.cx + dx };
}

/** The b glyph in its own box (0..BW, 0..H), then mirrored + shifted for d. */
export function letterShapes(params: Params, which: 'b' | 'd'): GlyphShapes {
	const p = fit(params);
	const m = measure(p);
	const { BW, t, yt, base, H } = m;
	const xh = base - yt;
	const minDim = Math.min(BW, xh);
	const corner = p.corner;
	let solids: Shape[];
	let outer: Shape | null;
	let hole: Shape | null;

	if (p.construction === 'square') {
		solids = [rect(0, 0, t, H, 0)];
		const rOut = corner * 0.5 * minDim;
		outer = rect(0, yt, BW, xh, rOut);
		const hw = BW - 2 * t;
		const hh = xh - 2 * t;
		hole = hw > 0.002 && hh > 0.002 ? rect(t, yt + t, hw, hh, Math.max(0, rOut - t * 0.5)) : null;
	} else if (p.construction === 'geometric') {
		solids = [rect(0, 0, t, H, 0)];
		outer = ellipse(BW / 2, yt + xh / 2, BW / 2, xh / 2);
		const rx = BW / 2 - t;
		const ry = xh / 2 - t;
		hole = rx > 0.002 && ry > 0.002 ? ellipse(BW / 2, yt + xh / 2, rx, ry) : null;
	} else if (p.construction === 'sans') {
		solids = [rect(0, 0, t, H, t * 0.08)];
		const rOut = (0.18 + 0.34 * corner) * minDim;
		outer = rect(0, yt, BW, xh, rOut);
		const hw = BW - 2 * t;
		const hh = xh - 2 * t;
		hole =
			hw > 0.002 && hh > 0.002 ? rect(t, yt + t, hw, hh, Math.max(0.005, rOut - t * 0.55)) : null;
	} else if (p.construction === 'serif') {
		const sx = 0.055 * H;
		const slab = 0.038 * H;
		const serifW = Math.min(BW, sx + t + 0.05 * H);
		solids = [
			rect(sx, 0, t, H, 0),
			rect(0, 0, serifW, slab, slab * 0.2),
			rect(0, H - slab, serifW, slab, slab * 0.2)
		];
		const bw = BW - sx;
		const rOut = (0.2 + 0.22 * corner) * Math.min(bw, xh);
		outer = rect(sx, yt, bw, xh, rOut);
		const hw = bw - 2 * t;
		const hh = xh - 2 * t;
		hole =
			hw > 0.002 && hh > 0.002 ? rect(sx + t, yt + t, hw, hh, Math.max(0, rOut - t * 0.45)) : null;
	} else {
		// mono: slab serifs, squarer bowl
		const sx = 0.025 * H;
		const slab = 0.026 * H;
		const serifW = Math.min(BW, sx + t + 0.035 * H);
		solids = [
			rect(sx, 0, t, H, 0),
			rect(0, 0, serifW, slab, 0),
			rect(0, H - slab, serifW, slab, 0)
		];
		const bw = BW - sx;
		const rOut = (0.05 + 0.3 * corner) * Math.min(bw, xh);
		outer = rect(sx, yt, bw, xh, rOut);
		const hw = bw - 2 * t;
		const hh = xh - 2 * t;
		hole =
			hw > 0.002 && hh > 0.002 ? rect(sx + t, yt + t, hw, hh, Math.max(0, rOut - t * 0.4)) : null;
	}

	if (which === 'd') {
		solids = solids.map((s) => moveShape(mirrorShape(s, BW), m.offset));
		outer = outer ? moveShape(mirrorShape(outer, BW), m.offset) : null;
		hole = hole ? moveShape(mirrorShape(hole, BW), m.offset) : null;
	}
	return { solids, outer, hole };
}

export function pointInShape(s: Shape, x: number, y: number): boolean {
	if (s.kind === 'ellipse') {
		if (s.rx <= 0 || s.ry <= 0) return false;
		const dx = (x - s.cx) / s.rx;
		const dy = (y - s.cy) / s.ry;
		return dx * dx + dy * dy <= 1;
	}
	if (s.w <= 0 || s.h <= 0) return false;
	if (x < s.x || x > s.x + s.w || y < s.y || y > s.y + s.h) return false;
	if (s.r <= 0) return true;
	const r = s.r;
	const cx = clamp(x, s.x + r, s.x + s.w - r);
	const cy = clamp(y, s.y + r, s.y + s.h - r);
	const dx = x - cx;
	const dy = y - cy;
	return dx * dx + dy * dy <= r * r + 1e-12;
}

export function pointInGlyph(params: Params, which: 'b' | 'd', x: number, y: number): boolean {
	const g = letterShapes(params, which);
	for (const s of g.solids) if (pointInShape(s, x, y)) return true;
	if (g.outer && pointInShape(g.outer, x, y)) return !(g.hole && pointInShape(g.hole, x, y));
	return false;
}

/** True where the mark has ink (xor or union; outline samples the xor fill). */
export function pointInMark(params: Params, x: number, y: number): boolean {
	const p = fit(params);
	const inB = pointInGlyph(p, 'b', x, y);
	const inD = pointInGlyph(p, 'd', x, y);
	return p.combine === 'union' ? inB || inD : inB !== inD;
}

export interface Cell {
	x: number;
	y: number;
}

export interface Raster {
	cols: number;
	rows: number;
	cells: Cell[];
	markW: number;
	markH: number;
}

/**
 * Sample the mark on a square-ish grid of `rows` cells high (pixel param when
 * given). XOR/union fill cells whose centre is in the mark; outline draws the
 * boundary cells of the union (any 4-neighbour empty or off-grid).
 */
export function rasterCells(params: Params, rowsOverride?: number): Raster {
	const p = fit(params);
	const m = measure(p);
	const rows = Math.max(2, Math.round(rowsOverride ?? (p.pixel > 0 ? p.pixel : 20)));
	const cols = Math.max(2, Math.round((rows * m.markW) / m.H));
	const cw = m.markW / cols;
	const ch = m.H / rows;
	const cells: Cell[] = [];
	if (p.combine === 'outline') {
		const on: boolean[][] = [];
		for (let y = 0; y < rows; y++) {
			const line: boolean[] = [];
			for (let x = 0; x < cols; x++)
				line.push(
					pointInGlyph(p, 'b', (x + 0.5) * cw, (y + 0.5) * ch) ||
						pointInGlyph(p, 'd', (x + 0.5) * cw, (y + 0.5) * ch)
				);
			on.push(line);
		}
		const at = (x: number, y: number) => x >= 0 && y >= 0 && x < cols && y < rows && on[y][x];
		for (let y = 0; y < rows; y++)
			for (let x = 0; x < cols; x++)
				if (on[y][x] && !(at(x - 1, y) && at(x + 1, y) && at(x, y - 1) && at(x, y + 1)))
					cells.push({ x, y });
		return { cols, rows, cells, markW: m.markW, markH: m.H };
	}
	for (let y = 0; y < rows; y++)
		for (let x = 0; x < cols; x++)
			if (pointInMark(p, (x + 0.5) * cw, (y + 0.5) * ch)) cells.push({ x, y });
	return { cols, rows, cells, markW: m.markW, markH: m.H };
}

// ---- colours / blend ----

export function luminance(color: string): number {
	const m = /^#([0-9a-f]{6})$/i.exec(color);
	if (!m) return 0;
	const n = parseInt(m[1], 16);
	const r = ((n >> 16) & 255) / 255;
	const g = ((n >> 8) & 255) / 255;
	const b = (n & 255) / 255;
	return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** Screen on dark backgrounds, multiply on light; an explicit mode overrides. */
export function blendFor(bg: string, mode: BlendMode): 'screen' | 'multiply' {
	if (mode === 'screen' || mode === 'multiply') return mode;
	return luminance(bg) < 0.5 ? 'screen' : 'multiply';
}

// ---- SVG rendering ----

export interface Render {
	ab?: Aberration;
	fx?: Fx;
	fg?: string;
	bg?: string;
	frame?: 'fit' | 'square' | 'wide';
	/** For 'fit': widen the canvas to at least this width/height ratio (a stage frame). */
	aspect?: number;
	shape?: 'rect' | 'circle';
	height?: number;
	id?: string;
	background?: boolean;
	guides?: boolean;
}

const n2 = (v: number) => (Math.round(v * 100) / 100).toString();

function roundRectPath(x: number, y: number, w: number, h: number, r: number): string {
	const rr = clamp(r, 0, Math.min(w, h) / 2);
	if (rr <= 0.01) return `M${n2(x)} ${n2(y)}H${n2(x + w)}V${n2(y + h)}H${n2(x)}Z`;
	return (
		`M${n2(x + rr)} ${n2(y)}H${n2(x + w - rr)}` +
		`A${n2(rr)} ${n2(rr)} 0 0 1 ${n2(x + w)} ${n2(y + rr)}` +
		`V${n2(y + h - rr)}` +
		`A${n2(rr)} ${n2(rr)} 0 0 1 ${n2(x + w - rr)} ${n2(y + h)}` +
		`H${n2(x + rr)}` +
		`A${n2(rr)} ${n2(rr)} 0 0 1 ${n2(x)} ${n2(y + h - rr)}` +
		`V${n2(y + rr)}` +
		`A${n2(rr)} ${n2(rr)} 0 0 1 ${n2(x + rr)} ${n2(y)}Z`
	);
}

function ellipsePath(cx: number, cy: number, rx: number, ry: number): string {
	return (
		`M${n2(cx - rx)} ${n2(cy)}` +
		`A${n2(rx)} ${n2(ry)} 0 1 0 ${n2(cx + rx)} ${n2(cy)}` +
		`A${n2(rx)} ${n2(ry)} 0 1 0 ${n2(cx - rx)} ${n2(cy)}Z`
	);
}

function shapePath(s: Shape): string {
	return s.kind === 'rect'
		? roundRectPath(s.x, s.y, s.w, s.h, s.r)
		: ellipsePath(s.cx, s.cy, s.rx, s.ry);
}

function scaleShape(s: Shape, ox: number, oy: number, u: number): Shape {
	if (s.kind === 'rect')
		return {
			kind: 'rect',
			x: (ox + s.x) * u,
			y: (oy + s.y) * u,
			w: s.w * u,
			h: s.h * u,
			r: s.r * u
		};
	return {
		kind: 'ellipse',
		cx: (ox + s.cx) * u,
		cy: (oy + s.cy) * u,
		rx: s.rx * u,
		ry: s.ry * u
	};
}

function shapeFill(s: Shape, color: string): string {
	if (s.kind === 'ellipse')
		return `<ellipse cx="${n2(s.cx)}" cy="${n2(s.cy)}" rx="${n2(s.rx)}" ry="${n2(s.ry)}" fill="${color}"/>`;
	const rx = s.r > 0.01 ? ` rx="${n2(s.r)}"` : '';
	return `<rect x="${n2(s.x)}" y="${n2(s.y)}" width="${n2(Math.max(0, s.w))}" height="${n2(Math.max(0, s.h))}"${rx} fill="${color}"/>`;
}

function shapeStroke(s: Shape, color: string, width: number): string {
	if (s.kind === 'ellipse')
		return `<ellipse cx="${n2(s.cx)}" cy="${n2(s.cy)}" rx="${n2(s.rx)}" ry="${n2(s.ry)}" fill="none" stroke="${color}" stroke-width="${n2(width)}"/>`;
	const rx = s.r > 0.01 ? ` rx="${n2(s.r)}"` : '';
	return `<rect x="${n2(s.x)}" y="${n2(s.y)}" width="${n2(Math.max(0, s.w))}" height="${n2(Math.max(0, s.h))}"${rx} fill="none" stroke="${color}" stroke-width="${n2(width)}"/>`;
}

function ringPathD(g: GlyphShapes): string {
	if (!g.outer) return '';
	return g.hole ? shapePath(g.outer) + shapePath(g.hole) : shapePath(g.outer);
}

function glyphFill(g: GlyphShapes, color: string): string {
	let out = g.solids.map((s) => shapeFill(s, color)).join('');
	if (g.outer) out += `<path d="${ringPathD(g)}" fill="${color}" fill-rule="evenodd"/>`;
	return out;
}

function glyphStroke(g: GlyphShapes, color: string, width: number): string {
	let out = g.solids.map((s) => shapeStroke(s, color, width)).join('');
	if (g.outer) out += shapeStroke(g.outer, color, width);
	if (g.hole) out += shapeStroke(g.hole, color, width);
	return out;
}

function hash(x: number, y: number): number {
	let h = (x * 374761393 + y * 668265263) | 0;
	h = Math.imul(h ^ (h >>> 13), 1274126177);
	return ((h ^ (h >>> 16)) >>> 0) / 4294967295;
}

export interface FilterIds {
	filter?: string;
	scan?: string;
	grain?: string;
	clip?: string;
	slices: string[];
}

/** Names of the defs a render uses, for tests and for stable ids. */
export function filterIds(id = 'bd'): FilterIds {
	return {
		filter: `${id}f`,
		scan: `${id}scan`,
		grain: `${id}grain`,
		clip: `${id}c`,
		slices: Array.from({ length: 8 }, (_, i) => `${id}j${i}`)
	};
}

export function toSvg(params: Params, r: Render = {}): string {
	const p = fit(params);
	const m = measure(p);
	const ab = fitAb(r.ab ?? NO_AB);
	const fx = fitFx(r.fx ?? NO_FX);
	const fg = r.fg ?? PALETTES[0].fg;
	const bg = r.bg ?? PALETTES[0].bg;
	const frame = r.frame ?? 'fit';
	const shape = r.shape ?? 'rect';
	const id = r.id ?? 'bd';

	// view box in mark units (where the mark height is H)
	let vw: number;
	let vh: number;
	if (frame === 'fit') {
		const pad = 0.16 * m.H;
		vw = m.markW + 2 * pad;
		vh = m.H + 2 * pad;
		if (r.aspect && r.aspect > 0) vw = Math.max(vw, vh * r.aspect);
	} else if (frame === 'square') {
		const side =
			shape === 'circle'
				? (2 * Math.hypot(m.markW / 2, m.H / 2)) / 0.82
				: Math.max(m.markW, m.H) / 0.62;
		vw = vh = side;
	} else {
		vh = m.H / 0.55;
		vw = 3 * vh;
	}

	const Hpx = Math.max(8, Math.round(r.height ?? 512));
	const u = Hpx / vh;
	const Wpx = Math.max(8, Math.round(vw * u));
	const ox = (vw - m.markW) / 2;
	const oy = (vh - m.H) / 2;

	const bRaw = letterShapes(p, 'b');
	const dRaw = letterShapes(p, 'd');
	const mapG = (g: GlyphShapes): GlyphShapes => ({
		solids: g.solids.map((s) => scaleShape(s, ox, oy, u)),
		outer: g.outer ? scaleShape(g.outer, ox, oy, u) : null,
		hole: g.hole ? scaleShape(g.hole, ox, oy, u) : null
	});
	const b = mapG(bRaw);
	const d = mapG(dRaw);

	const defs: string[] = [];
	const pixel = p.pixel > 0;
	const raster = pixel ? rasterCells(p) : null;

	const paint = (color: string): string => {
		if (raster) {
			// cells on the pixel grid, converted to output pixels
			const cw = (raster.markW / raster.cols) * u;
			const ch = (raster.markH / raster.rows) * u;
			const left = ox * u;
			const top = oy * u;
			const rects = raster.cells
				.map(
					(c) =>
						`<rect x="${n2(left + c.x * cw)}" y="${n2(top + c.y * ch)}" width="${n2(cw + 0.15)}" height="${n2(ch + 0.15)}" fill="${color}"/>`
				)
				.join('');
			return `<g shape-rendering="crispEdges">${rects}</g>`;
		}
		if (p.combine === 'outline') {
			const sw = Math.max(1, Hpx / 240);
			return glyphStroke(b, color, sw) + glyphStroke(d, color, sw);
		}
		if (p.combine === 'union')
			return `<rect width="${Wpx}" height="${Hpx}" fill="${color}" mask="url(#${id}u)"/>`;
		return (
			`<rect width="${Wpx}" height="${Hpx}" fill="${color}" mask="url(#${id}xa)"/>` +
			`<rect width="${Wpx}" height="${Hpx}" fill="${color}" mask="url(#${id}xb)"/>`
		);
	};

	// masks for vector xor / union
	if (!pixel && p.combine !== 'outline') {
		const maskHead = (mid: string) =>
			`<mask id="${mid}" maskUnits="userSpaceOnUse" x="0" y="0" width="${Wpx}" height="${Hpx}">`;
		if (p.combine === 'xor') {
			defs.push(
				`${maskHead(`${id}xa`)}${glyphFill(b, '#ffffff')}${glyphFill(d, '#000000')}</mask>`,
				`${maskHead(`${id}xb`)}${glyphFill(d, '#ffffff')}${glyphFill(b, '#000000')}</mask>`
			);
		} else {
			defs.push(`${maskHead(`${id}u`)}${glyphFill(b, '#ffffff')}${glyphFill(d, '#ffffff')}</mask>`);
		}
	}

	// mark layers: plain fg, or three channel copies with a blend mode
	let markContent: string;
	if (ab.on) {
		const blend = blendFor(bg, ab.blend);
		const shift = (ab.distance * Hpx) / 512;
		const rad = (ab.angle * Math.PI) / 180;
		const cx = Wpx / 2;
		const cy = Hpx / 2;
		const chans = [
			{ on: ab.useR, color: ab.r, factor: -1 },
			{ on: ab.useG, color: ab.g, factor: 0 },
			{ on: ab.useB, color: ab.b, factor: 1 }
		];
		markContent = chans
			.filter((c) => c.on)
			.map((c) => {
				let transform = '';
				if (ab.split === 'radial') {
					if (c.factor !== 0 && shift > 0) {
						const scale = 1 + (c.factor * shift) / (Math.min(Wpx, Hpx) * 0.5);
						transform = ` transform="translate(${n2(cx)} ${n2(cy)}) scale(${scale.toFixed(4)}) translate(${n2(-cx)} ${n2(-cy)})"`;
					}
				} else if (c.factor !== 0 && shift > 0) {
					const dx = c.factor * shift * Math.cos(rad);
					const dy = c.factor * shift * Math.sin(rad);
					transform = ` transform="translate(${n2(dx)} ${n2(dy)})"`;
				}
				return `<g style="mix-blend-mode:${blend}"${transform}>${paint(c.color)}</g>`;
			})
			.join('');
	} else {
		markContent = paint(fg);
	}

	// glitch slices
	if (fx.jitter > 0) {
		const slices = 8;
		const ids = filterIds(id).slices;
		let sliced = '';
		for (let i = 0; i < slices; i++) {
			const y0 = (Hpx * i) / slices;
			const y1 = (Hpx * (i + 1)) / slices;
			defs.push(
				`<clipPath id="${ids[i]}"><rect x="0" y="${n2(y0)}" width="${Wpx}" height="${n2(y1 - y0 + 0.4)}"/></clipPath>`
			);
			const h = hash(i, 17);
			const dx = h < 0.35 ? 0 : (hash(i, 31) * 2 - 1) * fx.jitter * Wpx * 0.06;
			sliced += `<g clip-path="url(#${ids[i]})"><g transform="translate(${n2(dx)} 0)">${markContent}</g></g>`;
		}
		markContent = sliced;
	}

	// glow / blur filter on the mark group
	if (fx.glow > 0 || fx.blur > 0) {
		const fid = filterIds(id).filter;
		const region = `filterUnits="userSpaceOnUse" x="${-0.2 * Wpx}" y="${-0.2 * Hpx}" width="${1.4 * Wpx}" height="${1.4 * Hpx}"`;
		let prims: string;
		if (fx.glow > 0) {
			const gsd = Math.max(0.3, fx.glow * Hpx * 0.045);
			const gla =
				`<feGaussianBlur in="SourceGraphic" stdDeviation="${n2(gsd)}" result="gl"/>` +
				`<feComponentTransfer in="gl" result="gla"><feFuncA type="linear" slope="${n2(0.65 + 0.35 * fx.glow)}"/></feComponentTransfer>`;
			if (fx.blur > 0) {
				const bsd = Math.max(0.2, fx.blur * Hpx * 0.035);
				prims =
					`<feGaussianBlur in="SourceGraphic" stdDeviation="${n2(bsd)}" result="bb"/>` +
					gla +
					`<feMerge><feMergeNode in="bb"/><feMergeNode in="gla"/></feMerge>`;
			} else {
				prims = gla + `<feMerge><feMergeNode/><feMergeNode in="gla"/></feMerge>`;
			}
		} else {
			const bsd = Math.max(0.2, fx.blur * Hpx * 0.035);
			prims = `<feGaussianBlur stdDeviation="${n2(bsd)}"/>`;
		}
		defs.push(`<filter id="${fid}" ${region}>${prims}</filter>`);
		markContent = `<g filter="url(#${fid})">${markContent}</g>`;
	}

	// scanlines + grain overlays
	let overlays = '';
	if (fx.scan > 0) {
		const sid = filterIds(id).scan;
		const per = Math.max(2, Hpx / 120);
		const lineH = Math.max(1, per * 0.42);
		defs.push(
			`<pattern id="${sid}" width="${Wpx}" height="${n2(per)}" patternUnits="userSpaceOnUse"><rect width="${Wpx}" height="${n2(lineH)}" fill="#000" fill-opacity="${n2(0.5 * fx.scan)}"/></pattern>`
		);
		overlays += `<rect width="${Wpx}" height="${Hpx}" fill="url(#${sid})"/>`;
	}
	if (fx.grain > 0) {
		const gid = filterIds(id).grain;
		defs.push(
			`<filter id="${gid}" filterUnits="userSpaceOnUse" x="0" y="0" width="${Wpx}" height="${Hpx}"><feTurbulence type="fractalNoise" baseFrequency="0.8" numOctaves="2" seed="11"/><feColorMatrix values="0 0 0 0 0.5  0 0 0 0 0.5  0 0 0 0 0.5  0 0 0 ${n2(0.55 * fx.grain)} 0"/></filter>`
		);
		overlays += `<rect width="${Wpx}" height="${Hpx}" filter="url(#${gid})"/>`;
	}

	// guides under the mark (the form-study stage)
	let guides = '';
	if (r.guides) {
		const gw = Math.max(1, Hpx / 700);
		const dash = `${n2(Math.max(2, Hpx * 0.006))} ${n2(Math.max(4, Hpx * 0.014))}`;
		const mx = ox * u;
		const my = oy * u;
		const mw = m.markW * u;
		const mh = m.H * u;
		guides =
			`<g stroke="${fg}" stroke-opacity="0.22" stroke-width="${n2(gw)}" stroke-dasharray="${dash}" fill="none">` +
			`<line x1="0" y1="${n2(my)}" x2="${Wpx}" y2="${n2(my)}"/>` +
			`<line x1="0" y1="${n2(my + mh)}" x2="${Wpx}" y2="${n2(my + mh)}"/>` +
			`<line x1="${n2(mx + mw / 2)}" y1="0" x2="${n2(mx + mw / 2)}" y2="${Hpx}"/>` +
			`</g>`;
	}

	const bgRect =
		r.background === false
			? ''
			: shape === 'circle'
				? `<circle cx="${Wpx / 2}" cy="${Hpx / 2}" r="${Math.min(Wpx, Hpx) / 2}" fill="${bg}"/>`
				: `<rect width="${Wpx}" height="${Hpx}" fill="${bg}"/>`;
	let body = bgRect + guides + markContent + overlays;
	if (shape === 'circle') {
		const cid = filterIds(id).clip;
		defs.push(
			`<clipPath id="${cid}"><circle cx="${Wpx / 2}" cy="${Hpx / 2}" r="${Math.min(Wpx, Hpx) / 2}"/></clipPath>`
		);
		body = `<g clip-path="url(#${cid})">${body}</g>`;
	}

	return (
		`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${Wpx} ${Hpx}" width="${Wpx}" height="${Hpx}" style="width:${Wpx}px;height:${Hpx}px;max-width:none;display:block" shape-rendering="geometricPrecision">` +
		(defs.length ? `<defs>${defs.join('')}</defs>` : '') +
		body +
		`</svg>`
	);
}

// ---- URL encoding: only what differs from the base ----

export function toQuery(s: Settings, base: Settings): string {
	const q = new URLSearchParams();
	for (const k of Object.keys(DEFAULTS) as (keyof Params)[]) {
		if (s.p[k] !== base.p[k]) q.set(k, String(s.p[k]));
	}
	const ab = s.ab;
	const bab = base.ab;
	if (ab.on !== bab.on) q.set('ca', ab.on ? '1' : '0');
	if (ab.distance !== bab.distance) q.set('cd', String(ab.distance));
	if (ab.angle !== bab.angle) q.set('cang', String(ab.angle));
	for (const k of ['r', 'g', 'b'] as const)
		if (ab[k] !== bab[k]) q.set(`c${k}`, ab[k].replace('#', ''));
	for (const k of ['useR', 'useG', 'useB'] as const)
		if (ab[k] !== bab[k]) q.set(k, ab[k] ? '1' : '0');
	if (ab.split !== bab.split) q.set('split', ab.split);
	if (ab.blend !== bab.blend) q.set('blend', ab.blend);
	for (const k of FX_KEYS) if (s.fx[k] !== base.fx[k]) q.set(k, String(s.fx[k]));
	for (const k of ['fg', 'bg'] as const) if (s[k] !== base[k]) q.set(k, s[k].replace('#', ''));
	return q.toString();
}

export function fromQuery(q: URLSearchParams, base: Settings): Settings {
	const s: Settings = {
		p: { ...base.p },
		ab: { ...base.ab },
		fx: { ...base.fx },
		fg: base.fg,
		bg: base.bg
	};
	for (const k of Object.keys(DEFAULTS) as (keyof Params)[]) {
		const raw = q.get(k);
		if (raw === null) continue;
		if (k === 'construction' || k === 'combine') {
			if ((k === 'construction' ? CONSTRUCTIONS : COMBINES).includes(raw as never))
				(s.p[k] as string) = raw;
		} else {
			const v = Number(raw);
			if (Number.isFinite(v)) (s.p[k] as number) = v;
		}
	}
	const flag = (k: string) => q.get(k) === '1' || q.get(k) === 'true';
	if (q.has('ca')) s.ab.on = flag('ca');
	const num = (k: string) => {
		const v = Number(q.get(k));
		return q.has(k) && Number.isFinite(v) ? v : undefined;
	};
	const cd = num('cd');
	if (cd !== undefined) s.ab.distance = cd;
	const cang = num('cang');
	if (cang !== undefined) s.ab.angle = cang;
	for (const k of ['r', 'g', 'b'] as const) {
		const v = q.get(`c${k}`);
		if (v && /^[0-9a-f]{6}$/i.test(v)) s.ab[k] = `#${v}`;
	}
	for (const k of ['useR', 'useG', 'useB'] as const) if (q.has(k)) s.ab[k] = flag(k);
	const split = q.get('split');
	if (split === 'linear' || split === 'radial') s.ab.split = split;
	const blend = q.get('blend');
	if (blend === 'auto' || blend === 'screen' || blend === 'multiply') s.ab.blend = blend;
	for (const k of FX_KEYS) {
		const v = num(k);
		if (v !== undefined) s.fx[k] = v;
	}
	for (const k of ['fg', 'bg'] as const) {
		const v = q.get(k);
		if (v && /^[0-9a-f]{6}$/i.test(v)) s[k] = `#${v}`;
	}
	return {
		p: fit(s.p),
		ab: fitAb(s.ab),
		fx: fitFx(s.fx),
		fg: s.fg,
		bg: s.bg
	};
}
