<script lang="ts">
	import type { Letter, Thread } from '../types.ts';
	import { ledger, threadWishes, type LedgerRow } from '../ledger.ts';
	import { leftFor, wishRowsTitle } from '../needs.ts';
	import { answeredInLetter, deliveries, isAsk, wishState, verdictMark } from '../item.ts';
	import { allCalls, answered, callsForThread } from '../calls.ts';
	import { timelineWishes, withWishAncestors } from '../timeline.ts';
	import { stageOf } from '../stages.ts';
	import { byAt, hm, stepText } from '../text.ts';
	import { kindWord, mark } from '../../marks.ts';
	import Mark from '../../Mark.svelte';
	import ThreadTimeline from './ThreadTimeline.svelte';
	import LetterTree from './LetterTree.svelte';
	import Ref from './Ref.svelte';
	import { board } from './board.svelte.ts';
	let {
		t,
		letters,
		only,
		chronological = false
	}: { t: Thread; letters: Letter[]; only?: string; chronological?: boolean } = $props();
	const b = board();
	const tw = $derived(
		threadWishes(only ? { ...t, opened_for: [{ wish: only }] } : t, letters, b.model?.wishes || [])
	);
	const calls = $derived(callsForThread(t, tw.W, allCalls(b.model?.threads ?? [])));
	const chronologicalWishes = $derived.by(() => {
		const wishes = b.model?.wishes ?? [];
		const request = b.activeCallTrace;
		const picked = request?.thread === t.id && wishes.find((wish) => wish.wish === request.wish);
		const own = timelineWishes(tw.W, wishes);
		return picked ? withWishAncestors([...own, picked], wishes) : own;
	});
	const L = $derived(
		ledger({ ...t, board: { ...t.board, calls } }, tw, b.model?.wishes || [], b.pending)
	);
	const closedAsks = $derived(
		(b.model?.wishes ?? []).filter(
			(w) =>
				isAsk(w) &&
				w.parent &&
				(w.verdict || ['accepted', 'answered'].includes(w.state)) &&
				!calls.some((c) => c.kind === 'ask' && c.wish === w.wish)
		)
	);
	// The open asks a wish's row carries: its own, or the one it parents. One row per ask wish: an ask's `at` has
	// one-second resolution and is empty while parked, so it cannot key the row.
	const asksOn = (wish: string) => [
		...new Map(
			calls
				.filter(
					(c) =>
						c.kind === 'ask' &&
						(c.parent === wish || (c.wish === wish && !tw.W.some((p) => p.wish === c.parent)))
				)
				.map((c) => [c.wish, c])
		).values()
	];
	const pendingById = $derived(new Map(b.pending.map((l) => [l.id, l])));
	const known = (ids: string[]) =>
		[...new Set(ids)]
			.map((id) => b.model?.byId.get(id) ?? pendingById.get(id))
			.filter((l): l is Letter => !!l)
			.sort(byAt);
	const lettersOf = (r: LedgerRow) => known([...(r.w.letters || []), ...r.extra]);
	const lettersByWish = $derived.by(() => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt as one value
		const indexed = new Map<string, Letter[]>();
		for (const l of b.letters) {
			if (!l.wish || !l.verdict) continue;
			const list = indexed.get(l.wish) ?? [];
			list.push(l);
			indexed.set(l.wish, list);
		}
		return indexed;
	});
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

