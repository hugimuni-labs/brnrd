// A call is an open item whose ref is a wish id (board.py calls_of): an ask, or a delivered wish. Both take done/agree
// in one click or correct in the composer, sent as his letter tied to the wish. It collapses once that letter is in
// the ledger (c.closed), or while it is still pending here; nothing else is stored, so a reload shows the same.
import type { Call, Letter, Result, Thread, Wish } from './types.ts';
import type { MarkRef } from '../marks.ts';

export const callKey = (call: Call) => 'call:' + call.wish + ':' + (call.delivery_id ?? '');

type Answer = { verdict: string; at?: string; pending: boolean };

export function answered(c: Call, pending: Letter[]): Answer | null {
	if (c.closed) return { verdict: c.closed.verdict, at: c.closed.at, pending: false };
	const p = pending.find(
		(l) => l.wish === c.wish && l.verdict && (!l.delivery_id || l.delivery_id === c.delivery_id)
	);
	return p ? { verdict: p.verdict!, pending: true } : null;
}

// once per threads array and per calls array: every outline wish asks both, on every sync
const all = new WeakMap<Thread[], Call[]>();
export function callsForThread(thread: Thread, wishes: Wish[], calls: Call[]): Call[] {
	const ids = new Set(wishes.map((w) => w.wish));
	return [
		...new Set([
			...(thread.board?.calls ?? []),
			...calls.filter((c) => ids.has(c.wish) || (c.parent && ids.has(c.parent)))
		])
	];
}

export const allCalls = (threads: Thread[]): Call[] => {
	let c = all.get(threads);
	if (!c) all.set(threads, (c = threads.flatMap((t) => t.board?.calls || [])));
	return c;
};

// The inbox's stack is one counted line ("7 ask you · 19 verdicts wait on you") that unfolds the whole stack on a tap;
// only a card he opened stands while folded (ug2om 1: 12 cards in a 34% box hid the pane; wvut8 1: 7 open asks still
// took the inbox's first screen and sliced its last bar).
type Stack = {
	shown: Call[];
	fold: { asks: number; verdicts: number; answered: number; stale: number } | null;
	// unmarked cards kept behind their own count while the fold is open (his 11986: 290 cards on one tap)
	unmarked: number;
};
export function stack(
	calls: Call[],
	pending: Letter[],
	open: Set<string>,
	unfold: boolean,
	unmark = false
): Stack {
	const stand = (c: Call) => !answered(c, pending) && open.has(c.wish);
	const folded = calls.filter((c) => !stand(c));
	const live = folded.filter((c) => !answered(c, pending));
	const stale = live.filter((c) => c.stale).length;
	const asks = live.filter((c) => c.kind === 'ask').length;
	const behind = (c: Call) => !!c.stale && !answered(c, pending) && !stand(c);
	const tucked = folded.length >= 2 && unfold && !unmark && stale > 0;
	return {
		shown:
			folded.length < 2
				? calls
				: unfold
					? calls.filter((c) => !tucked || !behind(c))
					: calls.filter(stand),
		fold:
			folded.length < 2
				? null
				: {
						asks,
						verdicts: live.length - asks - stale,
						answered: folded.length - live.length,
						stale
					},
		unmarked: tucked ? stale : 0
	};
}

// The letter a press sends. A done on an ask goes as agree: the intake accepts only a delivered wish.
export const verdictLetter = (act: 'done' | 'agree', wish: string) => ({
	body: `${act} &${wish}`,
	wish,
	verdict: 'agree'
});
// A correct click puts the dot on the card; the letter carries verdict=correct while the dot stays (x drops it).
export const armedVerdict = (armed: string | null) =>
	armed ? { wish: armed, verdict: 'correct' } : {};

