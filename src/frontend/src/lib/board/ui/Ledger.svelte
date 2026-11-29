<script lang="ts">
	// A thread's ledger (4920): who owes the next move decides the section (waits on you, in hand, settled), one row per
	// wish with its pips, assumed wishes nested under the said wish they read from, Plan steps under the wish they cite.
	// It is the whole thread view (board-focus design, distance two): each wish's letters fold under it, oldest first,
	// as the cards the inbox draws; the letters tied to no wish fold at the end.
	import type { Letter, Thread } from '../types.ts';
	import { LABEL, ledger, threadWishes, type LedgerRow } from '../ledger.ts';
	import { byAt, hm, stepText } from '../text.ts';
	import Chips from './Chips.svelte';
	import LetterCard from './LetterCard.svelte';
	import Pips from './Pips.svelte';
	import Ref from './Ref.svelte';
	import { board } from './board.svelte.ts';
	let { t, letters }: { t: Thread; letters: Letter[] } = $props();
	const b = board();
	const tw = $derived(threadWishes(t, letters, b.model?.wishes || []));
	const L = $derived(ledger(t, tw, b.model?.wishes || [], b.pending));
	const known = (ids: string[]) =>
		[...new Set(ids)]
			.map((id) => b.model?.byId.get(id))
			.filter((l): l is Letter => !!l)
			.sort(byAt);
	const lettersOf = (r: LedgerRow) => known([...(r.w.letters || []), ...r.extra]);
</script>

{#snippet steps(list: LedgerRow['steps'])}
	{#if list.length}<div class="stp">
			{#each list as s (s.i)}<div
					class="st {s.receipt ? 'done' : 'next'}"
					class:act={s === L.active}
				>
					<span class="sm">{s.receipt ? 'done' : 'next'}</span><span class="tx"
						>{stepText(s.text)}{#if s.receipt}<span class="rc"
								>{String(s.receipt).replace(/^.*\//, '')}</span
							>{/if}</span
					>
				</div>{/each}
		</div>{/if}
{/snippet}

{#snippet fold(key: string, ls: Letter[], label: string)}
	{#if ls.length}
		<button
			type="button"
			class="lg-fold"
			class:open={b.open.has(key)}
			onclick={() => b.toggle(b.open, key)}
			>{b.open.has(key) ? '▾' : '▸'}
			{label} · {ls.length}
			{ls.length === 1 ? 'letter' : 'letters'}</button
		>
		{#if b.open.has(key)}<div class="lg-letters chat">
				{#each ls as l (l.id)}<LetterCard {l} col={t.id} inbox={false} />{/each}
			</div>{/if}
	{/if}
{/snippet}

{#snippet row(r: LedgerRow, nested: boolean)}
	{@const key = 'w:' + t.id + '|' + r.w.wish}
	<div
		class="lg-row {r.sec} {r.hand}"
		class:hand={r.sec === 'hand'}
		class:assumed={nested}
		class:on={b.open.has(key)}
		data-wish={r.w.wish}
		class:linked={b.linked.has(r.w.wish)}
	>
		<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
		<div
			class="lg-h"
			onclick={() => {
				b.toggle(b.open, key);
				b.openBead(r.w.wish, 'keep');
			}}
		>
			<span class="lg-line"
				>{#if r.w.origin === 'derived'}<span class="lg-tag as">assumed</span
					>{/if}{#if r.from}<button
						type="button"
						class="ref"
						onclick={(e) => {
							e.stopPropagation();
							b.openBead(r.from!);
						}}>↰ {r.from}</button
					>
				{/if}<Chips text={r.w.line} /></span
			>
			<span class="lg-end">
				<Pips w={r.w} />
				{#if r.status}<span class="lg-st" class:not-marked={r.status === 'not marked'}
						>{r.status}</span
					>{/if}
				{#if r.call && (r.sec === 'waits' || r.status === 'not marked')}
					{@const act = r.call.kind === 'ask' ? 'done' : 'agree'}
					<button
						type="button"
						data-act={act}
						disabled={b.sending.has(r.w.wish)}
						onclick={(e) => (e.stopPropagation(), b.answer(r.w.wish, act))}
						>{b.sending.has(r.w.wish) ? 'sending…' : act}</button
					>
					<button
						type="button"
						data-act="correct"
						onclick={(e) => (e.stopPropagation(), b.answer(r.w.wish, 'correct'))}>correct</button
					>
				{/if}
			</span>
		</div>
		{@render steps(r.steps)}
		{#if b.open.has(key)}
			<div class="lg-b">
				<div class="dim">
					{r.w.wish} · {r.w.origin || ''} · {r.w.state}{r.w.thread ? ' · ' + r.w.thread : ''}
				</div>
				<h4>asked · {(r.w.says || []).length}</h4>
				{#each r.w.says || [] as s, i (i)}<div class="say {s.cites}">
						<q>{s.quote}</q>
					</div>{:else}<div class="dim">none</div>{/each}
				<h4>delivered</h4>
				{#each r.w.results || [] as res, i (i)}<div>
						{res.delivered ? 'delivered' : 'result'} · {res.kind || ''}
						<Ref ref={res.ref} />
						<span class="dim">{res.line || ''} {hm(res.at)}</span>
					</div>{:else}<div class="dim">nothing yet</div>{/each}
				<h4>verdict</h4>
				{#if r.w.verdict}<b>{r.w.verdict.as}</b>
					{hm(r.w.verdict.at)}
					{r.w.verdict.evidence || ''}{:else}<span class="dim">none yet</span>{/if}
			</div>
		{/if}
		{@render fold('lf:' + t.id + '|' + r.w.wish, lettersOf(r), 'its')}
	</div>
	{#each r.kids as k (k.w.wish)}{@render row(k, true)}{/each}
{/snippet}

<div class="lg">
	{#if L.many}<div class="lg-bal">
			<b>asked {L.balance.said}</b> · assumed {L.balance.derived} · delivered {L.balance.delivered} ·
			<span class:owe={L.balance.owe}>verdict {L.balance.owe}</span>
		</div>{/if}
	{#each L.sections as s (s.k)}
		{#if L.many}<div class="lg-sec {s.k}">{LABEL[s.k]}<i>{s.n}</i></div>{/if}
		{#each s.rows as r (r.w.wish)}{@render row(r, false)}{:else}<div class="dim pad">
				nothing
			</div>{/each}
	{/each}
	{#if L.unplanned.length}
		{@const uk = 'u:' + t.id}
		<button type="button" class="stp-h" onclick={() => b.toggle(b.open, uk)}
			>{b.open.has(uk) ? '▾' : '▸'} unplanned {L.unplanned.length}</button
		>
		{#if b.open.has(uk)}{@render steps(L.unplanned)}{/if}
	{/if}
	{#if !tw.W.length && !(t.steps || []).length}<div class="dim pad">
			no wish and no Plan row on record
		</div>{/if}
	{#if L.loose.length}<div class="wc loose">
			{@render fold('lf:' + t.id + '|', known(L.loose), 'not tied to a wish')}
		</div>{/if}
</div>
