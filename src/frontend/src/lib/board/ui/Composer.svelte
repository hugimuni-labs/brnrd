<script lang="ts">
	import { board } from './board.svelte.ts';
	import Mark from '../../Mark.svelte';
	import DraftComments from './DraftComments.svelte';
	import { untrack } from 'svelte';
	const b = board();
	// the thread on the screen (Board.onScreen), else the conversation
	const target = $derived(b.draftThread ?? b.onScreen ?? undefined);
	let expanded = $state(false);
	let showAll = $state(false);
	const count = $derived(b.draftsHere.length);
	const chosen = $derived(b.draftItems.find((d) => d.id === b.draftId));
	const visible = $derived(showAll ? b.draftsHere : b.draftsHere.slice(-3));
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

<div
	class="write-area"
	onfocusout={(e) => {
		if (!e.currentTarget.contains(e.relatedTarget as Node)) {
			b.writing = false;
			expanded = showAll = false;
			void b.saveDraft();
		}
	}}
>
	{#if expanded && (count || chosen?.comments?.length)}
		<section class="draft-shelf" aria-label="Unsent drafts">
			{#if count > 3}<button
					type="button"
					class="draft-count"
					onclick={() => (showAll = !showAll)}
					aria-expanded={showAll}>{showAll ? 'Show three' : count + ' drafts'}</button
				>{/if}
			{#each visible as row (row.id)}
				<div class="draft-row">
					<button
						type="button"
						class="draft-pick"
						aria-pressed={row.id === b.draftId}
						onclick={() => b.pickDraft(row)}
					>
						<Mark m={{ kind: 'letter', state: 'draft' }} />
						<span>{row.body.replace(/\s+/g, ' ')}</span>
						{#if row.comments?.length}
							<small
								><Mark m={{ kind: 'letter', state: 'res' }} />
								{row.comments.length}
								{row.comments.length === 1 ? 'comment' : 'comments'}</small
							>
						{/if}
					</button>
					<button
						type="button"
						class="draft-drop"
						aria-label={'Drop draft ' + row.body.slice(0, 40)}
						disabled={b.sendingMessage}
						onclick={() => b.dropDraft(row.id)}>drop</button
					>
				</div>
			{/each}
			{#if chosen?.comments?.length}<DraftComments comments={chosen.comments} />{/if}
		</section>
	{/if}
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
		<label for="say"
			>{b.answering ? 'answer' : target && target !== 'inbox' ? 'in ' + target : 'to brnrd'}</label
		>
		<textarea
			id="say"
			bind:this={ta}
			value={b.draft}
			onfocus={() => {
				b.writing = true;
				expanded = true;
			}}
			placeholder={target && target !== 'inbox' ? 'write in ' + target + '…' : 'write to brnrd…'}
			oninput={(e) => {
				b.force = false;
				b.typeDraft(e.currentTarget.value);
				if (b.draft.includes('&') && !b.beads) void b.wantBeads();
			}}
			onkeydown={(e) => {
				if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
					e.preventDefault();
					b.send();
				}
			}}></textarea>
		{#if count && !expanded}<button
				type="button"
				class="draft-count"
				onclick={() => {
					expanded = true;
					ta?.focus();
				}}>{count} {count === 1 ? 'draft' : 'drafts'}</button
			>{/if}
		{#if b.draft.trim()}<button
				type="button"
				class="keep-draft"
				aria-label="Keep as draft"
				disabled={b.sendingMessage}
				onclick={() => {
					expanded = true;
					void b.saveDraft(true);
					ta?.focus();
				}}>keep <span>as draft</span></button
			>{/if}
		<button disabled={b.sendingMessage}>send</button>
		{#if b.answering}<button
				type="button"
				onclick={() => {
					b.answering = null;
					b.keep();
				}}>cancel</button
			>{/if}
		{#if b.sendError}<span class="err" role="status">{b.sendError}</span
			>{:else if b.draftNote}<span class="note" role="status">{b.draftNote}</span>{/if}
	</form>
</div>
