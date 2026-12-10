import type { Letter, Need, Wish } from './types.ts';
import { personLabel } from './sides.ts';

// A thread's requirement rows, summed over the wishes it still holds open (12736: rows as x/y where the wish
// belongs). A met row is checked when the loom verified its ref, else it was met on someone's word.
export type ThreadRows = {
	met: number;
	checked: number;
	total: number;
	// proposed rows wait on the person's word: the count that is theirs
	yours: number;
	waiting: (Need & { wish: string })[];
};

// thread null: every thread's open wishes, the Work tab's total
export function threadRows(wishes: Wish[], thread: string | null): ThreadRows | null {
	const out: ThreadRows = { met: 0, checked: 0, total: 0, yours: 0, waiting: [] };
	for (const w of wishes) {
		if ((thread !== null && w.thread !== thread) || w.verdict || !w.needs) continue;
		out.met += w.needs.met;
		out.checked += w.needs.checked ?? 0;
		out.total += w.needs.total;
		out.yours += w.needs.proposed;
		for (const row of w.needs.rows)
			if (row.state === 'open' || row.state === 'proposed')
				out.waiting.push({ ...row, wish: w.wish });
	}
	return out.total ? out : null;
}

// What a delivery left for later (--not-yet), in the rows' own words, each cut to one short line; a number the
// board does not hold stays a number.
export function leftFor(w: Wish | undefined, ns: number[], width = 60): string {
	const byN = new Map((w?.needs?.rows ?? []).map((row) => [row.n, row]));
	return ns
		.map((n) => {
			const words = byN.get(n)?.words.split('\n')[0];
			if (!words) return `row ${n}`;
			return words.length > width ? words.slice(0, width - 1).trimEnd() + '…' : words;
		})
		.join('; ');
}

// One wish's rows, for its line in the thread's ledger.
export function wishRowsTitle(w: Wish): string {
	const n = w.needs;
	if (!n) return '';
	const word = n.met - (n.checked ?? 0);
	return [
		`${n.met} of ${n.total} rows met (${n.checked ?? 0} checked, ${word} on word)`,
		...n.rows
			.filter((row) => row.state === 'open' || row.state === 'proposed')
			.map((row) => `${row.n}. [${row.state}] ${row.words}`)
	].join('\n');
}

export function rowsTitle(r: ThreadRows): string {
	const word = r.met - r.checked;
	const head = `${r.met} of ${r.total} rows met (${r.checked} checked, ${word} on word)`;
	return [head, ...r.waiting.map((row) => `${row.n}. [${row.state}] ${row.words}`)].join('\n');
}

// What one letter changed on a wish (12798): the rows it added, the old rows those rewrote, and whether it said the
// wish or set a new headline. A letter stamped onto the wish that did none of these asked nothing new of it.
export type LetterChange = {
	wish: string;
	// rows it added, a later rewrite of one beside it: [n, the row that rewrote it]
	added: [number, number | undefined][];
	// rows of another letter's that this letter's rows rewrote: [old, new]
	rewrote: [number, number][];
	headline: boolean;
	said: boolean;
};

export function letterChanges(wishes: Wish[]): Map<string, LetterChange[]> {
	const out = new Map<string, LetterChange[]>();
	const of = (letter: string, wish: string) => {
		const list = out.get(letter) ?? [];
		let c = list.find((x) => x.wish === wish);
		if (!c) {
			c = { wish, added: [], rewrote: [], headline: false, said: false };
			list.push(c);
			out.set(letter, list);
		}
		return c;
	};
	for (const w of wishes) {
		(w.versions ?? []).forEach((v, i) => {
			for (const letter of v.letters) {
				const c = of(letter, w.wish);
				if (i === 0) c.said = true;
				else c.headline = true;
			}
		});
		const rows = w.needs?.rows ?? [];
		for (const row of [...rows].sort((a, b) => a.n - b.n)) {
			if (!row.letter) continue;
			const c = of(row.letter, w.wish);
			const old = rows.find((o) => o.by_row === row.n);
			if (old && old.letter === row.letter) continue;
			if (old) c.rewrote.push([old.n, row.n]);
			else c.added.push([row.n, row.state === 'changed' ? row.by_row : undefined]);
		}
		for (const say of w.says ?? []) of(say.id, w.wish);
	}
	return out;
}

