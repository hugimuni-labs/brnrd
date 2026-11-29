<script lang="ts">
	// Distance three, the item view (self threads/board-focus design.md), on the bead sheet (4920). One selected id
	// owns the whole rendered item: switching items rebuilds its DOM together. Two orders share that selection and
	// never change it: Related, where it came from above and what came out of it below, and Time, the letters just
	// before and after it on its thread. Every row wears its mark from the one table (marks.ts). A letter says what it was filed
	// as, in words; the stage that waits on him carries agree (or done) and correct (10349). Any row re-centres the
	// sheet; ‹ walks back; esc closes.
	import { personLabel } from '../sides.ts';
	import { hm, short } from '../text.ts';
	import { bead, refOf, trace, type Bead, type Root } from '../bead.ts';
	import { stages, stageText } from '../stages.ts';
	import { allCalls, answered, openAsks } from '../calls.ts';
	import {
		ORDERS,
		letterMark,
		around,
		asksOn,
		cited,
		deliveries,
		direction,
		filings,
		threadOf,
		verdictMark,
		who,
		wishMark
	} from '../item.ts';
	import type { Letter, Wish } from '../types.ts';
	import Chips from './Chips.svelte';
	import Mark from '../../Mark.svelte';
	import { label, type MarkRef } from '../../marks.ts';
	import { board } from './board.svelte.ts';
	const b = board();
	const T = $derived(b.timeline);
	const order = $derived(b.beadOrder);
	const ROOT: Record<Root, string> = {
		person: 'source · a person’s letter',
		loom: 'source · a loom fact',
		unconfirmed: 'source · a derived wish nobody confirmed yet',
		dangling: 'source · none on record'
	};
	const letter = $derived(T?.me.kind === 'letter' ? b.model?.byId.get(T.me.id) : undefined);
	const body = $derived(letter?.body ?? T?.me.line ?? '');
	const me = $derived(
		T?.me.kind === 'wish' ? b.model?.wishes.find((w) => w.wish === T.me.id) : undefined
	);
	// the wish whose stages the item carries: itself, or a letter's one exchange wish
	const wish = $derived(me ?? (T?.wishes.length === 1 ? T.wishes[0] : undefined));
	const byWish = $derived(new Map((b.model?.wishes || []).map((w) => [w.wish, w])));
	const calls = $derived(allCalls(b.model?.threads || []));
	const asks = $derived(openAsks(calls));
	const rail = $derived(
		wish
			? stages(
					wish,
					asks,
					b.staleVerdicts.has(wish.wish) ||
						calls.some((c) => c.wish === wish.wish && answered(c, b.pending))
				)
			: []
	);
	// a person's letter says what it became; a resident's or the loom's is not filed by anyone
	const filed = $derived(letter?.person ? filings(letter, b.model) : []);
	// Related, below a letter: every wish it was filed as, then the wishes its exchange said
	const below = $derived.by(() => {
		const ws = filed.flatMap((f) => (f.wish && byWish.get(f.wish) ? [byWish.get(f.wish)!] : []));
		for (const w of T?.wishes || []) if (!ws.some((x) => x.wish === w.wish)) ws.push(w);
		return ws;
	});
	const belowIds = $derived(new Set(below.map((w) => w.wish)));
	// Related, above a wish: every letter it cites that the chain up does not already show, its goal, and for an ask
	// the wish it unblocks
	const chainIds = $derived(new Set((T?.chain || []).map((x) => x.id)));
	const cites = $derived(me ? cited(me, b.model).filter((l) => !chainIds.has(l.id)) : []);
	const parent = $derived(
		me?.parent ? b.model?.wishes.find((w) => w.wish === me.parent) : undefined
	);
	// Related, below a wish: its deliveries newest first (the older ones one tap away), the asks hanging on it
	const versions = $derived(me ? deliveries(me, b.letters) : []);
	// the older deliveries stay open for the wish they were opened on
	let olderOf = $state<string | null>(null);
	const older = $derived(!!olderOf && olderOf === b.beadId);
	const onIt = $derived(me ? asksOn(me, b.model) : []);
	// the trace keeps what deliveries do not show: reads, grants, notes, replies
	const delivered = $derived(new Set(versions.map((d) => String(d.result.ref || ''))));
	const rows = $derived(
		T
			? trace(T.me.kind === 'wish' ? wish : undefined, T).filter(
					(r) =>
						(r.t !== 'bead' || !belowIds.has(r.bead.id)) &&
						(!me ||
							(r.t !== 'result' &&
								r.t !== 'verdict' &&
								!(r.t === 'stamp' && delivered.has(String(r.ref)))))
				)
			: []
	);
	const steps = $derived((b.model?.threads || []).flatMap((t) => t.steps || []));
	const ref = (r: string) => refOf(r, b.merged || {}, steps);
	// Time: the thread it is read in, and the letters just before and after it there
	const thread = $derived(threadOf({ letter, wish: me }, b.selCol));
	const near = $derived(
		T ? around(b.letters, thread, T.me.at || me?.at || '', T.me.id) : { before: [], after: [] }
	);
	// a rail time drops its day when the stage before it fell on the same one
	const when = $derived.by(() => {
		let day = '';
		return rail.map((s) => {
			const [d, h] = hm(s.at).split(' ');
			if (!h) return d;
			const r = d === day ? h : d + ' ' + h;
			day = d;
			return r;
		});
	});
	const STAGE = {
		heard: 'heard',
		read: 'read',
		granting: 'granting',
		delivered: 'delivered',
		agreed: 'agreed'
	};
	const KIND = { letter: 'letter', wish: 'wish', strand: 'strand', thread: 'thread', gone: 'gone' };
	const cls = (x: Bead) =>
		x.kind === 'letter'
			? x.from === 'loom'
				? 'k-loom'
				: String(x.from).startsWith('person:')
					? 'k-person'
					: 'k-resident'
			: 'k-' + x.kind;
	const glyph = (x: Bead): MarkRef | null => {
		if (x.kind === 'letter') {
			const l = b.model?.byId.get(x.id);
			if (l) return letterMark(l);
			return {
				kind: 'letter',
				state:
					x.from === 'loom' ? 'loom' : String(x.from).startsWith('person:') ? 'processed' : 'res'
			};
		}
		if (x.kind === 'wish') {
			const w = byWish.get(x.id);
			return w ? wishMark(w) : { kind: 'wish', state: 'open' };
		}
		if (x.kind === 'thread') return { kind: 'thread', state: 'one' };
		return null;
	};
	const title = (x: Bead) =>
		x.kind === 'letter'
			? `${
					x.from === 'loom'
						? 'loom noticed'
						: personLabel(String(x.from || ''), b.model?.person_names) + ' wrote'
				} · ${hm(x.at)}`
			: x.kind === 'wish'
				? `wish · ${x.id}`
				: x.kind === 'thread'
					? `thread ${x.id.replace(/^thread:/, '')}`
					: x.kind === 'strand'
						? `strand ${short(x.id)} ran · on ${x.line}`
						: `${x.id} · not on record`;
	const meMark = $derived(letter ? letterMark(letter) : me ? wishMark(me) : T ? glyph(T.me) : null);
	const provenance = (w: Wish) =>
		w.parent
			? 'an ask: brnrd needs you'
			: w.yours
				? 'you asked'
				: w.goal
					? 'brnrd chose it, for a goal'
					: '';
	const asBead = (w: Wish): Bead => ({
		...bead(b.merged || {}, w.wish),
		kind: 'wish',
		line: w.line
	});
	const asLetter = (l: Letter): Bead => ({
		id: l.id,
		kind: 'letter',
		from: l.person ? l.from : l.notice ? 'loom' : l.from,
		at: l.at,
		line: l.body
	});
