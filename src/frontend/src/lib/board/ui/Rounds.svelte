<script lang="ts">
	// A wish's rounds under its Made row or its Yours card: the accepted round first, then the earlier ones,
	// newest first, each with his replies to it. A round opens the letter that carried the picture or page; a
	// reply opens his letter.
	import { hm } from '../text.ts';
	import { rounds } from '../made.ts';
	import type { Wish } from '../types.ts';
	import { board } from './board.svelte.ts';

	let { w }: { w: Wish | undefined } = $props();
	const b = board();
	const all = $derived(rounds(w));
	const shown = $derived([
		...all.filter((r) => r.accepted),
		...all.filter((r) => !r.accepted).reverse()
	]);
	const replies = (ref: string) => b.letters.filter((l) => l.person && l.re === ref);
	const clip = (text: string) => (text.length > 80 ? text.slice(0, 79) + '…' : text);
</script>

{#if all.length > 1 || (all.length === 1 && !all[0].accepted)}
	<ol class="rounds" aria-label="Rounds">
		{#each shown as r (r.ref)}
			<li data-round={r.n} class:accepted={r.accepted}>
				<button type="button" onclick={() => b.openThing(r.ref)}
					>round {r.n}{r.accepted ? ' · accepted' : ''} · {hm(r.at)}{r.line
						? ' · ' + clip(r.line)
						: ''}</button
				>
				{#each replies(r.ref) as reply (reply.id)}
					<button
						type="button"
						class="reply"
						data-reply={reply.id}
						onclick={() => b.openThing(reply.id)}>you: {clip(reply.body ?? '')}</button
					>
				{/each}
			</li>
		{/each}
	</ol>
{/if}

<style>
	.rounds {
		list-style: none;
		margin: 4px 0 0;
		padding: 0 0 0 8px;
		border-left: 1px solid #ccc;
		font-size: 12px;
	}
	.rounds li {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		padding: 1px 0;
		color: #555;
	}
	.rounds li.accepted {
		color: inherit;
		font-weight: 600;
	}
	.rounds button {
		min-height: 26px;
		max-width: 100%;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		text-align: left;
	}
	.rounds .reply {
		padding-left: 10px;
		color: #2a5a9a;
		font-weight: 400;
	}
</style>
