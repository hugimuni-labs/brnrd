<script lang="ts">
	// The inbox's stack of calls: one counted line that unfolds on a tap; a card he opened stands (wvut8 1). done/agree
	// sends at once, correct arms the composer.
	import type { Call } from '../types.ts';
	import { allCalls, answered, callMark, stack } from '../calls.ts';
	import Mark from '../../Mark.svelte';
	import { kindWord, WORDS } from '../../marks.ts';
	import { verdictWord } from '../item.ts';
	import { hm } from '../text.ts';
	import { board } from './board.svelte.ts';
	import Ref from './Ref.svelte';
	let { calls }: { calls: Call[] } = $props();
	const b = board();
	const opened = $derived(
		new Set([...b.open].filter((k) => k.startsWith('c:')).map((k) => k.slice(2)))
	);
	const S = $derived(stack(calls, b.pending, opened, b.cunfold, b.cunmark));
	// The overview's line counts every thread; this column holds a share of it. Where the share is short of the
	// whole, the line says "of" the whole, so the two numbers on one screen read as one question at two scopes.
	const whole = $derived.by(() => {
		const all = allCalls(b.model?.threads ?? []).filter((c) => !c.stale && !answered(c, b.pending));
		const asks = all.filter((c) => c.kind === 'ask').length;
		return { asks, verdicts: all.length - asks };
	});
	const of = (n: number, all: number) => (all > n ? `${n} of ${all}` : `${n}`);
	const line = (f: NonNullable<typeof S.fold>) =>
		[
			f.asks
				? `${of(f.asks, whole.asks)} ${kindWord('ask', f.asks == 1 && whole.asks <= 1 ? 1 : 2)}`
				: '',
			f.verdicts ? `${of(f.verdicts, whole.verdicts)} to judge` : '',
			f.stale ? `${f.stale} older to judge` : '',
			f.answered ? `${f.answered} answered` : ''
		]
			.filter(Boolean)
			.join(' · ');
</script>

<!-- eslint-disable svelte/no-navigation-without-resolve -- an external receipt -->
{#if calls.length}<div class="calls">
		{#if S.fold}<button
				type="button"
				class="cfold"
				onclick={() => ((b.cunfold = !b.cunfold), (b.cunmark = false))}
				>{b.cunfold ? '▾' : '▸'}
				<b>{line(S.fold)}</b></button
			>{/if}
		{#each S.shown as c (c.wish)}
			{@const a = answered(c, b.pending)}
			{@const ask = c.kind === 'ask'}
			<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
			<div
				class="call"
				class:ask
				class:shut={!!a}
				class:open={opened.has(c.wish)}
				data-wish={c.wish}
				class:linked={b.linked.has(c.wish)}
				title={c.line}
				onclick={() => {
					if (!a) b.toggle(b.open, 'c:' + c.wish);
					b.openCall(c, 'inbox');
				}}
			>
				<Mark m={callMark(c, !!a)} />
				{#if a}
					<span class="k">{ask && a.verdict === 'agree' ? 'done' : verdictWord(a.verdict)}</span
					><span class="q">{c.line}</span><span class="dim">{a.pending ? 'sending' : hm(a.at)}</span
					>
				{:else}
					<span class="k" class:not-marked={c.stale}
						>{ask ? WORDS.waits : c.stale ? 'older to judge' : 'to judge'}</span
					><span class="q">{c.line}</span>
					<button
						type="button"
						data-act={ask ? 'done' : 'agree'}
						disabled={b.sending.has(c.wish)}
						onclick={(e) => (
							e.stopPropagation(),
							b.answer(c.wish, ask ? 'done' : 'agree', c.delivery_id)
						)}>{b.sending.has(c.wish) ? 'sending…' : ask ? 'done' : 'agree'}</button
					>
					<button
						type="button"
						data-act="correct"
						onclick={(e) => (e.stopPropagation(), b.answer(c.wish, 'correct', c.delivery_id))}
						>correct</button
					>
					<div class="more">
						{c.wish} · {ask ? 'ask' : 'delivery'}
						{hm(c.at)}{#if ask}
							· your word moves: {c.line}
							{#if c.next}<br />next: {c.next}{/if}{:else}<br /><Ref ref={c.ref} />
							{c.result || ''}{/if}
					</div>
				{/if}
			</div>
		{/each}
		{#if S.unmarked}<button type="button" class="cfold cunmark" onclick={() => (b.cunmark = true)}
				>▸ <b>{S.unmarked} older to judge</b></button
			>{/if}
	</div>{/if}
