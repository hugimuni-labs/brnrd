import { ancestors, children, type Beads } from './parts.ts';
import { byAt } from './text.ts';
import type { TimelineNode } from './timeline.ts';
import type { Wish } from './types.ts';

export function provenanceGraph(nodes: TimelineNode[], wishes: Wish[]): Beads {
	const byId = new Map(nodes.map((node) => [node.id, node]));
	const byWish = new Map(wishes.map((wish) => [wish.wish, wish]));
	const anchors = new Map<string, string>();
	for (const node of nodes) {
		if (node.wish && (node.id === node.wish || node.id === node.wish + ':ask'))
			anchors.set(node.wish, node.id);
	}
	const attachment = new Map<string, string>();
	const origin = new Map<string, string>();
	for (const wish of wishes) {
		const sources = (wish.says ?? [])
			.map((say) => byId.get(say.id))
			.filter((node): node is TimelineNode => !!node?.letter)
			.sort(byAt);
		if (sources[0]) origin.set(wish.wish, sources[0].id);
		for (const id of [...(wish.letters ?? []), ...sources.slice(1).map((n) => n.id)])
			if (id !== sources[0]?.id) attachment.set(id, wish.wish);
	}

	const graph: Beads = {};
	const sourceLetters = new Set(origin.values());
	for (const node of nodes) {
		const wishId = node.wish ?? '';
		const parentWish = byWish.get(wishId)?.parent ?? '';
		const anchor = anchors.get(wishId);
		const source = origin.get(wishId);
		const letter = node.letter;
		const candidates = letter
			? sourceLetters.has(node.id)
				? []
				: [letter.re, anchors.get(letter.wish ?? attachment.get(node.id) ?? '')]
			: anchor === node.id
				? [
						source === origin.get(parentWish) ? anchors.get(parentWish) : undefined,
						source,
						anchors.get(parentWish)
					]
				: [anchor, node.id.replace(/:(verdict|answered)$/, '')];
		const parent = candidates.find((id) => id && id !== node.id && byId.has(id));
		graph[node.id] = [parent ?? null, null, null, node.at, node.line];
	}
	return graph;
}

export function provenanceTrail(graph: Beads, selected: string) {
	const parents = ancestors(graph, selected).map(({ id }) => id);
	const visible = new Set([selected, ...parents]);
	const edges = parents.map((from, i) => ({
		from,
		to: i === 0 ? selected : parents[i - 1],
		ancestor: true,
		split: false
	}));
	const queue = [selected];
	for (const from of queue) {
		const next = children(graph, from).filter((id) => !visible.has(id));
		for (const to of next) {
			visible.add(to);
			queue.push(to);
			edges.push({ from, to, ancestor: false, split: next.length > 1 });
		}
	}
	return { visible, edges, origin: parents.at(-1), parents: new Set(parents) };
}
