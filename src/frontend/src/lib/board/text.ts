// Small readers board.html shared across every surface: colour, times, ids, a letter's quote and refs.
import type { Letter } from './types.ts';

export const hue = (id: string): string => {
	let h = 0;
	for (const c of String(id)) h = (h * 31 + c.charCodeAt(0)) % 360;
	return `hsl(${h} 60% 40%)`;
};

const THREAD_COLOURS = ['#566d35', '#79498a', '#31725e', '#665346', '#58636a'];
export const threadColour = (id: string): string => {
	let hash = 0;
	for (const c of id) hash = (hash * 31 + c.charCodeAt(0)) >>> 0;
	return THREAD_COLOURS[hash % THREAD_COLOURS.length];
};

// '2026-10-27T10:21:00Z' → '10-27 10:21'
export const hm = (at?: string | null): string => (at ? at.slice(5, 16).replace('T', ' ') : '');

export function dur(s: number): string {
	s = Math.max(0, Math.round(s));
	if (s < 60) return `${s}s`;
	if (s < 3600) return `${Math.floor(s / 60)}m${String(s % 60).padStart(2, '0')}s`;
	return `${Math.floor(s / 3600)}h${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}m`;
}

export const secs = (a: string, b: string): number => (Date.parse(b) - Date.parse(a)) / 1000;
export const short = (id: string): string => String(id).split('/').pop()!.split(':').pop()!;
// Cached parts can predate the current wire shape. Missing time stays unknown, never 'now'.
export const time = (at: unknown): string => (typeof at === 'string' ? at : '');
export const dated = <T extends { at?: unknown }>(row: T): boolean => !!time(row.at);
export const byAt = <T extends { at?: unknown; id: string }>(a: T, b: T): number =>
	time(a.at).localeCompare(time(b.at)) || a.id.localeCompare(b.id);

// A Plan row's text without its markdown links and backticks.
export const stepText = (t: string): string =>
	String(t)
		.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
		.replace(/`/g, '');

// A Telegram reply's quote arrives as a leading '> ' block up to the first blank line; or the letter it answers, by re.
export function splitQuote(l: Letter, byId: Map<string, Letter>): [string | null, string] {
	const b = String(l.body ?? '');
	if (b.startsWith('> ')) {
		const i = b.indexOf('\n\n');
		if (i > 0) return [b.slice(2, i), b.slice(i + 2)];
	}
	if (l.person && l.re) {
		const q = byId.get(l.re) || byId.get('letter:' + l.re);
		if (q && q.id !== l.id) return [q.body ?? '', b];
	}
	return [null, b];
}

// &refs, as refs.py reads them: '&' at the start or after a space or an opening bracket, ending on a word character, outside code.
const REF = /(?<![^\s([])&([A-Za-z0-9][\w:/#.-]*\w|[A-Za-z0-9])/g;
export const refTokens = (b: string): string[] => [
	...new Set(
		[
			...String(b || '')
				.replace(/```[\s\S]*?```|`[^`\n]*`/g, '')
				.matchAll(REF)
		].map((m) => m[1])
	)
];

// A bare id is a chip too (wejeb): a wish, a letter, a strand or strand/letter, a board say, a thread. Only these
// shapes, so a plain word never becomes one; a short id ('4954', 'wejeb') still needs its '&'.
const BARE = String.raw`w-[a-z0-9]{12}|letter:[a-z]+:\d+:[\w-]*\w|s-[a-z0-9]{4}-[a-z0-9]{6}(?:\/[a-z0-9]{5})?|board-[a-z0-9]{6,}|thread:[a-z0-9][\w-]*\w`;
const CHIP = new RegExp(
	String.raw`(^|[\s(\[])&([A-Za-z0-9][\w:\/#.-]*\w|[A-Za-z0-9])|(?<![\w:\/.-])(${BARE})(?![\w\/-])`,
	'g'
);

// A text cut into plain runs and chips; a chip names the bead it opens. board.html did this on escaped HTML;
// here the component renders the runs, so nothing is ever injected.
type Run = { text: string } | { text: string; bead: string; amp: boolean };
export function chips(text: string): Run[] {
	const s = String(text ?? ''),
		out: Run[] = [];
	let last = 0;
	for (const m of s.matchAll(CHIP)) {
		const [all, pre, tok, bare] = m;
		const at = m.index! + (bare ? 0 : pre.length);
		if (at > last) out.push({ text: s.slice(last, at) });
		out.push(
			bare ? { text: bare, bead: bare, amp: false } : { text: '&' + tok, bead: tok, amp: true }
		);
		last = m.index! + all.length;
	}
	if (last < s.length) out.push({ text: s.slice(last) });
	return out;
}

