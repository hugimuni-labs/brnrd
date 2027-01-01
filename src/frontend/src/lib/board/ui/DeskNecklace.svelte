<script lang="ts">
	import Mark from '../../Mark.svelte';
	import { label } from '../../marks.ts';
	import { recentMarks } from '../history.ts';
	import { timeline, timelineLetters } from '../timeline.ts';
	import type { Call, Letter, Thread, Wish } from '../types.ts';
	import { board } from './board.svelte.ts';

	let {
		t,
		letters,
		wishes,
		calls,
		onclick
	}: {
		t: Thread;
		letters: Letter[];
		wishes: Wish[];
		calls: Call[];
		onclick: () => void;
	} = $props();
	const b = board();
	const known = $derived(timelineLetters(wishes, letters, b.model?.byId ?? new Map(), calls));
	const recent = $derived(recentMarks(timeline(t, wishes, known, calls, b.pending)));
</script>

<button
	type="button"
	class="necklace"
	{onclick}
	aria-label={'History for ' +
		(t.title || t.id) +
		(recent.length ? ', newest first: ' + recent.map((n) => label(n.mark)).join(', ') : '')}
>
	{#each recent as n (n.id)}
		<span><Mark m={n.mark} /></span>
	{:else}
		History
	{/each}
</button>

<style>
	.necklace {
		display: flex;
		align-items: center;
		min-height: 40px;
		padding: 0;
		border: 0;
		background: none;
		font-size: 16px;
		color: inherit;
		cursor: pointer;
	}
	span {
		display: flex;
		align-items: center;
	}
	span + span::before {
		content: '';
		height: 1px;
		width: 14px;
		background: #9b907e;
	}
</style>
