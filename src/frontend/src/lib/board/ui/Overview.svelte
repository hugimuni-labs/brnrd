<script lang="ts">
	// The first column, at every width: the phone's places (Work, Yours, Made). On a desktop it is the left column
	// beside the chat and the picked thread (desk-flow, layout A); on a phone it is the first screen.
	import { tick } from 'svelte';
	import { board } from './board.svelte.ts';
	import PhoneWork from './PhoneWork.svelte';
	import PhonePlaces from './PhonePlaces.svelte';
	import type { PlaceMark } from '../../marks.ts';

	let {
		onCalls,
		onDecision
	}: {
		onCalls: (view: 'goals' | 'needs' | 'ready') => void;
		onDecision: () => void;
	} = $props();
	const b = board();
	let place = $state<PlaceMark>('yours');
	let picked = $state<string | null>(null);
	async function goToYours(key: string) {
		picked = null;
		b.yoursThread = null;
		place = 'yours';
		await tick();
		const item = document.querySelector<HTMLElement>(
			`#overview [aria-label="Yours"] [data-key="${CSS.escape(key)}"]`
		);
		item?.scrollIntoView({ block: 'center' });
		if (item) {
			item.tabIndex = -1;
			item.focus({ preventScroll: true });
		}
	}
</script>

{#snippet decision()}
	{#if !b.demo && b.lists.asks.length}
		<button type="button" class="current-decision" onclick={onDecision}>Current decision</button>
	{/if}
{/snippet}

<!-- the list: it takes the desktop's keys (deskKeys.ts), so it can hold the focus -->
<section class="overview" id="overview" aria-label="overview" tabindex="-1">
	<PhonePlaces bind:place bind:picked {decision} />
	{#if place === 'work'}<PhoneWork
			bind:picked
			{decision}
			onYours={goToYours}
			onGoalDetails={() => onCalls('goals')}
		/>{/if}
</section>

<style>
	.current-decision {
		min-height: 44px;
		min-width: 44px;
		padding-inline: 8px;
		text-decoration: underline;
	}
</style>
