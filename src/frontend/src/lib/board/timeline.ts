import type { MarkRef } from '../marks.ts';
import { answered } from './calls.ts';
import { CLOSED, deliveries, verdictMark, verdictOf, wishHandoff, wishMark } from './item.ts';
import { byAt } from './text.ts';
import type { Call, Letter, Result, Thread, Wish } from './types.ts';

type Entry = { id: string; at: string; line: string };
export type TimelineNode = Entry & {
	mark: MarkRef;
	wish?: string;
	// a sub-wish handed to a thread: the thread it went to and the parent wish it hangs from
	handoff?: { thread: string; parent: string };
	item?: string;
	letter?: Letter;
	result?: Result;
	call?: Call;
	askStatus?: 'Open' | 'Closed' | 'Superseded' | 'Status unavailable';
	askLetter?: string;
};
type News = Entry & { news: true };

export function timelineWishes(own: Wish[], wishes: Wish[]): Wish[] {
	const ids = new Set(own.map((w) => w.wish));
	return [...own, ...wishes.filter((w) => w.parent && ids.has(w.parent) && !ids.has(w.wish))];
}

// A picked ask can belong to a different thread from the wish it blocks.
export function withWishAncestors(own: Wish[], wishes: Wish[]): Wish[] {
	const byId = new Map(wishes.map((wish) => [wish.wish, wish]));
	const chain = new Map(own.map((wish) => [wish.wish, wish]));
	for (const wish of chain.values()) {
		const parent = wish.parent && byId.get(wish.parent);
		if (parent && !chain.has(parent.wish)) chain.set(parent.wish, parent);
	}
	return [...chain.values()];
}

export function timelineLetters(
	wishes: Wish[],
	letters: Letter[],
	byId: Map<string, Letter>,
	calls: Call[] = []
) {
	const known = new Map(letters.map((l) => [l.id, byId.get(l.id) ?? l]));
	for (const w of wishes) {
		for (const id of [
			...(w.letters ?? []),
			...(w.says ?? []).map((s) => s.id),
			...(w.versions ?? []).flatMap((v) => v.letters),
			...(w.needs?.rows ?? []).map((r) => r.letter)
		]) {
			if (!id) continue;
			const l = byId.get(id);
			if (l && !known.has(id)) known.set(id, l);
		}
	}
	for (const c of calls) {
		const l = c.letter && byId.get(c.letter);
		if (l) known.set(l.id, l);
	}
	return [...known.values()];
}

