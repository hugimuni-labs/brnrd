<script lang="ts">
	import type { Letter } from '../types.ts';
	import { byAt } from '../text.ts';
	import Mark from '../../Mark.svelte';
	import { wishState } from '../item.ts';
	import LetterCard from './LetterCard.svelte';
	import DraftComments from './DraftComments.svelte';
	import { board, WINDOW } from './board.svelte.ts';

	let {
		letters,
		col,
		inbox = false,
		// eslint-disable-next-line no-useless-assignment -- a bindable prop, written by the effect below for Column
		hidden = $bindable()
	}: { letters: Letter[]; col: string; inbox?: boolean; hidden?: number } = $props();
	const b = board();
	const tree = $derived.by(() => {
		const sorted = [...letters].sort(byAt);
		const ids = new Set(sorted.map((l) => l.id));
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt as one value
		const replies = new Map<string, Letter[]>();
		const roots: Letter[] = [];
		// each letter's root, and each root's newest letter in its chain (sorted oldest first, so the last one wins)
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt as one value
		const rootOf = new Map<string, string>();
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt as one value
		const newest = new Map<string, number>();
		for (const l of sorted) {
			const parent = l.re && (ids.has(l.re) ? l.re : 'letter:' + l.re);
			if (parent && parent !== l.id && ids.has(parent)) {
				const siblings = replies.get(parent) ?? [];
				siblings.push(l);
				replies.set(parent, siblings);
				rootOf.set(l.id, rootOf.get(parent) ?? parent);
			} else {
				roots.push(l);
				rootOf.set(l.id, l.id);
			}
			newest.set(rootOf.get(l.id)!, Date.parse(l.at));
		}
		return { roots, replies, newest };
	});
	// A reader away from the newest holds the window's first root: a new root arriving then does not unmount the oldest
	// one above him (Safari keeps no scroll anchor). Back at the newest, the hold lets go and the window moves on.
	let held: string | null = null;
	// The conversation mounts its newest roots only (board.shown), widened back to a letter landed on (board.reach).
	const start = $derived.by(() => {
		const { roots } = tree;
		if (!inbox) return 0;
		let from = Math.max(0, roots.length - (b.shown.get(col) ?? WINDOW));
		const reach = b.reach.get(col);
		if (reach) {
			const byId = new Map(letters.map((l) => [l.id, l]));
			let l = byId.get(reach);
			for (let hops = 0; l?.re && hops < 1000; hops++) {
				const up = byId.get(l.re) ?? byId.get('letter:' + l.re);
				if (!up || up === l) break;
				l = up;
			}
			const i = l ? roots.indexOf(l) : -1;
			if (i >= 0) from = Math.min(from, i);
		}
		if (b.away.has(col)) {
			const i = held ? roots.findIndex((r) => r.id === held) : -1;
			if (i >= 0) from = Math.min(from, i);
			// A wider window has an earlier edge. Hold that edge through the next arrival.
			held = roots[from]?.id ?? null;
		} else held = null;
		return from;
	});
	$effect(() => void (hidden = start));
	// Beside the window, any older root whose chain has a letter newer than the window's edge: a reply today to a
	// letter weeks back is mounted, nested where it belongs.
	const mounted = $derived.by(() => {
		const { roots, newest } = tree;
		if (!start) return roots;
		const edge = Date.parse(roots[Math.min(start, roots.length - 1)].at);
		return roots.filter((r, i) => i >= start || (newest.get(r.id) ?? 0) >= edge);
	});
</script>

{#snippet branch(l: Letter, seen: Set<string>)}
	{#if !seen.has(l.id)}
		{@const replies = tree.replies.get(l.id) ?? []}
		<LetterCard {l} {col} {inbox} />
		{#if l.draft_comments?.length || replies.length || (inbox && l.person && l.wishes?.length)}
			<div class="outline-children">
				{#if l.draft_comments?.length}<DraftComments comments={l.draft_comments} />{/if}
				{#if inbox && l.person}
					{#each new Map((l.wishes ?? []).map((w) => [w.wish, w])).values() as w (w.wish)}
						<button class="outline-row" type="button" onclick={() => b.openThing(w.wish)}
							><Mark m={{ kind: 'wish', state: wishState(w) }} /> became: {w.line}</button
						>
					{/each}
				{/if}
				{#each replies as reply (reply.id)}
					{@render branch(reply, new Set([...seen, l.id]))}
				{/each}
			</div>
		{/if}
	{/if}
{/snippet}

{#each mounted as l (l.id)}
	<div class:outline-loose={!inbox && !l.re}>
		{@render branch(l, new Set())}
	</div>
{/each}
