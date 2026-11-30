<script lang="ts">
	// The activity line under the composer: the newest ledger event (a delivery, his verdict, an ask, a merge). ▴ opens
	// the list, newest first; ▾ closes it. A mark-less line with a wish opens that wish.
	import { activityLine } from '../overview.ts';
	import { board } from './board.svelte.ts';
	const b = board();
	const events = $derived(b.model?.activity ?? []);
	let open = $state(false);
</script>

{#if events.length}
	<div id="activity" class:open>
		{#if open}
			<ol>
				{#each events as e, i (i)}<li>
						{#if e.wish}<button type="button" onclick={() => b.openThing(e.wish!)}
								>{activityLine(e)}</button
							>{:else}{activityLine(e)}{/if}
					</li>{/each}
			</ol>
		{/if}
		<div class="act-line">
			<span class="dim">· {activityLine(events[0])}</span>
			<button
				type="button"
				aria-expanded={open}
				aria-label={open ? 'close the activity list' : 'open the activity list'}
				onclick={() => (open = !open)}>{open ? '▾' : '▴'}</button
			>
		</div>
	</div>
{/if}