{#snippet fold(key: string, ls: Letter[])}
	{#if ls.length}
		<button
			type="button"
			class="outline-row lg-fold"
			class:open={b.open.has(key)}
			aria-expanded={b.open.has(key)}
			onclick={() => b.toggle(b.open, key)}
		>
			<Mark m={{ kind: 'letter', state: 'res' }} />
			{ls.length}
			{ls.length === 1 ? 'letter' : 'letters'}
			{b.open.has(key) ? '▾' : '▸'}
		</button>
		{#if b.open.has(key)}
			<div class="lg-letters outline-children"><LetterTree letters={ls} col={t.id} /></div>
		{/if}
	{/if}
{/snippet}

{#snippet row(r: LedgerRow)}
	{@const w = r.w}
	{@const key = 'w:' + t.id + '|' + w.wish}
	{@const expanded =
		b.open.has(key) ||
		((r.sec === 'waits' || calls.some((c) => c.parent === w.wish && !answered(c, b.pending))) &&
			!b.open.has('closed:' + key))}
	{@const life = wishState(w)}
	{@const shipped = deliveries(w, lettersByWish.get(w.wish) ?? []).reverse()}
	<div class="outline-wish" data-wish={w.wish} class:highlight={b.highlight === w.wish}>
		<button
			type="button"
			class="outline-row outline-head"
			aria-expanded={expanded}
			onclick={() => {
				if (expanded) {
					b.open.delete(key);
					b.open.add('closed:' + key);
				} else b.open.add(key);
			}}
		>
			<Mark m={{ kind: 'wish', state: life }} />
			<span class="outline-text"
				>{w.line}{#if w.origin === 'derived'}
					<small class="outline-tag">assumed</small>{/if}</span
			>
			{#if w.needs?.total}<span
					class="outline-rows"
					class:due={w.needs.met < w.needs.total}
					title={wishRowsTitle(w)}>{w.needs.met}/{w.needs.total}</span
				>{/if}
			<span class="outline-state">{mark('wish', life).word}</span>
		</button>
		{#if expanded}
			<div class="outline-children">
				{@render fold('lf:' + t.id + '|' + w.wish, lettersOf(r))}
				{#each asksOn(w.wish) as ask (ask.wish)}
					{@const a = answered(ask, b.pending)}
					<div
						class="outline-row"
						class:highlight={b.highlight === ask.wish + ':ask'}
						data-item={ask.wish + ':ask'}
					>
						<Mark m={{ kind: 'ask', state: a ? 'done' : 'open' }} />
						<span class="outline-text">{ask.line}</span>
						<span class="outline-state"
							>{a ? (a.pending ? 'sending…' : 'answered ' + hm(a.at)) : 'waits for you'}</span
						>
						{#if !a && !b.actionsInYours(ask, t.id)}
							<button type="button" data-act="answer" onclick={() => b.startAnswer(ask.wish)}
								>answer</button
							>
						{/if}
					</div>
				{/each}
				{#each closedAsks.filter((ask) => ask.parent === w.wish) as ask (ask.wish)}
					{@const inLetter = answeredInLetter(ask)}
					<div
						class="outline-row"
						class:highlight={b.highlight === ask.wish + ':ask'}
						data-item={ask.wish + ':ask'}
					>
						<Mark m={{ kind: 'ask', state: 'done' }} />
						<span class="outline-text">{ask.line}</span>
						{#if inLetter}
							<span class="outline-state" data-answered-in={inLetter.ref}
								>answered in your message at {hm(
									b.model?.byId.get(inLetter.ref ?? '')?.at ?? inLetter.at
								)}</span
							>
							{#if b.askReceipt(ask.wish)}
								<span role="status">{b.askReceipt(ask.wish)}</span>
							{:else}
								<button
									type="button"
									data-act="undo"
									disabled={b.sending.has(ask.wish)}
									onclick={() => b.actOnAsk(ask.wish, ask.thread ?? t.id, 'reopen', inLetter.id)}
									>undo</button
								>
							{/if}
						{:else}
							<span class="outline-state"
								>answered {hm(ask.verdict?.at ?? ask.stamps.at(-1)?.at)}</span
							>
						{/if}
					</div>
				{/each}
				{#each shipped as delivery, i (delivery.result.delivery_id ?? i)}
					{@const res = delivery.result}
					{@const latest = i === shipped.length - 1}
					{@const item = res.delivery_id ?? (latest ? w.wish + ':delivery' : undefined)}
					{@const call = calls.find(
						(c) =>
							c.kind === 'verdict' &&
							c.wish === w.wish &&
							(res.delivery_id
								? c.delivery_id === res.delivery_id
								: !c.delivery_id && (c.ref ? c.ref === res.ref : latest))
					)}
					{@const a = call && answered(call, b.pending)}
					{@const v = verdictMark(
						a ? { ...delivery, verdict: { as: a.verdict, at: a.at ?? '' } } : delivery
					)}
					<div class="outline-row" class:highlight={b.highlight === item} data-item={item}>
						<Mark m={{ kind: 'delivery', state: v.kind === 'delivery' ? 'open' : 'done' }} />
						<span class="outline-text"
							>{res.line || call?.line || 'delivery'}
							<Ref ref={res.ref} />{#if res.not_yet?.length}
								<small class="outline-tag">{`for later: ${leftFor(w, res.not_yet)}`}</small
								>{/if}</span
						>
						<span class="outline-state"
							>{#if v.kind === 'verdict'}<Mark m={v} />{/if}
							<span
								>{a?.pending
									? 'sending…'
									: v.kind === 'verdict'
										? kindWord(v.kind) + ' · ' + mark(v.kind, v.state).word
										: mark('delivery', 'open').word}</span
							></span
						>
						{#if v.kind === 'delivery' && call && !call.stale && !b.actionsInYours(call, t.id)}
							<button
								type="button"
								data-act="agree"
								disabled={b.sending.has(w.wish)}
								onclick={() => b.answer(w.wish, 'agree', res.delivery_id)}>agree</button
							>
							<button
								type="button"
								data-act="correct"
								disabled={b.sending.has(w.wish)}
								onclick={() => b.answer(w.wish, 'correct', res.delivery_id)}>correct</button
							>
						{/if}
					</div>
				{/each}
				{@render steps(r.steps)}
				{#if w.stamps.length || w.results?.length}
					<details class="outline-history">
						<summary>history</summary>
						{#each [...w.stamps].sort((a, b) => a.at.localeCompare(b.at)) as stamp, i (i)}
							<div>{stageOf(stamp)} {hm(stamp.at)} {stamp.line ?? ''} <Ref ref={stamp.ref} /></div>
						{/each}
						{#each (w.results ?? []).filter((r) => !r.delivered && !w.stamps.some((stamp) => stamp.ref === r.ref && stamp.at === r.at)) as result, i (i)}
							<div>granting {hm(result.at)} {result.line ?? ''} <Ref ref={result.ref} /></div>
						{/each}
					</details>
				{/if}
			</div>
		{/if}
	</div>
	{#each r.kids as k (k.w.wish)}{@render row(k)}{/each}
{/snippet}

{#if chronological}
	<ThreadTimeline {t} {letters} wishes={chronologicalWishes} {calls} provenance />
{:else}
	<div class="lg">
		{#each L.sections as section (section.k)}
			{#each section.rows as r (r.w.wish)}{#if !only || only === r.w.wish || r.kids.some((k) => k.w.wish === only)}{@render row(
						r
					)}{/if}{/each}
		{/each}
		{#if !only && L.unplanned.length}
			{@render steps(L.unplanned)}
		{/if}
		{#if !only}{@render fold('lf:' + t.id + '|', known(L.loose))}{/if}
	</div>
{/if}
