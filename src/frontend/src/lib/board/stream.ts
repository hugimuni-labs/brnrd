// The stream of everything (board-focus design, the desktop): when nothing waits and nothing is picked, the middle
// is one line of time and each thread a band on it. Pure, so node --test reads it; Stream.svelte only renders.
// A mark is a letter (his, or the resident's) or a wish's moment: born, delivered, judged. Positions are 0..1
// along the window, so the page lays them out with a percentage and no geometry.
import { SETTLED } from './order.ts';
import type { Letter, Wish } from './types.ts';
import { mark, type MarkRef } from '../marks.ts';
import { verdictOf } from './item.ts';

type StreamKind = 'person' | 'sent' | 'resident' | 'born' | 'delivered' | 'judged';
export const STREAM_MARK: Record<StreamKind, MarkRef> = {
	person: { kind: 'letter', state: 'processed' },
	// his, not processed yet (board.py's flag)
	sent: { kind: 'letter', state: 'sent' },
	resident: { kind: 'letter', state: 'res' },
	born: { kind: 'wish', state: 'open' },
	delivered: { kind: 'delivery', state: 'open' },
	judged: { kind: 'verdict', state: 'agree' }
};
// `lane` is the mark's row inside its band: marks closer than GAP share no lane, so none covers another
type StreamMark = {
	x: number;
	lane: number;
	kind: StreamKind;
	ref: string;
	at: string;
	title: string;
};
type Band = { id: string; marks: StreamMark[]; lanes: number };
type Stream = {
	from: number;
	to: number;
	// the window's length in hours
	span: number;
	ticks: { x: number; label: string }[];
	bands: Band[];
};

const HOUR = 3600_000;
// The stream's clock moves once a minute: the page's face tick is 400 ms, and a layout of every loaded letter on
// each tick would redraw the whole middle two and a half times a second for marks that cannot visibly move.
export const minuteOf = (t: number) => Math.floor(t / 60_000) * 60_000;
// about one mark's width on a desktop middle (~900px), as a share of the window
const GAP = 0.012;
const LANES = 4;
// the window's possible lengths in hours, and the tick step for each
const SPANS = [1, 3, 6, 12, 24];
const TICK: Record<number, number> = { 1: 0.25, 3: 0.5, 6: 1, 12: 2, 24: 3 };

// The window reaches back `hours`; a band is a thread in the board's order with a mark inside it,
// the settled stack left out. Marks sort by time so a later one draws over an earlier one at the same place.
export function stream(
	order: string[],
	letters: Letter[],
	wishes: Wish[],
	now: number,
	hours = 24
): Stream {
	type Raw = Omit<StreamMark, 'x' | 'lane'> & { t: number; thread: string };
	const raw: Raw[] = [];
	const put = (
		thread: string | null | undefined,
		at: string | undefined,
		m: Omit<StreamMark, 'x' | 'at' | 'lane'>
	) => {
		const t = at ? Date.parse(at) : NaN;
		if (thread && at && Number.isFinite(t) && t <= now) raw.push({ ...m, at, t, thread });
	};
	for (const l of letters) {
		if (l.notice || l.pendingNote) continue;
		const kind: StreamKind = l.person ? (l.processed ? 'person' : 'sent') : 'resident';
		const title = (l.body || '').split('\n')[0].slice(0, 120);
		for (const t of l.threads || []) put(t, l.at, { kind, ref: l.id, title });
	}
	for (const w of wishes) {
		const born = w.at || w.stamps.find((s) => s.stamp === 'heard')?.at;
		put(w.thread, born, { kind: 'born', ref: w.wish, title: w.line });
		const d = w.stamps.filter((s) => s.stamp === 'delivered').pop();
		put(w.thread, d?.at, { kind: 'delivered', ref: w.wish, title: w.line });
		if (w.verdict)
			put(w.thread, w.verdict.at, {
				kind: 'judged',
				ref: w.wish,
				title: `${mark('verdict', verdictOf(w.verdict.as).state).word}: ${w.line}`
			});
	}
	// The window ends now; on a board where nothing moved in it, it ends at the newest mark, so a quiet day still
	// shows the last day that had anything in it rather than an empty line.
	const newest = raw.reduce((m, r) => Math.max(m, r.t), -Infinity);
	const to = newest > now - hours * HOUR || newest === -Infinity ? now : newest;
	// then the window is the shortest span that holds that day's marks, so an hour's burst fills the line
	const oldest = raw.reduce((m, r) => (r.t >= to - hours * HOUR ? Math.min(m, r.t) : m), to);
	const span = SPANS.find((h) => h >= hours || to - oldest <= h * HOUR * 0.95) ?? hours;
	const from = to - span * HOUR;
	const by = new Map<string, StreamMark[]>();
	for (const r of raw.sort((a, b) => a.t - b.t || (a.ref < b.ref ? -1 : a.ref > b.ref ? 1 : 0))) {
		if (r.t < from) continue;
		const { t, thread, ...m } = r;
		(by.get(thread) || by.set(thread, []).get(thread)!).push({
			...m,
			x: (t - from) / (to - from),
			lane: 0
		});
	}
	const bands = order
		.filter((id) => id !== SETTLED && by.has(id))
		.map((id) => pack(id, by.get(id)!));
	// about eight labelled ticks on any span, each on a round time
	const step = (TICK[span] ?? span / 8) * HOUR;
	const ticks: Stream['ticks'] = [];
	for (let t = Math.ceil(from / step) * step; t <= to; t += step)
		ticks.push({
			x: (t - from) / (to - from),
			label: new Date(t).toISOString().slice(11, 16) + 'Z'
		});
	return { from, to, span, ticks, bands };
}

// Greedy lanes, in time order: a mark takes the first lane whose last mark is GAP behind it; with every lane full,
// the one that frees soonest, where it may overlap (a burst denser than LANES marks per GAP).
function pack(id: string, marks: StreamMark[]): Band {
	const last: number[] = [];
	for (const m of marks) {
		let lane = last.findIndex((x) => m.x - x >= GAP);
		if (lane < 0) lane = last.length < LANES ? last.length : last.indexOf(Math.min(...last));
		last[lane] = m.x;
		m.lane = lane;
	}
	return { id, marks, lanes: Math.max(1, last.length) };
}
