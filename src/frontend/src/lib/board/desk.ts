import { allCalls, answered, callsForThread } from './calls.ts';
import { deliveries, isAsk } from './item.ts';
import { threadWishes } from './ledger.ts';
import { bst, byThread, sortThreads } from './order.ts';
import { timelineWishes, withWishAncestors } from './timeline.ts';
import type { Call, GoalAttempt, Letter, Model, Result, Thread, Wish } from './types.ts';

export type Entry = {
	kind: 'ask' | 'result' | 'review';
	id: string;
	thread: string;
	wish: string;
	label: string;
	at: string;
	call?: Call;
	result?: Result;
	review?: GoalAttempt;
	status?: string;
	goal?: string;
};
export function projectDesk(model: Model, letters: Letter[], pending: Letter[]) {
	const { threads, wishes } = model;
	const by = byThread(letters);
	const calls = allCalls(threads);
	const records = new Map<string, Entry>();
	const work = new Map(wishes.map((w) => [w.wish, w]));
	const home = (w?: Wish) =>
		threads.find((t) => t.id !== 'inbox' && t.opened_for?.some((o) => o.wish === w?.wish))?.id ||
		w?.thread ||
		'inbox';
	for (const c of calls) {
		const w = work.get(c.wish);
		const thread = w
			? home(w)
			: threads.find((t) => t.id !== 'inbox' && t.board?.calls?.includes(c))?.id || 'inbox';
		const answer = answered(c, pending);
		const id = c.kind === 'ask' ? c.wish + ':ask' : (c.delivery_id ?? c.wish + ':delivery');
		records.set(id, {
			thread,
			id,
			wish: c.wish,
			at: c.at,
			kind: c.kind === 'ask' ? 'ask' : 'result',
			label: c.result || c.line,
			call: answer || c.stale ? undefined : c,
			status: answer?.verdict ?? (c.stale ? 'Review expired' : undefined)
		});
	}
	const judgments = new Map<string, Letter[]>();
	for (const l of letters)
		if (l.verdict && l.wish) judgments.set(l.wish, [...(judgments.get(l.wish) ?? []), l]);
	for (const w of wishes) {
		const thread = home(w);
		const ask = w.wish + ':ask';
		if (isAsk(w) && !records.has(ask))
			records.set(ask, {
				thread,
				id: ask,
				kind: 'ask',
				wish: w.wish,
				label: w.line,
				at: w.at ?? '',
				status: w.state
			});
		for (const [i, d] of deliveries(w, judgments.get(w.wish) ?? []).entries()) {
			const r = d.result;
			if (r.audience?.startsWith('thread:') || (r.held && !r.audience) || r.delivered === false) {
				if (r.delivery_id) records.delete(r.delivery_id);
				continue;
			}
			const id =
				r.delivery_id ??
				(i === 0
					? calls.find((c) => c.kind === 'verdict' && c.wish === w.wish && c.ref === r.ref)
							?.delivery_id
					: undefined) ??
				w.wish + ':delivery' + (i ? ':' + i : '');
			const row = records.get(id);
			const status = r.decision ?? d.verdict?.as ?? row?.status ?? d.said.at(-1)?.verdict;
			records.set(id, {
				thread,
				id,
				kind: 'result',
				wish: w.wish,
				label: r.line || w.line,
				at: r.at ?? '',
				result: r,
				status,
				call: status ? undefined : row?.call
			});
		}
	}
	for (const goal of model.goals ?? [])
		for (const review of goal.trying ?? []) {
			const id = 'review:' + (review.id ?? review.wish);
			records.set(id, {
				thread: home(work.get(review.wish)),
				id,
				kind: 'review',
				wish: review.wish,
				label: review.line,
				at: review.by,
				review,
				goal: goal.id
			});
		}
	// A replacement is an explicit relation. Never infer one from a shared title or path.
	for (const e of records.values()) {
		const prev = e.result?.replaces && records.get(e.result.replaces);
		if (prev && prev.wish === e.wish) {
			prev.call = undefined;
			prev.status ??= 'Replaced';
		}
	}
	const entries = [...records.values()].sort((a, b) => b.at.localeCompare(a.at));
	const titles = new Map(threads.map((t) => [t.id, t.title || t.id]));
	const title = (id: string) => titles.get(id) ?? id;
	function brief(t: Thread) {
		const letters = by.get(t.id) ?? [];
		const own = threadWishes(t, letters, wishes).W;
		const linked = withWishAncestors(timelineWishes(own, wishes), wishes);
		const items = entries.filter((e) => e.thread === t.id);
		const live = items.filter((e) => e.call);
		const state = live.length
			? 'Open'
			: bst(t) === 'settled' || t.status === 'settled'
				? 'Finished'
				: bst(t) === 'waiting' || t.blocked_on
					? 'Waiting'
					: 'Open';
		const mine =
			(t.work?.owner !== 'you' && t.work?.line) ||
			t.steps?.find((s) => !s.receipt)?.text ||
			items.find((e) => e.review)?.review?.expect ||
			t.blocked_on ||
			t.board?.why;
		const yours =
			live.map((e) => (e.kind === 'result' ? 'Review ' + e.label : e.label)).join(' · ') ||
			(t.work?.owner === 'you' ? t.work.line : '');
		return {
			t,
			letters,
			wishes: linked,
			calls: callsForThread(t, linked, calls),
			items,
			state,
			mine,
			yours
		};
	}
	const rows = [
		...sortThreads(threads, by),
		threads.find((t) => t.id === 'inbox') ?? { id: 'inbox' }
	]
		.filter(
			(t) =>
				t.id !== 'inbox' ||
				entries.some((e) => e.thread === 'inbox' && (e.call || e.review)) ||
				wishes.some((w) => w.thread === 'inbox')
		)
		.map(brief);
	return { entries, records, rows, title, work, brief };
}
export type Brief = ReturnType<typeof projectDesk>['rows'][number];
export type Picked = {
	kind: 'thread' | 'history' | 'original' | 'result' | 'ask' | 'review';
	thread: string;
	id?: string;
};
export type DeskRoute = {
	tab: 'Overview' | 'Threads' | 'Results';
	scope?: string;
	filter?: string;
	type?: string;
	search?: string;
	pick?: Picked;
	chat?: boolean;
	back?: string;
	expanded?: string[];
	scroll?: number;
	detail?: number;
};
