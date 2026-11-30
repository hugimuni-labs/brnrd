<script lang="ts">
	import { board } from './board.svelte.ts';
	import { untrack } from 'svelte';
	const b = board();
	// the thread on the screen (Board.onScreen), else the conversation
	const target = $derived(b.onScreen ?? undefined);
	let ta: HTMLTextAreaElement | undefined = $state();
	// Focus on the press that starts an answer or a correction, never on a draft restored with the page.
	let pressed = untrack(() => b.focusAsk);
	$effect(() => {
		const n = b.focusAsk;
		if (n === pressed || !ta) return;
		pressed = n;
		ta.focus();
		ta.setSelectionRange(ta.value.length, ta.value.length);
	});
</script>

{#if b.refs.length}<div id="refs">
		<span class="dim">refs</span>
		{#each b.refs as r (r.t)}{#if r.id}<button
					type="button"
					class="ref"
					onclick={() => b.openThing(r.id!)}
					>&{r.t} is {r.id}{#if b.missed === r.id}
						· not on the board{/if}</button
				>{:else}<span class="ref miss" title="the loom will send it unlinked and tell the thread"
					>&{r.t} · not in the ledger</span
				>{/if}{/each}
	</div>{/if}
<form
	id="compose"
	onsubmit={(e) => {
		e.preventDefault();
		b.send();
	}}
>
	<label for="say">{b.answering ? 'answer' : target ? 'in ' + target : 'to brnrd'}</label>
	<textarea
		id="say"
		bind:this={ta}
		bind:value={b.draft}
		onfocus={() => (b.writing = true)}
		onblur={() => (b.writing = false)}
		placeholder={target ? 'write in ' + target + '…' : 'write to brnrd…'}
		oninput={() => {
			b.force = false;
			b.keep();
			if (b.draft.includes('&') && !b.beads) void b.wantBeads();
		}}
		onkeydown={(e) => {
			if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
				e.preventDefault();
				b.send();
			}
		}}></textarea>
	<button disabled={b.sendingMessage}>send</button>
	{#if b.answering}<button
			type="button"
			onclick={() => {
				b.answering = null;
				b.keep();
			}}>cancel</button
		>{/if}
	{#if b.sendError}<span class="err">{b.sendError}</span>{/if}
</form>