// The rows on screen, numbered 1 to n in the ledger's order (12824): a rewritten or dropped row keeps its ledger
// number only inside the history of the row that replaced it.
export function shownRows(rows: Need[]): Need[] {
	return rows
		.filter((r) => r.state !== 'changed' && r.state !== 'dropped')
		.sort((a, b) => a.n - b.n);
}

// A ledger row's number on screen: the shown row it is now, following its rewrites; null once dropped.
export function screenNumber(rows: Need[]): (n: number) => number | null {
	const shown = new Map(shownRows(rows).map((r, i) => [r.n, i + 1]));
	const by = new Map(rows.map((r) => [r.n, r]));
	return (n) => {
		const seen = new Set<number>();
		for (let r = by.get(n); r && !seen.has(r.n); r = r.by_row ? by.get(r.by_row) : undefined) {
			seen.add(r.n);
			if (shown.has(r.n)) return shown.get(r.n)!;
		}
		return null;
	};
}

const list = (word: string, ns: number[]) =>
	`${word} row${ns.length > 1 ? 's' : ''} ${ns.join(', ')}`;

// One letter's change, in the screen's numbers: 'said it · added rows 1, 2 · reworded row 3 · new headline'. A row
// it added that a later letter reworded or dropped says so; a row with no screen number is counted, not numbered.
export function changeLine(c: LetterChange, at: (n: number) => number | null = (n) => n): string {
	const parts: string[] = [];
	if (c.said) parts.push('said it');
	const added = c.added.map(([n, since]) => ({ d: at(n), since }));
	const kept = added.filter((a) => a.d !== null && !a.since).map((a) => a.d!);
	const moved = added.filter((a) => a.d !== null && a.since).map((a) => a.d!);
	const gone = added.filter((a) => a.d === null).length;
	if (kept.length) parts.push(list('added', kept));
	if (moved.length) parts.push(list('added', moved) + ', reworded since');
	if (gone) parts.push(`added ${gone === 1 ? 'a row' : gone + ' rows'} since dropped`);
	const reworded = c.rewrote.map(([, row]) => at(row)).filter((d): d is number => d !== null);
	if (reworded.length) parts.push(list('reworded', reworded));
	if (c.headline) parts.push('new headline');
	return parts.length ? parts.join(' · ') : 'asked nothing new';
}

// What the thread page has picked (12809): a row of a wish, or a letter. Each lights what it touched.
export type Pick = { kind: 'row'; wish: string; n: number } | { kind: 'letter'; letter: string };

// A row and the rows it rewrote, newest first: row 4, then row 1 it replaced, and so on back.
export function rowChain(rows: Need[], row: Need): Need[] {
	const out = [row];
	for (let cur = row; ;) {
		const old = rows.find((o) => o.by_row === cur.n && !out.includes(o));
		if (!old) return out;
		out.push(old);
		cur = old;
	}
}

// The letters behind a row: the one that wrote it and those of every row it rewrote.
export function rowLetters(rows: Need[], row: Need): Set<string> {
	return new Set(rowChain(rows, row).flatMap((r) => (r.letter ? [r.letter] : [])));
}

// What a row's story says for one of its letters (his draft-5c4ef2e4): who wrote it, when, and its first words. The
// page holds a thread's letters and the conversation's newest; a row's letter is often his, in the conversation, so
// the beads (every letter's sender, time and label) answer for the rest. Null until either knows it: never the raw id.
export type RowLetter = { from: string; at: string | null; words: string };
type Bead = [string | null, string | null, string | null, string | null, string];
export function rowLetter(
	id: string,
	held: Letter | undefined,
	bead: Bead | undefined,
	names?: Record<string, string>,
	width = 40
): RowLetter | null {
	const clip = (s: string) => (s.length > width ? s.slice(0, width - 1).trimEnd() + '…' : s);
	if (held) {
		// the letter's own first words: a quoted line is someone else's
		const lines = (held.body ?? '').split('\n').filter((l) => l.trim());
		const body = (lines.find((l) => !l.trimStart().startsWith('>')) ?? lines[0] ?? '').trim();
		return {
			from: held.notice ? 'loom' : personLabel(held.from, names),
			at: held.at || null,
			words: clip(body)
		};
	}
	if (!bead) return null;
	// the loom cuts a bead's label at 80 characters with no mark: a label that long was cut, so it ends in one
	const label = bead[4].trim();
	return {
		from: bead[2] ? personLabel(bead[2], names) : '',
		at: bead[3],
		words: label.length >= width ? label.slice(0, width - 1).trimEnd() + '…' : label
	};
}
