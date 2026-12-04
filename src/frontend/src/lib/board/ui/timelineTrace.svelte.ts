import type { Beads } from '../parts.ts';
import { provenanceTrail } from '../provenance.ts';

export const gutterWidth = 28;

export class TimelineTrace {
	selected = $state<string | null>(null);
	hasLinks = $derived.by(() => Object.values(this.graph()).some(([parent]) => parent !== null));
	trail = $derived.by(() => {
		const graph = this.graph();
		return this.selected && graph[this.selected] ? provenanceTrail(graph, this.selected) : null;
	});

	constructor(private graph: () => Beads) {}

	toggle(id: string) {
		this.selected = this.selected === id ? null : id;
	}
}
