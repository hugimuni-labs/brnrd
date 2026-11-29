// The stream of everything (board-focus design, the desktop): when nothing waits and nothing is picked, the middle
// is one line of time and each thread a band on it. Pure, so node --test reads it; Stream.svelte only renders.
// A mark is a letter (his, or the resident's) or a wish's moment: born, delivered, judged. Positions are 0..1
// along the window, so the page lays them out with a percentage and no geometry.
import { SETTLED } from './order.ts';
import type { Letter, Wish } from './types.ts';

export type StreamKind = 'person' | 'resident' | 'born' | 'delivered' | 'judged';
export const STREAM_MARK: Record<StreamKind, string> = {
	person: '▮',
	resident: '·',
	born: '○',
	delivered: '→',
	judged: '✓'
};
export type StreamMark = { x: number; kind: StreamKind; ref: string; at: string; title: string };
export type Band = { id: string; marks: StreamMark[] };
export type Stream = {
	from: number;
	to: number;
	ticks: { x: number; label: string }[];
	bands: Band[];
};

const HOUR = 3600_000;

// The window ends now and reaches back `hours`; a band is a thread in the board's order with a mark inside it,
// the settled stack left out. Marks sort by time so a later one draws over an earlier one at the same place.
export function stream(
	order: string[],
	letters: Letter[],
	wishes: Wish[],
	now: number,
	hours = 24
): Stream {
	const to = now,
		from = now - hours * HOUR;
	const x = (at: string) => {
		const t = Date.parse(at);
		return Number.isFinite(t) && t >= from && t <= to ? (t - from) / (to - from) : null;
	};
	const by = new Map<string, StreamMark[]>();
	const put = (
		thread: string | null | undefined,
		at: string | undefined,
		m: Omit<StreamMark, 'x' | 'at'>
	) => {
		if (!thread || !at) return;
		const p = x(at);
		if (p === null) return;
		(by.get(thread) || by.set(thread, []).get(thread)!).push({ ...m, x: p, at });
	};
	for (const l of letters) {
		if (l.notice || l.pendingNote) continue;
		const kind: StreamKind = l.person ? 'person' : 'resident';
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
				title: `${w.verdict.as}: ${w.line}`
			});
	}
	const bands = order
		.filter((id) => id !== SETTLED && by.has(id))
		.map((id) => ({
			id,
			marks: by.get(id)!.sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0))
		}));
	// a tick on each whole hour, labelled every `step` hours so the labels never crowd
	const step = hours <= 6 ? 1 : hours <= 24 ? 3 : 12;
	const ticks: Stream['ticks'] = [];
	for (let t = Math.ceil(from / HOUR) * HOUR; t <= to; t += HOUR) {
		const h = new Date(t).getUTCHours();
		if (h % step === 0)
			ticks.push({ x: (t - from) / (to - from), label: `${String(h).padStart(2, '0')}Z` });
	}
	return { from, to, ticks, bands };
}