// A person's letter cut at its `&w-<id>` tags: the press that answers an ask posts "B &w-…", and the chat shows the
// tag as a link to the ask, never as raw text. A wish id is `w-` and twelve or more of a-z0-9.
export type AskRun = { text: string } | { text: string; wish: string };
export function askRuns(text: string): AskRun[] {
	const s = String(text ?? ''),
		out: AskRun[] = [];
	let last = 0;
	for (const m of s.matchAll(/(?<![^\s([])&(w-[a-z0-9]{12,})(?![\w-])/g)) {
		if (m.index! > last) out.push({ text: s.slice(last, m.index!) });
		out.push({ text: m[0], wish: m[1] });
		last = m.index! + m[0].length;
	}
	if (last < s.length) out.push({ text: s.slice(last) });
	return out;
}

// Addresses in a message, as runs (his draft-bae96b7f): http and https only, the text kept as written. A message is
// a person's or a body's text, so the component renders the runs as nodes and nothing is ever set as HTML.
// Punctuation that ends a sentence and a closing bracket the address did not open stay outside the link.
export type LinkRun = { text: string; href?: string };
const URL_RE = /(?<![\w@])https?:\/\/[^\s<>"'`]+/gi;
const TRAIL = /[.,;:!?'"’”»*_]$/;
const CLOSE: Record<string, string> = { ')': '(', ']': '[', '}': '{', '>': '<' };
function trimUrl(url: string): string {
	for (;;) {
		const last = url.slice(-1);
		if (TRAIL.test(last)) url = url.slice(0, -1);
		else if (last in CLOSE) {
			const open = CLOSE[last];
			const count = (c: string) => url.split(c).length - 1;
			if (count(last) > count(open)) url = url.slice(0, -1);
			else return url;
		} else return url;
	}
}
// Keep Markdown link labels as text and use the same URL handling as plain messages.
export function markdownLinks(text: string): LinkRun[] {
	const out: LinkRun[] = [];
	let last = 0;
	for (const match of text.matchAll(/\[([^\]\n]+)\]\((https?:\/\/[^\s]+?)\)/gi)) {
		out.push(...links(text.slice(last, match.index)));
		out.push({ text: match[1], href: match[2] });
		last = match.index + match[0].length;
	}
	return [...out, ...links(text.slice(last))];
}
export function links(text: string): LinkRun[] {
	const s = String(text ?? ''),
		out: LinkRun[] = [];
	let last = 0;
	for (const m of s.matchAll(URL_RE)) {
		const url = trimUrl(m[0]);
		// a bare scheme ('https://') is no address
		if (!/^https?:\/\/[^/]/i.test(url)) continue;
		if (m.index! > last) out.push({ text: s.slice(last, m.index!) });
		out.push({ text: url, href: url });
		last = m.index! + url.length;
	}
	if (last < s.length) out.push({ text: s.slice(last) });
	return out;
}

// Inline formatting only: code is opaque, underscores are ordinary text.
export type InlineRun = { text: string; kind: 'text' | 'code' | 'bold' };
// Recognize links as whole units before interpreting their labels. Code is opaque.
export type FormattedRun = InlineRun & { href?: string };
export function formattedRuns(text: string): FormattedRun[] {
	const tokens: FormattedRun[] = [];
	const label = (value: string, href: string) => {
		let pos = 0;
		for (const m of value.matchAll(/`([^`\n]*)`/g)) {
			if (m.index! > pos) tokens.push({ kind: 'text', text: value.slice(pos, m.index), href });
			tokens.push({ kind: 'code', text: m[1], href });
			pos = m.index! + m[0].length;
		}
		if (pos < value.length) tokens.push({ kind: 'text', text: value.slice(pos), href });
	};
	const plain = (value: string) =>
		tokens.push(...links(value).map((r) => ({ ...r, kind: 'text' as const })));
	let pos = 0;
	for (const m of text.matchAll(/`([^`\n]*)`|\[([^\]\n]+)\]\((https?:\/\/[^\s]+?)\)/g)) {
		plain(text.slice(pos, m.index));
		if (m[1] !== undefined) tokens.push({ kind: 'code', text: m[1] });
		else label(m[2], m[3]);
		pos = m.index! + m[0].length;
	}
	plain(text.slice(pos));
	// Pair emphasis across link boundaries; code contributes opaque placeholders.
	const visible = tokens
		.map((r) => (r.kind === 'code' ? '\ufffc'.repeat(r.text.length) : r.text))
		.join('');
	const bold = [...visible.matchAll(/\*\*(?=\S)([^\n]*?\S)\*\*/g)].map((m) => [
		m.index!,
		m.index! + m[0].length
	]);
	const out: FormattedRun[] = [];
	let offset = 0;
	for (const token of tokens) {
		const end = offset + token.text.length;
		if (token.kind === 'code') out.push(token);
		else {
			const cuts = new Set([offset, end]);
			for (const [a, b] of bold)
				for (const cut of [a, a + 2, b - 2, b]) if (cut > offset && cut < end) cuts.add(cut);
			const points = [...cuts].sort((a, b) => a - b);
			for (let i = 0; i < points.length - 1; i++) {
				const a = points[i],
					b = points[i + 1];
				if (
					bold.some(([start, end]) => (a >= start && b <= start + 2) || (a >= end - 2 && b <= end))
				)
					continue;
				out.push({
					...token,
					text: token.text.slice(a - offset, b - offset),
					kind: bold.some(([start, end]) => a >= start + 2 && b <= end - 2) ? 'bold' : 'text'
				});
			}
		}
		offset = end;
	}
	return out;
}
