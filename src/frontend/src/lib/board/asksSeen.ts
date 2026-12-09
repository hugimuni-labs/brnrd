// Which ask pops above the write box as new. An ask pops once per page life: the seen set only grows, so an ask that
// drops out of one model and returns in the next is not new. The first whole model (seen = null) only seeds the set.
export type SeenAsk = { wish: string; at: string };

export function nextPop(
	seen: ReadonlySet<string> | null,
	asks: readonly SeenAsk[]
): { pop: string | null; seen: Set<string> } {
	const next = new Set(seen ?? []);
	for (const a of asks) next.add(a.wish);
	if (!seen) return { pop: null, seen: next };
	let pop: SeenAsk | null = null;
	for (const a of asks) {
		if (seen.has(a.wish)) continue;
		if (!pop || Date.parse(a.at) > Date.parse(pop.at)) pop = a;
	}
	return { pop: pop?.wish ?? null, seen: next };
}
