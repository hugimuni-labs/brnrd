<script lang="ts">
	// The first column, at every width: the phone's places (Yours, Work, Made). On a desktop it is the left column
	// beside the chat and the picked thread (desk-flow, layout A); on a phone it is the first screen.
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
	$effect(() => {
		if (!b.sheet) b.sheetWish = null;
	});
</script>

{#snippet decision()}
	{#if b.lists.asks.length}
		<button type="button" class="current-decision" onclick={onDecision}>Current decision</button>
	{/if}
{/snippet}

<!-- the list: it takes the desktop's keys (deskKeys.ts), so it can hold the focus -->
<section class="overview" id="overview" aria-label="overview" tabindex="-1">
	<PhonePlaces bind:place bind:picked {decision} />
	{#if place === 'work'}<PhoneWork
			bind:picked
			{decision}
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