</script>

<svelte:window onkeydown={(e) => e.key === 'Escape' && b.beadId && b.closeBead()} />

{#snippet row(x: Bead, extra: string, edge: string | null, j: number)}
	<!-- svelte-ignore a11y_click_events_have_key_events -->
	<div
		class="bd {cls(x)} {extra}"
		data-bead={x.id}
		role="button"
		tabindex="0"
		style:--j={j}
		onclick={() => b.openBead(x.id)}
	>
		{#if glyph(x)}<i class="g"><Mark m={glyph(x)!} /></i>{:else}<i></i>{/if}{#if edge}<span
				class="e">{edge} ↑</span
			>{/if}
		<div class="t"><span class="vb">{title(x)}</span></div>
		{#if x.line && x.kind !== 'strand'}<div class="x">{x.line}</div>{/if}
	</div>
{/snippet}

{#snippet entry(l: Letter, j: number)}
	<!-- svelte-ignore a11y_click_events_have_key_events -->
	<div
		class="bd tm {l.person ? 'k-person' : l.notice ? 'k-loom' : 'k-resident'}"
		data-bead={l.id}
		role="button"
		tabindex="0"
		style:--j={j}
		onclick={() => b.openBead(l.id)}
	>
		<i class="g"><Mark m={letterMark(l)} /></i>
		<div class="t"><span class="vb">{hm(l.at)} · {who(l, b.model?.person_names)}</span></div>
		<div class="x">{l.body}</div>
	</div>
{/snippet}

{#snippet link(r: string)}
	{@const x = ref(r)}
	<!-- eslint-disable svelte/no-navigation-without-resolve -- a forge receipt -->
	{#if x.kind === 'url'}<a href={x.href} target="_blank" rel="noopener">{x.text}</a>
		<!-- eslint-enable svelte/no-navigation-without-resolve -->
	{:else if x.kind === 'bead'}<!-- svelte-ignore a11y_click_events_have_key_events --><span
			class="ref"
			data-bead={x.id}
			role="button"
			tabindex="0"
			title={x.id}
			onclick={() => b.openBead(x.id)}>{x.text}</span
		>
	{:else if x.kind === 'step'}<span class="sha">{x.sha}</span> {x.text}
	{:else}{x.text}{/if}
{/snippet}

<aside
	id="bead"
	class:on={!!b.beadId}
	class:loading={!!b.beadId && !b.timeline}
	data-order={order}
	aria-label="item: where it comes from, what came out of it, and what came just before and after"
>
	<div class="bh">
		<button
			type="button"
			class="back"
			title="back"
			disabled={!b.beadHist.length}
			onclick={() => b.back()}>‹</button
		>
		<b class="bid">{b.beadId || ''}</b><span class="rk lab">{T?.me.kind || ''}</span><span
			class="sp"
		></span>
		<span class="orders" role="group" aria-label="order">
			{#each ORDERS as o (o)}<button
					type="button"
					data-order={o}
					aria-pressed={order === o}
					class:on={order === o}
					onclick={() => b.setOrder(o)}>{o}</button
				>{/each}
		</span>
		<button
			type="button"
			class="loc"
			title="show it on the board"
			onclick={() => b.beadId && b.locate(b.beadId)}>locate</button
		>
		<button type="button" class="x" title="close (esc)" onclick={() => b.closeBead()}>×</button>
	</div>
	{#key b.beadId}
		<div class="bb">
			{#if T && T.me.id === b.beadId}
				<div class="up">
					{#if order === 'related'}
						<div class="src k-{T.root}">{ROOT[T.root]}</div>
						{#each T.chain as x, i (x.id)}{@render row(x, i === 0 ? 'root' : '', x.edge, i)}{/each}
						{#each cites as l, i (l.id)}{@render row(
								asLetter(l),
								'cite',
								'cites',
								T.chain.length + i
							)}{/each}
						{#if me?.goal}<div class="bd k-goal" data-goal={me.goal}>
								<i class="g"><Mark m={{ kind: 'goal', state: 'one' }} /></i>
								<div class="t"><span class="vb">goal · {me.goal}</span></div>
							</div>{/if}
						{#if parent}{@render row(asBead(parent), 'unblocks', 'unblocks', T.chain.length)}{/if}
					{:else}
						<div class="src">time · {thread || 'no thread'}</div>
						{#each near.before as l, i (l.id)}{@render entry(l, i)}{:else}<div class="none">
								nothing earlier on this thread
							</div>{/each}
					{/if}
					<div
						class="bd me {T.me.kind === 'letter' ? cls(T.me) : 'k-' + T.me.kind}"
						class:root={order === 'related' && !T.chain.length}
						data-bead={T.me.id}
					>
						{#if meMark}<i class="g"><Mark m={meMark} /></i>{:else}<i></i>{/if}
						<div class="t">
							<span class="vb"
								>{KIND[T.me.kind]}{T.me.kind === 'wish' ? '' : ' · ' + hm(T.me.at)}</span
							>
						</div>
						{#if letter}<div class="dir">{direction(letter, b.model)}</div>{/if}
						<div class="x"><Chips text={body} /></div>
						{#if me}
							<div class="meta">
								{me.state}{#if provenance(me)}<span class="pv"> · {provenance(me)}</span>{/if}
							</div>
						{/if}
						{#if filed.length}
							<div class="filing">
								{#each filed as f, i (f.wish || f.k + i)}
									<div class="fl" data-filing={f.k}>
										<em>filing{f.at ? ' · ' + hm(f.at) : ''}</em>
										{#if f.wish}
											{@const fw = f.wish}
											<button type="button" class="fw" data-bead={fw} onclick={() => b.openBead(fw)}
												>{#if f.mark}<Mark m={f.mark} />{/if} wish: {f.text} ↗</button
											>
										{:else}<span class="fk">{f.text}</span>{/if}
									</div>
								{/each}
							</div>
						{/if}
					</div>
					{#if wish}<div class="rail">
							{#each rail as s, i (s.k)}<div
									class="bd stage"
									class:not={!s.on}
									class:waitv={s.wait}
									data-stage={s.k}
									title={stageText(s)}
									style:--j={T.chain.length + 1 + i}
								>
									<i
										class="mk"
										class:on={s.on}
										class:cur={s.cur}
										class:wait={s.wait}
										class:x={s.mark === 'x'}
										class:c={s.mark === 'c'}
									></i><span class="vb"
										>{STAGE[s.k] +
											(s.mark === 'x' ? ' (dropped)' : s.mark === 'c' ? ' (corrected)' : '')}</span
									>
									<em
										>{s.at
											? when[i]
											: s.on
												? 'implied'
												: s.wait
													? asks.has(wish.wish)
														? 'ask'
														: 'verdict'
													: '·'}</em
									>
									{#if s.wait}
										{@const act = asks.has(wish.wish) ? 'done' : 'agree'}
										<button
											type="button"
											data-act={act}
											disabled={b.sending.has(wish.wish)}
											onclick={(e) => (e.stopPropagation(), b.answer(wish.wish, act))}
											>{b.sending.has(wish.wish) ? 'sending…' : act}</button
										>
										<button
											type="button"
											data-act="correct"
											onclick={(e) => (e.stopPropagation(), b.answer(wish.wish, 'correct'))}
											>correct</button
										>
									{/if}
								</div>{/each}
						</div>{/if}
				</div>
				<div class="down">
					{#if order === 'time'}
						{#each near.after as l, i (l.id)}{@render entry(l, i)}{:else}<div class="none">
								nothing later on this thread yet
							</div>{/each}
					{:else}
						{#each below as w, i (w.wish)}
							{@render row(asBead(w), 'exchange', null, i)}
						{/each}
						{#each versions as d, i (d.result.delivery_id || String(d.result.ref) + i)}
							{#if i === 0 || older}
								{@const v = verdictMark(d)}
								<div
									class="bd out dl k-artifact"
									class:old={i > 0}
									data-delivery={d.result.delivery_id || ''}
								>
									<i class="g"
										><Mark m={{ kind: 'delivery', state: d.verdict ? 'done' : 'open' }} /></i
									>
									<div class="t">
										<span class="vb">{i === 0 ? 'delivery' : 'earlier delivery'}</span>
										{#if d.result.at}<em>· {hm(d.result.at)}</em>{/if}
									</div>
									{#if d.result.ref}<div class="x">
											{@render link(String(d.result.ref))}
										</div>{/if}
									{#if d.result.line}<div class="x sl">{d.result.line}</div>{/if}
									<div class="vl" data-verdict={v.state}><Mark m={v} /> {label(v)}</div>
									{#each d.said as l (l.id)}<div class="said">
											<Mark m={letterMark(l)} />
											{l.verdict} · {hm(l.at)}{#if l.body}: {l.body}{/if}
										</div>{/each}
								</div>
							{/if}
						{/each}
						{#if versions.length > 1}<button
								type="button"
								class="older"
								onclick={() => (olderOf = older ? null : b.beadId)}
								>{older ? 'only the newest' : `${versions.length - 1} older`}</button
							>{/if}
						{#each onIt as a, i (a.wish)}{@render row(asBead(a), 'asks', null, i)}{/each}
						{#each rows as r, i (r.t === 'bead' ? r.bead.id : r.t + i)}
							{#if r.t === 'bead'}{@render row(r.bead, 'out', null, T.chain.length + 6 + i)}
							{:else}<div
									class="bd out trace {r.t === 'verdict' ? 'k-person' : 'k-loom'}"
									data-trace={r.t === 'stamp' ? r.k : r.t}
									style:--j={T.chain.length + 6 + i}
								>
									<i></i>
									<div class="t">
										<span class="vb"
											>{r.t === 'stamp'
												? r.k
												: r.t === 'verdict'
													? 'verdict · ' + r.as
													: r.t === 'answered'
														? 'this answered it'
														: 'result'}</span
										>{#if r.t !== 'result'}
											<em>· {hm(r.at)}{r.t === 'stamp' && r.by ? ' · ' + r.by : ''}</em>{/if}
									</div>
									{#if r.ref}<div class="x">{@render link(r.ref)}</div>{/if}
									{#if r.t === 'stamp' && r.line}<div class="x sl">{r.line}</div>{/if}
								</div>{/if}
						{:else}{#if !wish && !below.length}<div class="none">
									nothing came out of it yet
								</div>{/if}{/each}
					{/if}
				</div>
			{/if}
		</div>
	{/key}
</aside>
