// Distance one, the overview (board-focus design): one line of counts, the resident's goals, one row of wishes per
// thread, the activity line. Pure, so node --test reads it; Overview.svelte only renders.
import { SETTLED } from './order.ts';
import { CLOSED } from './item.ts';
import type { Activity, Goal, RowMark, Thread, Wish } from './types.ts';
import type { MarkRef } from '../marks.ts';

// A row's mark, from the one table: an open wish, an ask waiting on him, a delivery to judge, an agreed verdict.
export const ROW_MARK: Record<RowMark, MarkRef> = {
	open: { kind: 'wish', state: 'open' },
	asked: { kind: 'ask', state: 'open' },
	due: { kind: 'delivery', state: 'open' },
	agreed: { kind: 'verdict', state: 'agree' }
};

type Row = {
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

// A goal's attempts as lines (threads/attempts in the self): the overdue ones first, then what is being tried with
// what it expects, the last verdicts, the count. A delivery shows under its attempt as `sent`, never as progress.
// Empty from a loom before attempts, which sends no `trying`.
export type AttemptLine = {
	kind: 'overdue' | 'trying' | 'verdict' | 'score' | 'none' | 'unexpected';
	text: string;
	wish?: string;
};
const VERDICT: Record<string, string> = { stop: 'Stopped', keep: 'Kept', change: 'Changed' };
const day = (iso: string) => iso.slice(5, 10);

export function attemptLines(goal: Goal): AttemptLine[] {
	if (!goal.trying) return [];
	const out: AttemptLine[] = [];
	for (const t of [...goal.trying].sort((a, b) => Number(b.overdue) - Number(a.overdue))) {
		const tail = [
			...(t.moved ? [`moved ${t.moved}× before judging`] : []),
			...(t.sent ? [`sent ${day(t.sent)}`] : [])
		];
		out.push(
			t.overdue
				? {
						kind: 'overdue',
						wish: t.wish,
						text: [`Overdue · ${t.line}`, `expected ${t.expect} by ${day(t.by)}`, ...tail].join(
							' · '
						)
					}
				: {
						kind: 'trying',
						wish: t.wish,
						text: [
							`Trying · ${t.line}`,
							`expects ${t.expect} by ${day(t.by)}`,
							`cost ${t.cost}`,
							...tail
						].join(' · ')
					}
		);
	}
	if (!goal.trying.length) {
		out.push({ kind: 'none', text: 'No open attempt: what are we trying, and what do we expect?' });
	}
	for (const j of goal.judged ?? []) {
		const when = (j.sent ? `sent ${day(j.sent)}, ` : '') + `judged ${day(j.at)}`;
		out.push({
			kind: 'verdict',
			wish: j.wish,
			text: `${VERDICT[j.verdict] ?? j.verdict} · ${j.line} · ${j.hit ? 'came true' : 'did not come true'}: ${j.came} (${when})`
		});
	}
	if (goal.score?.judged) {
		out.push({ kind: 'score', text: `Judged ${goal.score.judged} · came true ${goal.score.hit}` });
	}
	if (goal.unexpected) {
		out.push({ kind: 'unexpected', text: `${goal.unexpected} linked with no expectation` });
	}
	return out;
}

// The same in one short line, for the phone's goal row: what is overdue, what is being tried, the count.
export function attemptSummary(goal: Goal): string {
	if (!goal.trying) return '';
	const overdue = goal.trying.filter((t) => t.overdue).length;
	const trying = goal.trying.length - overdue;
	const parts = [
		...(overdue ? [`${overdue} overdue`] : []),
		...(trying ? [`${trying} trying`] : []),
		...(goal.trying.length ? [] : ['no open attempt']),
		...(goal.score?.judged ? [`came true ${goal.score.hit} of ${goal.score.judged}`] : [])
	];
	return parts.join(' · ');
}

// Strands working: the threads whose column is seated, the inbox included.
export function working(threads: Thread[]): number {
	return threads.filter((t) => t.board?.state === 'seated').length;
}

const VERB: Record<Activity['kind'], string> = {
	delivered: 'delivery',
	ask: 'ask',
	agree: 'agreed',
	correct: 'corrected',
	merged: 'merged',
	opened: 'pull request opened'
};
// `HH:MM verb · thread · line`, one event to a line.
export function activityLine(e: Activity): string {
	const parts = [`${e.at.slice(11, 16)} ${VERB[e.kind] ?? e.kind}`];
	if (e.thread) parts.push(e.thread);
	if (e.line) parts.push(e.line);
	return parts.join(' · ');
}
