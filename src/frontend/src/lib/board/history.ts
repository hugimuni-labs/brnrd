import { provenanceTrail } from './provenance.ts';
import type { Beads } from './parts.ts';
import type { TimelineNode, timeline } from './timeline.ts';
import type { Wish } from './types.ts';

export function recentMarks(events: ReturnType<typeof timeline>) {
	return events
		.filter((event): event is TimelineNode => 'mark' in event)
		.slice(-6)
		.reverse();
}

type Consequence = { node: TimelineNode; reason: string; possible: boolean };
type Source = { possible: boolean; words: string };

// A reply chain alone does not attribute every later delivery to every letter in the
// chain. Attribute work only through recorded citations, requirements and rewrites.
// A dependency belongs to the blocked wish, never to the author's literal words.
export function historyLinks(nodes: TimelineNode[], wishes: Wish[]) {
	const sources = new Map<string, Map<string, Source>>();
	const followed = new Map<string, Consequence[]>();
	const sourceStatus = new Map<string, string>();
	const related = new Map<string, Set<string>>();
	const onPage = new Map(nodes.filter((n) => n.letter).map((n) => [n.id, n.at]));
	const byWish = new Map(wishes.map((w) => [w.wish, w]));
	for (const w of wishes) {
		const links = new Map<string, Source>();
		for (const s of w.says ?? []) {
			if (!links.has(s.id) || s.cites !== 'unplaced')
				links.set(s.id, {
					possible: s.cites === 'unplaced',
					words: s.cites === 'span' ? s.quote : ''
				});
		}
		for (const v of w.versions ?? [])
			for (const id of v.letters) links.set(id, { possible: false, words: v.line });
		for (const r of w.needs?.rows ?? [])
			if (r.letter && !links.has(r.letter)) links.set(r.letter, { possible: false, words: w.line });
		sources.set(w.wish, links);
	}

	for (const node of nodes) {
		if (!node.wish || !(node.mark.kind === 'delivery' || node.askStatus)) continue;
		const w = byWish.get(node.wish);
		const parent = w?.parent ?? node.call?.parent;
		const direct = sources.get(node.wish) ?? new Map<string, Source>();
		const links = new Map(parent ? sources.get(parent) : undefined);
		for (const [id, source] of direct) links.set(id, source);
		if (node.askLetter) links.set(node.askLetter, { possible: false, words: 'Request' });
		const known = new Set<string>();
		for (const [id, source] of links) {
			const at = onPage.get(id);
			if (at === undefined) continue;
			// A later correction can mention the same wish but cannot be the
			// source of an earlier revision.
			if (node.at && at > node.at && id !== node.askLetter) {
				links.delete(id);
				continue;
			}
			known.add(id);
			const dependency = !direct.has(id) && id !== node.askLetter;
			const reason = dependency
				? 'Needed for ' + (node.call?.blocks || byWish.get(parent ?? '')?.line || 'related work')
				: source.words || w?.line || 'Linked work';
			const list = followed.get(id) ?? [];
			list.push({ node, reason, possible: source.possible });
			followed.set(id, list);
		}
		related.set(node.id, known);
		if (!links.size) sourceStatus.set(node.id, 'Source unknown');
		else if (known.size < links.size) sourceStatus.set(node.id, 'Source unavailable');
		else if ([...links.values()].some((s) => s.possible))
			sourceStatus.set(node.id, 'Possible source');
	}
	// A new commitment may have no result or dependency yet. Its own
	// recorded sources still lead to the wish and the requirements.
	for (const node of nodes) {
		if (!node.wish || node.id !== node.wish) continue;
		for (const [id, source] of sources.get(node.wish) ?? []) {
			if (!onPage.has(id)) continue;
			const list = followed.get(id) ?? [];
			if (
				list.some(
					(i) => i.node.wish === node.wish || byWish.get(i.node.wish ?? '')?.parent === node.wish
				)
			)
				continue;
			list.push({ node, reason: 'Linked work', possible: source.possible });
			followed.set(id, list);
			const known = related.get(node.id) ?? new Set<string>();
			known.add(id);
			related.set(node.id, known);
		}
	}
	return { followed, sourceStatus, related };
}

// A timeline graph stores one parent. Keep other recorded sources and exact
// revisions visible too, without turning a sibling result into a second event.
export function historyTrail(
	graph: Beads,
	selected: string,
	links: ReturnType<typeof historyLinks>,
	nodes: TimelineNode[]
) {
	const trail = provenanceTrail(graph, selected);
	const replaces = nodes.find((n) => n.id === selected)?.result?.replaces;
	if (replaces) trail.visible.add(replaces);
	for (const id of links.related.get(selected) ?? []) trail.visible.add(id);
	for (const { node } of links.followed.get(selected) ?? []) trail.visible.add(node.id);
	for (const n of nodes) {
		if (
			n.letter?.delivery_id === selected ||
			n.letter?.delivery_receipt === selected ||
			(replaces && (n.letter?.delivery_id === replaces || n.id === replaces + ':verdict'))
		)
			trail.visible.add(n.id);
	}
	return trail;
}
