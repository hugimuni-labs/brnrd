<script lang="ts">
	import Mark from '../../Mark.svelte';
	import { kindWord, label } from '../../marks.ts';
	import { resultStrip } from '../calls.ts';
	import { timeline } from '../timeline.ts';
	import { timeLabel } from '../youandme.ts';
	import type { Call, Letter, Thread, Wish } from '../types.ts';
	import Ref from './Ref.svelte';
	import ResultStrip from './ResultStrip.svelte';
	import { board } from './board.svelte.ts';

	let {
		t,
		wishes,
		letters,
		calls
	}: {
		t: Thread;
		wishes: Wish[];
		letters: Letter[];
		calls: Call[];
	} = $props();
	const b = board();
	const known = $derived.by(() => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- assembled as one value
		const ids = new Set(letters.map((l) => l.id));
		for (const w of wishes) {
			for (const id of w.letters ?? []) ids.add(id);
			for (const { id } of w.says ?? []) ids.add(id);
		}
		return [...ids].flatMap((id) => {
			const l = b.model?.byId.get(id) ?? letters.find((l) => l.id === id);
			return l ? [l] : [];
		});
	});
	const nodes = $derived(timeline(t, wishes, known, calls, b.pending));
</script>

<ol class="timeline" aria-label="Thread history">
	{#each nodes as n (n.id)}
		{#if 'news' in n}
			<li class="news">
				<Mark m={{ kind: 'letter', state: 'loom' }} />
				<span>{n.line}</span>
				<time datetime={n.at}>{timeLabel(n.at, b.now)}</time>
			</li>
		{:else}
			{@const result = resultStrip(n.result, n.call?.kind === 'verdict' ? n.call : undefined)}
			<li
				class="thread-node"
				class:outline-wish={!!n.wish}
				class:highlight={b.highlight === (n.item ?? n.id)}
				data-letter={n.letter?.id}
				data-wish={n.wish}
				data-item={n.item}
			>
				<Mark m={n.mark} />
				<div class="node">
					<div class="meta">
						<span
							>{n.mark.kind === 'ask' && n.mark.state === 'done'
								? 'ask answered'
								: n.mark.kind === 'verdict'
									? label(n.mark)
									: kindWord(n.mark.kind)}</span
						>
						{#if n.at}<time datetime={n.at}>{timeLabel(n.at, b.now)}</time>{/if}
					</div>
					{#if n.letter && (n.line.length > 200 || n.line.split('\n').length > 3)}
						<details>
							<summary>{n.line.split('\n')[0].slice(0, 100)}…</summary>
							<p>{n.line}</p>
						</details>
					{:else}<p>{n.line}</p>{/if}
					{#if result}
						{#if result.kind === 'link'}
							<ResultStrip strip={result} />
						{:else}
							<div class="timeline-result" data-result={result.kind}>
								<b>{result.label}</b>
								{#if result.kind === 'picture' && /^https?:/.test(result.ref)}
									<img src={result.ref} alt={result.detail || result.label} />
								{/if}
								<Ref ref={result.ref} />
							</div>
						{/if}
					{/if}
					{#if n.call}
						{@const call = n.call}
						<div class="actions">
							{#if call.kind === 'ask'}
								<button
									type="button"
									data-act="answer"
									onclick={() => b.startPhoneAnswer(call.wish)}>answer</button
								>
							{:else}
								<button
									type="button"
									data-act="agree"
									disabled={b.sending.has(call.wish)}
									onclick={() => b.answer(call.wish, 'agree', call.delivery_id)}>agree</button
								>
								<button
									type="button"
									data-act="correct"
									onclick={() => b.answer(call.wish, 'correct', call.delivery_id)}>correct</button
								>
							{/if}
						</div>
					{/if}
				</div>
			</li>
		{/if}
	{/each}
</ol>

<style>
	.timeline {
		list-style: none;
		margin: 0;
		padding: 4px 0;
		display: grid;
		gap: 7px;
	}
	.thread-node {
		display: grid;
		grid-template-columns: 16px minmax(0, 1fr);
		gap: 8px;
		align-items: start;
		margin: 0;
	}
	.node {
		border: 1px solid #ddd;
		border-left: 2px solid var(--h);
		padding: 6px 8px;
		overflow-wrap: anywhere;
	}
	.meta,
	.news {
		display: flex;
		gap: 6px;
		align-items: baseline;
		color: #595959;
		font-size: 11px;
	}
	.news {
		border-bottom: 1px solid #ddd;
		padding: 2px 0;
	}
	time {
		margin-left: auto;
		white-space: nowrap;
	}
	p {
		margin: 3px 0 0;
		white-space: pre-wrap;
	}
	.actions {
		display: flex;
		gap: 6px;
		margin-top: 6px;
	}
	.actions button {
		padding: 5px 8px;
		border: 1px solid #aaa;
	}
	.timeline-result {
		display: grid;
		gap: 4px;
		margin-top: 6px;
		padding: 6px;
		border: 1px solid #ddd;
	}
	img {
		display: block;
		width: 100%;
		aspect-ratio: 16 / 9;
		max-height: 45vh;
		object-fit: contain;
	}
</style>
