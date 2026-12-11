// The wish's glitter in his conversation (wish-glow): a 1-bit ordered dither in the board's amber. One 8×8 Bayer
// matrix, cut into bands of thresholds: the low band is the still texture, two higher bands are the glints, so no
// glint ever lands on a lit pixel and the three never pile into a blot. Drawn as 1 px cells; nothing here runs per
// frame, the shimmer is a CSS opacity animation on the glint layers.

export const AMBER = '#d9a441'; // the board's --amber; a data URL cannot read a custom property

// the ordered-dither matrix of side n (a power of two), values 0 … n²-1
export function bayer(n: number): number[][] {
	if (n <= 1) return [[0]];
	const half = bayer(n / 2);
	const size = half.length;
	return Array.from({ length: n }, (_, y) =>
		Array.from({ length: n }, (_, x) => {
			const v = half[y % size][x % size] * 4;
			const quadrant = [0, 2, 3, 1][(y < size ? 0 : 2) + (x < size ? 0 : 1)];
			return v + quadrant;
		})
	);
}

export type Cell = [x: number, y: number];

// the cells whose threshold falls in [from, to): a band of the matrix
export function band(n: number, from: number, to: number): Cell[] {
	const out: Cell[] = [];
	bayer(n).forEach((row, y) =>
		row.forEach((v, x) => {
			if (v >= from && v < to) out.push([x, y]);
		})
	);
	return out;
}

// one tile of a band as svg rects, for an inline <pattern> or a data URL
export function rects(cells: Cell[], colour = AMBER): string {
	return cells
		.map(([x, y]) => `<rect x="${x}" y="${y}" width="1" height="1" fill="${colour}"/>`)
		.join('');
}

// a band as a repeating css background: url("data:image/svg+xml,…")
export function tile(n: number, from: number, to: number, colour = AMBER): string {
	const svg =
		`<svg xmlns="http://www.w3.org/2000/svg" width="${n}" height="${n}" shape-rendering="crispEdges">` +
		rects(band(n, from, to), colour) +
		'</svg>';
	return `url("data:image/svg+xml,${encodeURIComponent(svg)}")`;
}

// the bands the wish uses, out of 64: the texture is a quarter of the cells, each glint a sixteenth on top of it
export const N = 8;
export const TEXTURE: [number, number] = [0, 16];
export const GLINT_A: [number, number] = [16, 20];
export const GLINT_B: [number, number] = [20, 24];
// a line and the block's 3 px edge are thin, so their texture is denser: half the cells, a checkerboard
export const LINE: [number, number] = [0, 32];
export const LINE_GLINT_A: [number, number] = [32, 38];
export const LINE_GLINT_B: [number, number] = [38, 44];
