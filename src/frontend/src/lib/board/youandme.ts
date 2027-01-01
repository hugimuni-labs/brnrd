import type { DeskReference, Model, Result } from './types.ts';
import { allCalls } from './calls.ts';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const two = (n: number) => String(n).padStart(2, '0');

// Today: 14:02. Earlier: 30 Nov 14:02 (with the year when it is not this one). In the reader's local time.
export function timeLabel(at: string, now: number): string {
	const d = new Date(at);
	if (Number.isNaN(d.getTime())) return '';
	const n = new Date(now);
	const clock = `${two(d.getHours())}:${two(d.getMinutes())}`;
	if (d.toDateString() === n.toDateString()) return clock;
	const year = d.getFullYear() === n.getFullYear() ? '' : ` ${d.getFullYear()}`;
	return `${d.getDate()} ${MONTHS[d.getMonth()]}${year} ${clock}`;
}

export function dayLabel(at: string, now: number): string {
	const date = new Date(at);
	const today = new Date(now);
	const when = date.toDateString();
	if (when === today.toDateString()) return 'Today';
	today.setDate(today.getDate() - 1);
	if (when === today.toDateString()) return 'Yesterday';
	return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

// The first lines a long message shows before "more".
export const CLAMP_LINES = 6;

export const handedOver = (r: Result) =>
	r.audience ? r.audience === 'person' && r.delivered !== false : r.delivered !== false && !r.held;

// One pass per snapshot. Link only explicit origins, request letters and recorded delivery IDs.
export function chatLinks(model: Model | null) {
	const following = new Map<string, Map<string, string>>();
	const results = new Map<string, DeskReference>();
	const asks = new Map<string, DeskReference>();
	if (model) {
		for (const w of model.wishes) {
			const thread = w.thread || 'inbox';
			const connect = (id: string) => {
				const row = following.get(id) ?? new Map<string, string>();
				row.set(thread, w.line);
				following.set(id, row);
			};
			for (const source of w.says ?? []) connect(source.id);
			for (const need of w.needs?.rows ?? []) if (need.letter) connect(need.letter);
			for (const r of w.results ?? [])
				if (r.delivery_id && handedOver(r))
					results.set(r.delivery_id, {
						thread,
						kind: 'result',
						id: r.delivery_id,
						label: r.line || w.line
					});
		}
		for (const c of allCalls(model.threads)) {
			if (c.kind === 'ask' && c.letter)
				asks.set(c.letter, {
					thread: model.wishes.find((w) => w.wish === c.wish)?.thread ?? 'inbox',
					kind: 'ask',
					id: c.wish,
					label: c.line
				});
		}
	}
	return { following, results, asks };
}
