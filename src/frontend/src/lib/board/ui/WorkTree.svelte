<script lang="ts">
	// Work, as the graph. A goal, then its threads. One line: the same tag as a
	// card, then what the thread is doing. A second goal is a dim star at the end.
	// A red ? says this thread has an ask; the ask itself is under asks.
	import Mark from '../../Mark.svelte';
	import type { WorkGroup } from '../focus.ts';
	import { hue } from '../text.ts';

	let {
		groups,
		opened = null,
		onOpen,
		onGoal
	}: {
		groups: WorkGroup[];
		opened?: string | null;
		onOpen: (id: string) => void;
		onGoal: (id: string) => void;
	} = $props();

	const goalOpen = $derived(opened?.startsWith('goal:') ? opened.slice(5) : null);
</script>

<div class="tree" data-work-tree>
	{#each groups as g (g.goal ?? 'none')}
		<div class="wg" class:none={!g.goal}>
			{#if g.goal}
				<button
					type="button"
					class="wg-name"
					class:opened={goalOpen === g.goal}
					data-goal={g.goal}
					onclick={() => g.goal && onGoal(g.goal)}
				>
					<Mark m={{ kind: 'goal', state: 'one' }} />
					{g.goal}
				</button>
			{:else}
				<span>no goal</span>
			{/if}
			<span class="c">{g.threads.length}</span>
		</div>
		<div class="kids">
			{#each g.threads as t (t.id)}
				<div class="tl" class:opened={opened === t.id} data-thread={t.id}>
					<button
						type="button"
						class="chip"
						data-tag={t.id}
						style:--h={hue(t.id)}
						onclick={() => onOpen(t.id)}>{t.id === 'inbox' ? 'conversation' : t.id}</button
					>
					<span class="s">{t.line}</span>
					{#each t.also as name (name)}
						<span class="also"><Mark m={{ kind: 'goal', state: 'one' }} /> {name}</span>
					{/each}
					{#if t.ask}<span class="aq" data-ask><Mark m={{ kind: 'ask', state: 'open' }} /></span
						>{/if}
				</div>
			{/each}
		</div>
	{:else}
		<p class="focus-empty">nothing moving</p>
	{/each}
</div>