export function timeline(
	t: Thread,
	wishes: Wish[],
	letters: Letter[],
	calls: Call[],
	pending: Letter[]
): (TimelineNode | News)[] {
	const nodes: (TimelineNode | News)[] = [];
	const byWish = new Map(wishes.map((w) => [w.wish, w]));
	const shownDeliveries = new Set<string>();
	const judgments = new Map<string, Letter[]>();
	for (const letter of letters) {
		if (!letter.wish || !letter.verdict) continue;
		const list = judgments.get(letter.wish) ?? [];
		list.push(letter);
		judgments.set(letter.wish, list);
	}
	const news = (id: string, at: string, line: string) => {
		if (at) nodes.push({ id, at, line, news: true });
	};
	news('thread-created', t.opened_at ?? '', 'thread created');
	for (const letter of letters) {
		if (!letter.notice) {
			nodes.push({
				id: letter.id,
				at: letter.at,
				line: letter.body ?? '',
				letter,
				mark: {
					kind: 'letter',
					state: letter.person ? (letter.processed ? 'processed' : 'sent') : 'res'
				}
			});
		}
	}
	const asks = new Map(calls.filter((c) => c.kind === 'ask').map((c) => [c.wish, c]));
	const foldedHandoffs = new Map<string, NonNullable<TimelineNode['handoff']>>();
	for (const w of wishes) {
		const m = wishMark(w);
		const at = w.stamps.find((s) => s.stamp === 'heard')?.at ?? w.at ?? '';
		if (m.kind !== 'ask') {
			const handoff = wishHandoff(w);
			const ask = asks.get(w.wish);
			if (handoff && ask?.line.trim() === w.line.trim()) {
				foldedHandoffs.set(ask.wish, handoff);
			} else
				nodes.push({
					id: w.wish,
					at,
					line: w.line,
					wish: w.wish,
					mark: m,
					handoff: handoff ?? undefined
				});
		} else if (!asks.has(w.wish)) {
			asks.set(w.wish, { kind: 'ask', wish: w.wish, at, line: w.line });
		}

		const shipped = deliveries(w, judgments.get(w.wish) ?? []);
		for (const [i, delivery] of shipped.entries()) {
			const result = delivery.result;
			const call = calls.find(
				(c) =>
					c.kind === 'verdict' &&
					c.wish === w.wish &&
					(result.delivery_id
						? result.delivery_id === c.delivery_id
						: i === 0 && (!c.ref || c.ref === result.ref))
			);
			const item =
				result.delivery_id ?? call?.delivery_id ?? (i === 0 ? w.wish + ':delivery' : undefined);
			if (item && shownDeliveries.has(item)) continue;
			if (item) shownDeliveries.add(item);
			const answer = call && answered(call, pending);
			const mark = answer ? verdictOf(answer.verdict) : verdictMark(delivery);
			const id = item ?? w.wish + ':delivery:' + i;
			nodes.push({
				id,
				item,
				at: result.at ?? '',
				wish: w.wish,
				line: result.line ?? call?.line ?? w.line,
				mark: { kind: 'delivery', state: mark.kind === 'verdict' ? 'done' : 'open' },
				result,
				call: mark.kind === 'delivery' && !call?.stale ? call : undefined
			});
			const verdictAt = answer?.at ?? delivery.verdict?.at ?? delivery.said.at(-1)?.at;
			if (mark.kind === 'verdict' && verdictAt)
				nodes.push({ id: id + ':verdict', at: verdictAt, line: w.line, mark });
		}
		const verdict = verdictOf(w.verdict?.as);
		if (!shipped.length && m.kind !== 'ask' && verdict.kind === 'verdict' && w.verdict?.at)
			nodes.push({ id: w.wish + ':verdict', at: w.verdict.at, line: w.line, mark: verdict });
	}
	// A call can be present in a cached or partial board before its result part arrives.
	for (const call of calls) {
		if (call.kind !== 'verdict') continue;
		if (call.waits) news('judge:' + (call.delivery_id ?? call.wish), call.at, 'waiting on you');
		const item = call.delivery_id ?? call.wish + ':delivery';
		if (shownDeliveries.has(item)) continue;
		shownDeliveries.add(item);
		const answer = answered(call, pending);
		nodes.push({
			id: item,
			item,
			at: call.at,
			wish: call.wish,
			line: call.line,
			mark: { kind: 'delivery', state: answer ? 'done' : 'open' },
			call: !answer && !call.stale ? call : undefined
		});
		const mark = verdictOf(answer?.verdict);
		if (answer?.at && mark.kind === 'verdict')
			nodes.push({ id: item + ':verdict', at: answer.at, line: call.line, mark });
	}
	for (const call of asks.values()) {
		const w = byWish.get(call.wish);
		const answer = answered(call, pending);
		const answerAt =
			answer?.at ??
			w?.verdict?.at ??
			(w?.state === 'answered' ? w.stamps.findLast((s) => s.stamp === 'answered')?.at : undefined);
		const closed = !!answer || !!answerAt || (w != null && CLOSED.has(w.state));
		const item = call.wish + ':ask';
		nodes.push({
			id: item,
			item,
			wish: call.wish,
			at: call.at,
			line: call.line,
			mark: { kind: 'ask', state: closed && !answerAt ? 'done' : 'open' },
			askLetter: call.letter,
			handoff: foldedHandoffs.get(call.wish),
			askStatus: closed
				? 'Closed'
				: call.stale
					? 'Superseded'
					: call.actionable
						? 'Open'
						: 'Status unavailable',
			call: closed || call.stale ? undefined : call
		});
		if (call.waits) news(item + ':wait', call.at, 'waiting on you');
		if (answerAt)
			nodes.push({
				id: item + ':answered',
				at: answerAt,
				line: call.line,
				mark: { kind: 'ask', state: 'done' }
			});
	}
	return nodes.sort(byAt);
}
