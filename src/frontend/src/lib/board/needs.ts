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

export function threadRows(wishes: Wish[], thread: string): ThreadRows | null {
	const out: ThreadRows = { met: 0, checked: 0, total: 0, yours: 0, waiting: [] };
	for (const w of wishes) {
		if (w.thread !== thread || w.verdict || !w.needs) continue;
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
