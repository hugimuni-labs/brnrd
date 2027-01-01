import { allCalls, answered, callsForThread } from './calls.ts';
import { deliveries, isAsk, wishState } from './item.ts';
import { threadWishes } from './ledger.ts';
import { bst, byThread, sortThreads } from './order.ts';
import { timelineLetters, timelineWishes, withWishAncestors } from './timeline.ts';
import type { Call, GoalAttempt, Letter, Model, Project, Result, Thread, Wish } from './types.ts';

export type Entry = {
	kind: 'ask' | 'result' | 'review' | 'wish';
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
// Read ownership separately from the diagnostic string in board.why.
// The latter can contain operator commands and process state.
function nextMove(t: Thread, items: Entry[], state: string) {
	if (state === 'Finished') return 'Finished.';
	const step = t.steps?.find((s) => !s.receipt)?.text;
	const check = items.find((e) => e.review)?.review;
	if (check) return check.expect;
	if (t.work?.kind === 'work') return step || 'Work is underway.';
	if (t.work?.owner === 'nobody' || t.board?.stall)
		return 'Work has stopped. The next step needs review.';
	if (t.work?.owner === 'person') return step;
	if (t.work?.owner === 'thread') return 'Waiting for an update from another thread.';
	if (t.work?.owner === 'external' || t.work?.owner === 'date') return t.work.line;
	if (state === 'Waiting') return t.blocked_on || 'Waiting for an update.';
	if (t.work?.kind === 'mine' || t.board?.state === 'mine')
		return step || 'The next step needs review.';
	if (t.work?.kind === 'hold') return 'No next step recorded.';
	return step || (t.work?.owner === 'none' ? undefined : t.work?.line);
}

// Project the inputs once so lists, thread details, and search use the same
// membership. Inbox also carries calls and letters from unrelated work.
export function scopeDesk(model: Model, letters: Letter[], project?: Project) {
	if (!project) return { model, letters };
	const whole = new Set(project.whole_threads ?? project.threads);
	const selected = new Set(project.wishes);
	for (const t of model.threads)
		if (whole.has(t.id)) {
			for (const o of t.opened_for ?? []) selected.add(o.wish);
		}
	const wishes = model.wishes.filter((w) => selected.has(w.wish) || whole.has(w.thread ?? 'inbox'));
	for (const w of wishes) selected.add(w.wish);
	const member = (row: { wish: string }) => selected.has(row.wish);
	const threads = model.threads.map((t) => {
		const calls = t.board?.calls
			?.filter(
				(c) =>
					member(c) ||
					!!(c.parent && selected.has(c.parent)) ||
					(whole.has(t.id) && t.id !== 'inbox')
			)
			.map((c) => ({ ...c, meanwhile: c.meanwhile?.filter(member) }));
		const base = whole.has(t.id)
			? t
			: {
					id: t.id,
					title: t.title,
					status: t.status,
					steps: t.steps?.filter((s) => s.wishes.some((id) => selected.has(id))),
					opened_for: t.opened_for?.filter(member)
				};
		return { ...base, board: { ...(whole.has(t.id) ? t.board : {}), calls } };
	});
	const calls = allCalls(threads);
	const sources = new Set(timelineLetters(wishes, [], model.byId, calls).map((l) => l.id));
	const deliveries = new Set(wishes.flatMap((w) => (w.results ?? []).map((r) => r.delivery_id)));
	const linked = (l: Letter) =>
		sources.has(l.id) ||
		l.threads?.some((id) => whole.has(id)) ||
		!!(l.wish && selected.has(l.wish)) ||
		l.wishes?.some(member) ||
		!!(l.delivery_receipt && deliveries.has(l.delivery_receipt));
	const visible = letters.filter(linked);
	const byId = new Map([...model.byId].filter(([, l]) => linked(l)));
	const goals = model.goals?.map((g) => ({ ...g, trying: g.trying?.filter(member) }));
	return { model: { ...model, threads, wishes, goals, byId, letters: visible }, letters: visible };
}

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
				status:
					status === 'agree' || status === 'accepted'
						? 'Accepted'
						: status === 'correct'
							? 'Changes requested'
							: status,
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
	// Give each open item in the shared inbox its own discussion target.
	const represented = new Set(
		[...records.values()].filter((e) => e.call || e.review).map((e) => e.wish)
	);
	for (const w of wishes) {
		if (
			home(w) !== 'inbox' ||
			isAsk(w) ||
			w.internal_assignment ||
			wishState(w) === 'done' ||
			represented.has(w.wish)
		)
			continue;
		records.set(w.wish, {
			kind: 'wish',
			thread: 'inbox',
			wish: w.wish,
			id: w.wish,
			label: w.line,
			at: w.at ?? ''
		});
	}
	const replaced = new Set([...records.values()].map((e) => e.result?.replaces));
	// Only explicit edges establish a revision number. Independent same-title
	// deliveries get their own date and, on ties, their own recorded identity.
	function revision(e: Entry) {
		if (e.kind !== 'result') return '';
		let current = e;
		const seen = new Set<string>();
		while (current.result?.replaces) {
			if (seen.has(current.id)) return 'Revision unknown';
			seen.add(current.id);
			const previous = records.get(current.result.replaces);
			if (!previous || previous.wish !== e.wish) return 'Earlier revision unavailable';
			current = previous;
		}
		if (seen.size || replaced.has(e.id)) return 'Revision ' + (seen.size + 1);
		const when = e.at.replace('T', ' ').replace(/:00Z$/, 'Z');
		const collision = entries.some(
			(x) => x !== e && x.kind === 'result' && x.label === e.label && x.at === e.at
		);
		return when && !collision ? when : e.id.replace(/^wish\.result:/, '');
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
				: bst(t) === 'waiting' ||
					  t.blocked_on ||
					  ['date', 'thread', 'external'].includes(t.work?.owner ?? '')
					? 'Waiting'
					: 'Open';
		const mine = nextMove(t, items, state);
		const yours =
			live.map((e) => (e.kind === 'result' ? 'Review ' + e.label : e.label)).join(' · ') ||
			(t.work?.owner === 'person' ? 'Review the work.' : '');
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
	return { entries, records, rows, title, work, brief, revision };
}
export type Brief = ReturnType<typeof projectDesk>['rows'][number];
export type Picked = {
	kind: 'thread' | 'history' | 'original' | 'result' | 'ask' | 'review' | 'wish';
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
