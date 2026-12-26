import type { PlaceMark } from '../marks.ts';

// Where he was on the board (w-kkghfg2vo6do): the selected letter, the opened thread and the
// opened rows, the board's horizontal scroll and each column's. Saved to localStorage as the page hides and read back
// by the next page, so a restart lands where the last one stood. Pure: the Board reads and writes the storage.
export type Place = {
	sel: string | null;
	selCol: string | null;
	open: string[];
	x: number;
	// on a desktop, the one thread column open beside the overview (board-focus design: everything | thread | item)
	opened: string | null;
	// a column's scroll: a number from the top, or 'end' when the reader was at the bottom (the pane sticks there)
	y: Record<string, number | 'end'>;
	phone?: { tab: PlaceMark; sheet: string | null; letter?: { id: string; at: string } };
};

export const PLACE = 'board.place';
export const EMPTY: Place = {
	sel: null,
	selCol: null,
	open: [],
	x: 0,
	opened: null,
	y: {}
};

export function readPlace(json: string | null): Place {
	if (!json) return EMPTY;
	try {
		const p = JSON.parse(json);
		if (!p || typeof p !== 'object') return EMPTY;
		const phone = p.phone;
		const letter = phone?.letter;
		return {
			...((phone?.tab === 'work' || phone?.tab === 'yours' || phone?.tab === 'made') && {
				phone: {
					tab: phone.tab,
					sheet: typeof phone.sheet === 'string' ? phone.sheet : null,
					letter:
						typeof letter?.id === 'string' && typeof letter.at === 'string' ? letter : undefined
				}
			}),
			sel: typeof p.sel === 'string' ? p.sel : null,
			selCol: typeof p.selCol === 'string' ? p.selCol : null,
			open: Array.isArray(p.open) ? p.open.filter((x: unknown) => typeof x === 'string') : [],
			x: typeof p.x === 'number' && isFinite(p.x) ? p.x : 0,
			opened: typeof p.opened === 'string' ? p.opened : null,
			y: p.y && typeof p.y === 'object' ? p.y : {}
		};
	} catch {
		return EMPTY;
	}
}

// A pane's scroll as the place keeps it: within 40 px of the bottom is 'end', as Column's stick-to-bottom reads it.
export function paneScroll(top: number, height: number, client: number): number | 'end' {
	return height - client - top < 40 ? 'end' : Math.round(top);
}

// Whether a saved column scroll is a place to land: a number is, 'end' and nothing both mean the bottom.
export function landAt(y: number | 'end' | undefined): number | null {
	return typeof y === 'number' ? y : null;
}
