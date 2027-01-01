// A picked chain with unrelated items between its nodes (trace-fold): each run of items that lie between two kept
// items folds into one 'N hidden' row, as a reply in the conversation folds what lies under it (board-lens row 6).
// Runs before the first kept item and after the last stay as they are; a run whose key is in `open` stays open.
export type FoldPiece<T> = { item: T } | { fold: string; items: T[] };

export function foldBetween<T>(
	items: readonly T[],
	keep: (item: T) => boolean,
	key: (item: T) => string,
	open: ReadonlySet<string> = new Set(),
	// A focused Desk trace also folds the unrelated prefix and suffix.
	includeEnds = false
): FoldPiece<T>[] {
	const first = items.findIndex(keep);
	const last = items.findLastIndex(keep);
	const pieces: FoldPiece<T>[] = [];
	let run: T[] = [];
	const flush = () => {
		if (!run.length) return;
		const id = key(run[0]);
		if (open.has(id)) pieces.push(...run.map((item) => ({ item })));
		else pieces.push({ fold: id, items: run });
		run = [];
	};
	items.forEach((item, i) => {
		if ((includeEnds || (i > first && i < last)) && !keep(item)) return void run.push(item);
		flush();
		pieces.push({ item });
	});
	flush();
	return pieces;
}
