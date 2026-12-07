import type { Need, Wish } from './types.ts';

// A thread's requirement rows, summed over the wishes it still holds open (his 12736: rows as x/y where the wish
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

// What one letter changed on a wish (his 12798): the rows it added, the old rows those rewrote, and whether it said the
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

// One letter's change, in words: 'said it · added rows 1 (now 4), 7, 8 · rewrote row 2 as 5 · new headline'.
export function changeLine(c: LetterChange): string {
	const parts: string[] = [];
	if (c.said) parts.push('said it');
	if (c.added.length)
		parts.push(
			`added row${c.added.length > 1 ? 's' : ''} ` +
				c.added.map(([n, now]) => (now ? `${n} (now ${now})` : `${n}`)).join(', ')
		);
	for (const [old, row] of c.rewrote) parts.push(`rewrote row ${old} as ${row}`);
	if (c.headline) parts.push('new headline');
	return parts.length ? parts.join(' · ') : 'asked nothing new';
}

// What the thread page has picked (his 12809): a row of a wish, or a letter. Each lights what it touched.
export type Pick = { kind: 'row'; wish: string; n: number } | { kind: 'letter'; letter: string };

// A row and the rows it rewrote, newest first: row 4, then row 1 it replaced, and so on back.
export function rowChain(rows: Need[], row: Need): Need[] {
	const out = [row];
	for (let cur = row; ; ) {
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