// An ask's buttons (board-lens rule 3), the set the loom's view/yours gives too (board.py ask_actions): no done. A
// press is one button named by what it does; named choices are a button each that sends its words. Every ask
// has an answer button: `other` after named choices, `reply` alone.
export type AskButton =
	| { kind: 'press'; label: string }
	| { kind: 'choice'; label: string; first: boolean }
	| { kind: 'answer'; label: 'other' | 'reply' };
export function askButtons(c: Pick<Call, 'answered_by' | 'ask_type' | 'choices'>): AskButton[] {
	const choices = c.choices ?? [];
	// An action ask names one button; a reply ask that names several choices shows each, whatever its steps (the
	// 2026-12-15 ask with three choices drew only the first).
	if (c.answered_by === 'press' || (c.ask_type === 'action' && choices.length < 2)) {
		const press = choices[0];
		return [
			...(press ? [{ kind: 'press' as const, label: press }] : []),
			{ kind: 'answer', label: press ? 'other' : 'reply' }
		];
	}
	return [
		...choices.map((label, i) => ({ kind: 'choice' as const, label, first: i === 0 })),
		{ kind: 'answer', label: choices.length ? 'other' : 'reply' }
	];
}

// A card's mark, from the one table: an ask waits for him until answered; a delivery waits to be judged until his
// verdict is in.
export const callMark = (c: Call, answeredYet: boolean): MarkRef =>
	c.kind === 'ask'
		? { kind: 'ask', state: answeredYet ? 'done' : 'open' }
		: { kind: 'delivery', state: answeredYet ? 'done' : 'open' };

// A verdict's result as one strip (rule 8). The kind is the wish result the board model carries, matched by the
// call's delivery_id; only where that record is absent is the kind read from the ref's shape. The ledger records pr,
// ci, file, url, doc, pid and letter, so there is no page kind: a page is a link, a picture is a file or url whose
// ref names an image. ci, pid, letter and unknown kinds have no strip: the sentence is the result.
export type StripKind = 'change' | 'picture' | 'file' | 'link';
export type Strip = { kind: StripKind; label: string; detail: string; ref: string; host?: string };

const WORD: Record<StripKind, string> = {
	change: 'a code change',
	picture: 'a picture',
	file: 'a file',
	link: 'a link'
};
const IMAGE = /\.(?:png|jpe?g|gif|webp|svg)(?:[?#].*)?$/i;

function stripKind(kind: string | undefined, ref: string): StripKind | null {
	if (kind === 'pr') return 'change';
	if (kind === 'file' || kind === 'doc' || kind === 'url')
		return IMAGE.test(ref) ? 'picture' : kind === 'url' ? 'link' : 'file';
	if (kind) return null;
	// no record: the ref's own shape
	if (/^(?:https?:\/\/[^/]+\/[^/]+\/[^/]+\/pull\/\d+|(?:PR )?(?:[\w.-]+\/)?[\w.-]*#\d+$)/.test(ref))
		return 'change';
	if (IMAGE.test(ref)) return 'picture';
	if (/^https?:\/\//.test(ref)) return 'link';
	if (/^[\w./-]+\.\w+$/.test(ref)) return 'file';
	return null;
}

const host = (ref: string) => {
	try {
		return new URL(ref).host;
	} catch {
		return ref;
	}
};

export function strip(call: Call, wishes: Wish[]): Strip | null {
	if (call.kind !== 'verdict') return null;
	const own = wishes.find((w) => w.wish === call.wish)?.results?.filter((r) => r.delivered) ?? [];
	const found =
		own.find((r) => call.delivery_id && r.delivery_id === call.delivery_id) ??
		(call.delivery_id ? undefined : own[own.length - 1]);
	return resultStrip(found, call);
}

export function resultStrip(result?: Result, call?: Call): Strip | null {
	const ref = result?.ref ?? call?.ref ?? '';
	const kind = stripKind(result?.kind, ref);
	if (!kind || !ref) return null;
	const out: Strip = { kind, label: WORD[kind], detail: result?.line ?? call?.result ?? '', ref };
	if (kind === 'link') out.host = host(ref);
	return out;
}
