<script lang="ts">
	// The switch that replaces the band, and the two lists it opens. Both lists
	// are the one card. The pressed position is black. A tap on work is the way
	// back. Counts are the lengths of these arrays.
	import Mark from '../../Mark.svelte';
	import CallCard from './CallCard.svelte';
	import { strip } from '../calls.ts';
	import type { FocusCard, Place } from '../focus.ts';
	import type { Wish } from '../types.ts';

	let {
		place,
		work,
		asks,
		judge,
		wishes = [],
		fresh = false,
		onPlace,
		onPick,
		onWrite,
		onTag,
		onStrip,
		onOpen
	}: {
		place: Place;
		work: number;
		asks: FocusCard[];
		judge: FocusCard[];
		wishes?: Wish[];
		fresh?: boolean;
		onPlace: (place: Place) => void;
		onPick: (card: FocusCard) => void;
		onWrite: (card: FocusCard) => void;
		onTag: (card: FocusCard) => void;
		onStrip: (card: FocusCard) => void;
		onOpen: (card: FocusCard) => void;
	} = $props();

	const items = $derived(place === 'asks' ? asks : place === 'judge' ? judge : []);
</script>

<nav class="sw" aria-label="work, asks, to judge" data-focus-switch>
	<button
		type="button"
		data-place="work"
		data-count={work}
		aria-pressed={place === 'work'}
		class:on={place === 'work'}
		onclick={() => onPlace('work')}
	>
		<b>work</b>
		<span class="w">{work} moving</span>
	</button>
	<button
		type="button"
		data-place="asks"
		data-count={asks.length}
		aria-pressed={place === 'asks'}
		class:on={place === 'asks'}
		class:hot={asks.length > 0 && place !== 'asks'}
		class:bulge={fresh}
		onclick={() => onPlace('asks')}
	>
		<b><Mark m={{ kind: 'ask', state: 'open' }} /> {asks.length}</b>
		<span class="w">asks</span>
		{#if fresh}<i>new</i>{/if}
	</button>
	<button
		type="button"
		data-place="judge"
		data-count={judge.length}
		aria-pressed={place === 'judge'}
		class:on={place === 'judge'}
		class:hot={judge.length > 0 && place !== 'judge'}
		onclick={() => onPlace('judge')}
	>
		<b><Mark m={{ kind: 'delivery', state: 'open' }} /> {judge.length}</b>
		<span class="w">to judge</span>
	</button>
</nav>
{#if place !== 'work'}
	<div class="fsub" data-focus-order>
		<span>in my order</span>
		<span>{items.length}</span>
	</div>
	<div class="focus-list" data-focus-list>
		{#each items as card (card.call.wish + (card.call.delivery_id ?? ''))}
			<CallCard
				call={card.call}
				thread={card.thread}
				goal={card.goal}
				strip={strip(card.call, wishes)}
				onStrip={() => onStrip(card)}
				onPick={() => onPick(card)}
				onWrite={() => onWrite(card)}
				onTag={() => onTag(card)}
				onOpen={() => onOpen(card)}
			/>
		{:else}
			<p class="focus-empty">{place === 'asks' ? 'no asks' : 'nothing to judge'}</p>
		{/each}
	</div>
{/if}
