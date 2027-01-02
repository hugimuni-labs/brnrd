import { allCalls, answered, callsForThread } from './calls.ts';
import { artifact, shortName } from './deskReview.ts';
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
	// Only explicit links within the same work connect revisions.
	const previous = new Map<string, Entry>();
	const successors = new Map<string, Entry[]>();
	for (const e of records.values()) {
		const prev = e.result?.replaces && records.get(e.result.replaces);
		if (prev && prev.kind === 'result' && prev.wish === e.wish && prev !== e) {
			previous.set(e.id, prev);
			successors.set(prev.id, [...(successors.get(prev.id) ?? []), e]);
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
	const entries = [...records.values()].sort((a, b) => b.at.localeCompare(a.at));
	const titles = new Map(
		threads.map((t) => [
			t.id,
			t.id === 'inbox' && (!t.title || t.title.trim() === 'Letters with no thread yet')
				? 'Inbox'
				: shortName(t.title) || 'Untitled thread'
		])
	);
	const title = (id: string) => titles.get(id) ?? (id === 'inbox' ? 'Inbox' : 'Untitled thread');
	function name(e: Entry) {
		const subject = shortName(e.label);
		// Prefer a short work name to a long report sentence when both are available.
		if (subject && !subject.endsWith('…') && (e.kind !== 'result' || subject.length <= 46))
			return subject;
		const context = shortName(work.get(e.wish)?.line || e.call?.line);
		const parent = shortName(e.call?.blocks || work.get(e.call?.parent ?? '')?.line);
		return (
			(e.kind === 'result' &&
			context &&
			(!subject || context.length <= 46) &&
			!context.endsWith('…')
				? context
				: subject) ||
			(e.kind === 'ask' && parent ? parent : '') ||
			(e.thread !== 'inbox' ? title(e.thread) : '') ||
			(e.kind === 'result' ? artifact(e) : e.kind === 'ask' ? 'Decision needed' : 'Open work')
		);
	}
	function revision(e: Entry) {
		let current = e;
		const seen = new Set<string>();
		while (current.result?.replaces) {
			if (seen.has(current.id)) return 'Revision unknown';
			seen.add(current.id);
			const prior = previous.get(current.id);
			if (!prior) return 'Earlier revision unavailable';
			current = prior;
		}
		if (seen.size || successors.has(e.id)) return 'Revision ' + (seen.size + 1);
		const when = e.at.replace('T', ' ').replace(/(\d\d:\d\d):00Z$/, '$1Z');
		const peers = entries.filter(
			(x) => x.kind === 'result' && x.at === e.at && name(x) === name(e)
		);
		return (
			[when, peers.length > 1 ? 'Item ' + (peers.indexOf(e) + 1) : '']
				.filter(Boolean)
				.join(' · ') || 'Date unavailable'
		);
	}
	// Filter after project selection. A thread or a common parent is not a dependency.
	const parents = new Map(wishes.map((w) => [w.wish, w.parent]));
	for (const c of calls) if (c.parent && !parents.get(c.wish)) parents.set(c.wish, c.parent);
	function related(item: Entry) {
		return entries.filter((e) => {
			if (!e.call || e.id === item.id) return false;
			const seen = new Set<string>();
			let id: string | undefined = e.wish;
			while (id && !seen.has(id)) {
				if (id === item.wish) return true;
				seen.add(id);
				id = parents.get(id);
			}
			return false;
		});
	}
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
		const yours = live.length
			? name(live[0]) + (live.length > 1 ? ' + ' + (live.length - 1) : '')
			: t.work?.owner === 'person'
				? 'Review the work.'
				: '';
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
	return {
		entries,
		records,
		rows,
		title,
		work,
		brief,
		revision,
		related,
		previous,
		successors,
		name
	};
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
