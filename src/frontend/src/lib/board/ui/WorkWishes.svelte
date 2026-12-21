<script lang="ts">
	import Mark from '../../Mark.svelte';
	import { shownRows } from '../needs.ts';
	import type { WorkWishRow } from '../work.ts';

	let { rows, preview = false }: { rows: WorkWishRow[]; preview?: boolean } = $props();
	const states = {
		working: { label: 'Working', mark: { kind: 'wish', state: 'work' } },
		yours: { label: 'Waiting on you', mark: { place: 'yours' } },
		waiting: { label: 'Waiting', mark: { kind: 'wish', state: 'work' } },
		open: { label: 'Not started', mark: { kind: 'wish', state: 'open' } },
		made: { label: 'Made', mark: { place: 'made' } }
	} as const;
</script>

{#snippet wishLine(w: WorkWishRow['w'], state: WorkWishRow['state'])}
	<span class="wish-mark"><Mark m={states[state].mark} title={states[state].label} /></span>
	<span class="words" title={w.line}>{w.line}</span>
	{#if state === 'made'}<small>made</small>{/if}
	{#if w.needs?.total}<small>{w.needs.met}/{w.needs.total}</small>{/if}
{/snippet}

{#snippet wish({ w, state }: WorkWishRow)}
	{#if w.needs?.rows.length}
		<details data-wish={w.wish} data-wish-state={state}>
			<summary class="wish-row">{@render wishLine(w, state)}</summary>
			<ol>
				{#each shownRows(w.needs.rows) as need (need.n)}
					<li>
						{need.words}
						{#if need.state === 'met'}<small>met</small>
						{:else if need.state === 'proposed'}<small>waits on you</small>{/if}
					</li>
				{/each}
			</ol>
		</details>
	{:else}
		<div class="wish-row" data-wish={w.wish} data-wish-state={state}>
			{@render wishLine(w, state)}
		</div>
	{/if}
{/snippet}

{#if rows.length}
	<div class="wishes">
		{#each preview ? rows.slice(0, 3) : rows as row (row.w.wish)}{@render wish(row)}{/each}
		{#if preview && rows.length > 3}
			<details>
				<summary>+{rows.length - 3} more</summary>
				{#each rows.slice(3) as row (row.w.wish)}{@render wish(row)}{/each}
			</details>
		{/if}
	</div>
{/if}

<style>
	.wishes {
		border-top: 1px dashed #ddd;
		padding: 4px 8px;
	}
	.wish-row {
		display: flex;
		align-items: center;
		gap: 5px;
		font-size: 12px;
	}
	summary.wish-row {
		padding: 0;
		color: inherit;
	}
	summary.wish-row::-webkit-details-marker {
		display: none;
	}
	summary.wish-row small:last-child {
		text-decoration: underline;
	}
	ol {
		margin: 4px 0 6px;
		padding-left: 32px;
		font-size: 12px;
	}
	.wish-mark {
		display: flex;
		flex: none;
	}
	[data-wish-state='working'] .wish-mark :global(svg) {
		color: #3f7d3a !important;
	}
	[data-wish-state='waiting'] .wish-mark :global(svg) {
		color: #8a6a12 !important;
	}
	.words {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		white-space: nowrap;
		text-overflow: ellipsis;
	}
	small,
	summary {
		color: #555;
		font-size: 11px;
	}
	summary {
		cursor: pointer;
		padding: 5px 0;
	}
</style>
