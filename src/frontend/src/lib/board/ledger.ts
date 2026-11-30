// A thread column's ledger (4920 switch, board-wishes/design.md): who owes the next move decides the section, waits
// on you, in hand, settled. One row per wish; an assumed (derived) wish nests under the said wish it read from: the
// one whose letters (says or reply chain) hold a letter the derived wish's says cite, in the same section. With no
// such wish it stays top-level.
import type { Letter, Step, Thread, Wish } from './types.ts';
import { answered } from './calls.ts';
import { DONE, isDone, waits } from './stages.ts';

// A thread's wishes: the ones it was opened for, the ones filed on it, and the ones its letters are said on. A letter
// tied to none of them folds under the thread's one opened-for wish; with several, it stays loose.
type ThreadWishes = { W: Wish[]; extra: Record<string, string[]>; loose: string[] };
export function threadWishes(t: Thread, cl: Letter[], wishes: Wish[]): ThreadWishes {
	const of = (t.opened_for || []).map((o) => o.wish),
		ids = new Set(cl.map((l) => l.id));
	const W = wishes
		.filter(
			(w) => of.includes(w.wish) || w.thread === t.id || (w.says || []).some((s) => ids.has(s.id))
		)
		.sort(
			(a, b) =>
				+of.includes(b.wish) - +of.includes(a.wish) ||
				+DONE.includes(a.state) - +DONE.includes(b.state) ||
				String(b.at).localeCompare(String(a.at))
		);
	const tied = new Set(W.flatMap((w) => w.letters || [])),
		rest = cl.filter((l) => !tied.has(l.id)).map((l) => l.id),
		home = of.length === 1 && W.find((w) => w.wish === of[0]);
	return { W, extra: home ? { [home.wish]: rest } : {}, loose: home ? [] : rest };
}

type Section = 'waits' | 'hand' | 'settled';
export type LedgerRow = {
	w: Wish;
	sec: Section;
	kids: LedgerRow[];
	steps: (Step & { i: number })[];
	extra: string[];
};

type Ledger = {
	sections: { k: Section; rows: LedgerRow[]; n: number }[];
	unplanned: (Step & { i: number })[];
	active: (Step & { i: number }) | undefined;
	loose: string[];
};

export function ledger(t: Thread, tw: ThreadWishes, wishes: Wish[], pending: Letter[]): Ledger {
	const calls = t.board?.calls || [],
		asks = new Set(calls.filter((c) => c.kind === 'ask' && !c.closed).map((c) => c.wish));
	const W = [...tw.W];
	for (const c of calls)
		if (!c.closed && !W.some((w) => w.wish === c.wish)) {
			const w = wishes.find((w) => w.wish === c.wish);
			if (w) W.push(w);
		}
	const shown = new Set(W.map((w) => w.wish)),
		st = (t.steps || []).map((s, i) => ({ ...s, i })),
		sx = new Map<string, (Step & { i: number })[]>(),
		unplanned: (Step & { i: number })[] = [];
	// Steps (6lozd 1): each Plan row under the first wish it cites that this column shows.
	for (const s of st) {
		const h = s.wishes.find((id) => shown.has(id));
		if (h) (sx.get(h) || sx.set(h, []).get(h)!).push(s);
		else unplanned.push(s);
	}
	const many = W.length > 1;
	const ans = new Set(calls.filter((c) => answered(c, pending)).map((c) => c.wish));
	const stale = new Set(calls.filter((c) => c.stale).map((c) => c.wish));
	const sec = (w: Wish): Section =>
		stale.has(w.wish)
			? 'settled'
			: waits(w, asks) && !ans.has(w.wish)
				? 'waits'
				: isDone(w)
					? 'settled'
					: 'hand';
	const said = W.filter((w) => w.origin !== 'derived'),
		kids = new Map<string, Wish[]>(said.map((w) => [w.wish, []])),
		top: Wish[] = [];
	const reachOf = (w: Wish) => new Set([...(w.letters || []), ...(w.says || []).map((x) => x.id)]);
	const reach = new Map(said.map((w) => [w.wish, reachOf(w)]));
	for (const w of W) {
		if (w.origin !== 'derived') {
			top.push(w);
			continue;
		}
		const ids = (w.says || []).map((s) => s.id),
			p = said.find((s) => sec(s) === sec(w) && ids.some((id) => reach.get(s.wish)!.has(id)));
		if (p) kids.get(p.wish)!.push(w);
		else top.push(w);
	}
	const row = (w: Wish, k: Section, extra: string[], nested: boolean): LedgerRow => ({
		w,
		sec: k,
		kids: nested ? [] : (kids.get(w.wish) || []).map((x) => row(x, k, [], true)),
		steps: sx.get(w.wish) || [],
		extra
	});
	const sections: Ledger['sections'] = [];
	for (const k of ['waits', 'hand', 'settled'] as Section[]) {
		const rs = top.filter((w) => sec(w) === k);
		if (!rs.length && (k !== 'waits' || !many)) continue;
		const rows = rs.map((w) => row(w, k, tw.extra[w.wish] || [], false));
		sections.push({ k, rows, n: rows.length + rows.reduce((a, r) => a + r.kids.length, 0) });
	}
	return {
		sections,
		unplanned,
		active: st.find((s) => !s.receipt),
		loose: tw.loose
	};
}

// The letters sent from this page that the ledger does not hold yet. A sent letter's id is the ledger letter's whole
// id (the loopback) or its native tail (brnrd.dev answers platform:login:message_id; the loom files it under
// letter:<connector>:<that>). Matched by id alone, wherever routing put it, so a letter rerouted to its wish's
// thread still resolves its pending copy.
export function unechoed(pending: Letter[], ledger: Letter[]): Letter[] {
	if (!pending.length) return pending;
	const have = ledger.map((l) => l.id);
	const left = pending.filter((p) => !have.some((id) => id === p.id || id.endsWith(':' + p.id)));
	return left.length === pending.length ? pending : left;
}
