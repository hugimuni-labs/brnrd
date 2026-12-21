<script lang="ts">
	import { SvelteMap } from 'svelte/reactivity';
	import Mark from '../../Mark.svelte';
	import { isAsk, wishMark, wishState } from '../item.ts';
	import { shownRows } from '../needs.ts';
	import type { Thread, Wish } from '../types.ts';

	let { wishes, threads }: { wishes: Wish[]; threads: Thread[] } = $props();
	const limit = 5;
	const states = {
		doing: { order: 0, phrase: 'Working on this now' },
		waiting: { order: 1, phrase: 'Waiting' },
		yours: { order: 2, phrase: 'Waiting on you' },
		open: { order: 3, phrase: 'Open' }
	};
	const rows = $derived.by(() => {
		const running = new SvelteMap<string, string>();
		const calls = new SvelteMap<string, string>();
		const byThread = new Map(threads.map((t) => [t.id, t]));
		for (const t of threads) {
			if (t.strands?.some((s) => s.state === 'working')) {
				for (const { wish } of t.opened_for ?? []) running.set(wish, t.id);
			}
			for (const call of t.board?.calls ?? []) {
				if (!call.closed && !call.stale && !call.waits?.startsWith('thread:')) {
					const id = call.parent || call.wish;
					calls.set(
						id,
						call.kind === 'verdict' ? 'Waiting for your review' : 'Waiting on you: ' + call.line
					);
				}
			}
		}
		return wishes
			.filter((w) => w.yours && !isAsk(w) && w.state !== 'delivered' && wishState(w) !== 'done')
			.map((w) => {
				const owner = w.thread ? byThread.get(w.thread) : undefined;
				const doing =
					running.get(w.wish) ??
					(owner?.id !== 'inbox' && owner?.strands?.some((s) => s.state === 'working')
						? owner.id
						: undefined);
				const call = calls.get(w.wish);
				const state: keyof typeof states = doing
					? 'doing'
					: call || w.park === 'person'
						? 'yours'
						: w.park === 'stuck'
							? 'waiting'
							: 'open';
				return {
					w,
					state,
					phrase:
						state === 'yours'
							? call || states.yours.phrase
							: state === 'waiting'
								? w.park_phrase || states.waiting.phrase
								: states[state].phrase,
					thread: doing || w.thread
				};
			})
			.sort(
				(a, b) =>
					states[a.state].order - states[b.state].order ||
					(b.w.at ?? '').localeCompare(a.w.at ?? '')
			);
	});
</script>

{#snippet wishRow({ w, state, phrase, thread }: (typeof rows)[number])}
	<details class="wish-row" class:waiting={state === 'yours'}>
		<summary>
			<span class="marker" aria-hidden="true"><Mark m={wishMark(w)} /></span>
			<span class="words">{w.line}</span>
			{#if w.needs?.total}<small>{w.needs.met}/{w.needs.total}</small>{/if}
			<small class="state">{state}</small>
		</summary>
		<div class="wish-detail">
			<p>{w.line}</p>
			<small
				>{phrase}{thread ? ' · ' + (thread === 'inbox' ? 'Main conversation' : thread) : ''}</small
			>
			{#if w.needs?.rows.length}
				<ol>
					{#each shownRows(w.needs.rows) as need (need.n)}
						<li>
							{need.words}{#if need.state === 'met'}
								<small>met</small>{:else if need.state === 'proposed'}
								<small>waits on you</small>{/if}
						</li>
					{/each}
				</ol>
			{/if}
		</div>
	</details>
{/snippet}

{#if rows.length}
	<section class="wish-strip" aria-labelledby="work-wish-caption">
		<h2 id="work-wish-caption">You asked for</h2>
		{#each rows.slice(0, limit) as row (row.w.wish)}{@render wishRow(row)}{/each}
		{#if rows.length > limit}
			<details class="wish-more">
				<summary><span>+{rows.length - limit} more</span></summary>
				{#each rows.slice(limit) as row (row.w.wish)}{@render wishRow(row)}{/each}
			</details>
		{/if}
	</section>
{/if}

<style>
	h2 {
		margin: 6px 8px;
		color: #595959;
		font-size: 11px;
		font-weight: 400;
	}
	.wish-row > summary {
		display: flex;
		align-items: center;
		gap: 4px;
		min-height: 33px;
		padding: 0 5px;
		cursor: pointer;
		list-style: none;
	}
	.wish-row > summary::-webkit-details-marker {
		display: none;
	}
	.wish-row {
		border-bottom: 1px solid #ddd;
	}
	.marker {
		flex: none;
		line-height: 0;
	}
	.words {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: 12px;
	}
	small {
		color: #595959;
		font-size: 11px;
	}
	.waiting summary {
		color: #595959;
	}
	.state {
		font-size: 10px;
		text-align: right;
	}
	.wish-detail {
		padding: 0 8px 9px 26px;
		overflow-wrap: anywhere;
		font-size: 13px;
	}
	.wish-detail p {
		margin: 0 0 4px;
	}
	.wish-detail ol {
		margin: 6px 0 0;
		padding-left: 18px;
	}
	.wish-more > summary {
		padding: 5px 8px;
		cursor: pointer;
		font-size: 12px;
	}
	.wish-more > summary span {
		text-decoration: underline;
	}
</style>
