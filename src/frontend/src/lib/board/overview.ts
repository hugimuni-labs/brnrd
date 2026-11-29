// Distance one, the overview (board-focus design): one line of counts, the resident's goals, one row of wishes per
// thread, the activity line. Pure, so node --test reads it; Overview.svelte only renders.
import { SETTLED } from './order.ts';
import type { Activity, Goal, RowMark, Thread, Wish } from './types.ts';
import type { MarkRef } from '../marks.ts';

// A row's mark, from the one table: an open wish, an ask waiting on him, a delivery to judge, an agreed verdict.
export const ROW_MARK: Record<RowMark, MarkRef> = {
	open: { kind: 'wish', state: 'open' },
	asked: { kind: 'ask', state: 'open' },
	due: { kind: 'delivery', state: 'open' },
	agreed: { kind: 'verdict', state: 'agree' }
};

export type Row = {
	id: string;
	label?: string;
	title?: string;
	marks: { wish: string; mark: RowMark }[];
	// a row with one wish says it: that wish's line beside its mark (his 11989: a name and one mark said nothing)
	line?: string;
};

// The threads in the board's own order, the settled ones left out; a thread with no wish on its row still shows,
// so its name is a way in. With the settled filter on, the settled stack has one row, `stack` its words, and is the
// way to those threads.
export function rows(
	order: string[],
	threads: Map<string, Thread>,
	stack = '',
	lines: Map<string, string> = new Map()
): Row[] {
	const out: Row[] = [];
	for (const id of order) {
		if (id === SETTLED) {
			out.push({ id, label: stack, title: stack, marks: [] });
			continue;
		}
		const t = threads.get(id);
		if (!t || t.status === 'settled' || t.board?.state === 'settled') continue;
		const marks = (t.row ?? []).map(([wish, mark]) => ({ wish, mark }));
		const line = marks.length === 1 ? lines.get(marks[0].wish) : undefined;
		out.push({ id, title: t.title, marks, ...(line ? { line } : {}) });
	}
	return out;
}

// A desktop's names column gives a thread one mark, its most pressing wish (board-focus design, the desktop): an ask
// waits, else a verdict waits, else open, else agreed. The row of every mark stays the phone's.
const PRESSING: RowMark[] = ['asked', 'due', 'open', 'agreed'];
export function pressing(marks: Row['marks']): Row['marks'][number] | undefined {
	for (const m of PRESSING) {
		const hit = marks.find((x) => x.mark === m);
		if (hit) return hit;
	}
}

// Every wish's mark as its thread's row draws it, so a goal's wishes wear the same marks as the names column.
export function marksByWish(threads: Thread[]): Map<string, RowMark> {
	return new Map(threads.flatMap((t) => t.row ?? []));
}

// A goal's line: its open asks to the person and its moves, the open wishes on it no letter of his asked for.
export function goalLines(
	goals: Goal[] | undefined,
	wishes: Wish[]
): { id: string; asks: number; moves: number }[] {
	return (goals ?? []).map((g) => ({
		id: g.id,
		asks: g.asks?.length ?? 0,
		moves: wishes.filter((w) => w.goal === g.id && !w.yours && !w.parent && !CLOSED.has(w.state))
			.length
	}));
}
const CLOSED = new Set(['accepted', 'dropped', 'declined', 'answered', 'expired']);

// Strands working: the threads whose column is seated, the inbox included.
export function working(threads: Thread[]): number {
	return threads.filter((t) => t.board?.state === 'seated').length;
}

const VERB: Record<Activity['kind'], string> = {
	delivered: 'delivered',
	ask: 'asks you',
	agree: 'you agreed',
	correct: 'you corrected',
	merged: 'merged'
};
// `HH:MM verb · thread · line`, one event to a line.
export function activityLine(e: Activity): string {
	const parts = [`${e.at.slice(11, 16)} ${VERB[e.kind] ?? e.kind}`];
	if (e.thread) parts.push(e.thread);
	if (e.line) parts.push(e.line);
	return parts.join(' · ');
}
