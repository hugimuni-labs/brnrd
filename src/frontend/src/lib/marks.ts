// The web side of the board's one mark table (src/brr/marks.py, copied to marks.gen.ts). A kind and a state become a
// shape, a colour and a word here; Mark.svelte draws the shape. Nothing else on the board names a glyph.
import { COLOURS, KINDS, PLACES, SHAPES, WORDS } from './marks.gen.ts';

export { WORDS };
export type Kind = keyof typeof KINDS;
export type StateOf<K extends Kind> = keyof (typeof KINDS)[K]['states'] & string;
export type MarkRef = { [K in Kind]: { kind: K; state: StateOf<K> } }[Kind];
export type PlaceMark = keyof typeof PLACES;
export const placeWord = (place: PlaceMark) => PLACES[place].word;
export type Paint = 'line' | 'fill' | 'knock';
export type Drawn = {
	glyph: string;
	ascii: string;
	word: string;
	// the mark's colour, a CSS colour
	colour: string;
	paths: readonly { d: string; paint: Paint }[];
};

type Row = {
	glyph: string;
	ascii: string;
	shape: keyof typeof SHAPES;
	colour: keyof typeof COLOURS;
	word: string;
};

export function mark<K extends Kind>(kind: K, state: StateOf<K>): Drawn {
	const m = (KINDS[kind].states as Record<string, Row>)[state];
	if (!m) throw new Error(`no mark for ${kind} ${state}`);
	return draw(m);
}

export const placeMark = (place: PlaceMark): Drawn => draw(PLACES[place]);

function draw(m: Row): Drawn {
	return {
		glyph: m.glyph,
		ascii: m.ascii,
		word: m.word,
		colour: COLOURS[m.colour],
		paths: SHAPES[m.shape]
	};
}
export const kindWord = (kind: Kind, n = 1): string =>
	n === 1 ? KINDS[kind].word : KINDS[kind].plural;
// "ask · waits for you", the name a mark carries for a reader that does not see it
export function label(r: MarkRef): string {
	const m = mark(r.kind, r.state as never);
	return r.state === 'one' ? kindWord(r.kind) : `${kindWord(r.kind)} · ${m.word}`;
}

// A warp item's type and state (items.py) as a kind and state: a decision or a preparation is returned to the person,
// an ask; an action, or an item with no type, is the resident's own step toward a goal, a move. Mirrors marks.item_mark.
export function itemMark(type: string | null, state: string): MarkRef {
	if (type === 'goal') return { kind: 'goal', state: 'one' };
	const s = state === 'open' ? 'open' : 'done';
	return type === 'decision' || type === 'preparation'
		? { kind: 'ask', state: s }
		: { kind: 'move', state: s };
}
