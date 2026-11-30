<script lang="ts">
	import type { Letter } from '../types.ts';
	import { byAt } from '../text.ts';
	import Mark from '../../Mark.svelte';
	import { wishState } from '../item.ts';
	import LetterCard from './LetterCard.svelte';
	import DraftComments from './DraftComments.svelte';
	import { board } from './board.svelte.ts';

	let {
		letters,
		col,
		inbox = false
	}: { letters: Letter[]; col: string; inbox?: boolean } = $props();
	const b = board();
	const tree = $derived.by(() => {
		const sorted = [...letters].sort(byAt);
		const ids = new Set(sorted.map((l) => l.id));
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt as one value
		const replies = new Map<string, Letter[]>();
		const roots: Letter[] = [];
		for (const l of sorted) {
			const parent = l.re && (ids.has(l.re) ? l.re : 'letter:' + l.re);
			if (parent && parent !== l.id && ids.has(parent)) {
				const siblings = replies.get(parent) ?? [];
				siblings.push(l);
				replies.set(parent, siblings);
			} else roots.push(l);
		}
		return { roots, replies };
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

{#each tree.roots as l (l.id)}
	<div class:outline-loose={!inbox && !l.re}>
		{@render branch(l, new Set())}
	</div>
{/each}
