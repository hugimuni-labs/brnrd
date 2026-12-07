<script lang="ts">
	// A thread's wish on top of its page, always open as its rows (his 12809): the rows belong to the wish and have
	// no life of their own. Met rows fold to one line. A picked row shows its earlier words in place, each with its
	// letter; a picked letter lights the rows it touched and, when it moved the headline, shows the headline before
	// and after it. The top always reads now.
	import Mark from '../../Mark.svelte';
	import { wishMark } from '../item.ts';
	import { rowChain, type Pick } from '../needs.ts';
	import type { Need, Wish } from '../types.ts';
	import { timeLabel } from '../youandme.ts';
	import { board } from './board.svelte.ts';

	let {
		w,
		picked = $bindable(null),
		lit
	}: { w: Wish; picked: Pick | null; lit: (w: Wish, row: Need) => boolean } = $props();
	const b = board();

	const rows = $derived(w.needs?.rows ?? []);
	const live = $derived(
		rows.filter((r) => r.state === 'open' || r.state === 'proposed').sort((a, c) => a.n - c.n)
	);
	const met = $derived(rows.filter((r) => r.state === 'met').sort((a, c) => a.n - c.n));
	// rows no longer on the list keep their numbers, so a list that starts at 4 says where 1 to 3 went
	const gone = (state: Need['state']) =>
		rows
			.filter((r) => r.state === state)
			.map((r) => r.n)
			.sort((a, c) => a - c);
	const rewritten = $derived(gone('changed'));
	const dropped = $derived(gone('dropped'));
	const nums = (ns: number[]) => `row${ns.length > 1 ? 's' : ''} ${ns.join(', ')}`;
	// on a phone the wish is one pinned line over the newest letters, opening to its rows on a tap
	let open = $state(false);
	const versions = $derived(w.versions ?? []);
	// the headline a picked letter moved: the version it set and the one before it
	const moved = $derived.by(() => {
		if (picked?.kind !== 'letter') return null;
		const letter = picked.letter;
		const i = versions.findIndex((v, k) => k > 0 && v.letters.includes(letter));
		return i > 0
			? { before: versions[i - 1].line, after: versions[i].line, at: versions[i].at }
			: null;
	});
	// a picked letter that touched this wish opens it, so what it lit is in sight
	$effect(() => {
		if (picked?.kind === 'letter' && (moved || rows.some((r) => lit(w, r)))) open = true;
	});
	const lastMove = $derived(
		[...versions].reverse().find((v, k) => k < versions.length - 1 && v.letters.length)
	);

	const excerpt = (id: string, width = 44) => {
		const body = (b.model?.byId.get(id)?.body ?? '').split('\n').find((l) => l.trim()) ?? '';
		return body.length > width ? body.slice(0, width - 1).trimEnd() + '…' : body || id;
	};
	const when = (id: string) => {
		const at = b.model?.byId.get(id)?.at;
		return at ? ', ' + timeLabel(at, b.now) : '';
	};
	const pickRow = (r: Need) =>
		(picked =
			picked?.kind === 'row' && picked.wish === w.wish && picked.n === r.n
				? null
				: { kind: 'row', wish: w.wish, n: r.n });
	const pickLetter = (id: string) =>
		(picked =
			picked?.kind === 'letter' && picked.letter === id ? null : { kind: 'letter', letter: id });
	// the separators kept as values: a template's own spaces would wrap them away
	const FROM = ' · from ';
	const BY = ' · by ';
	const stateWord = (r: Need) => (r.state === 'proposed' ? 'waits on you' : r.state);
</script>

{#snippet rowItem(r: Need)}
	{@const isPicked = picked?.kind === 'row' && picked.wish === w.wish && picked.n === r.n}
	<li class:picked={isPicked} class:lit={lit(w, r)} data-row={r.n} data-row-state={r.state}>
		<button type="button" class="row-pick" aria-pressed={isPicked} onclick={() => pickRow(r)}>
			<span class="n">{r.n}</span><span class="words">{r.words}</span>
		</button>
		<small
			><span class="row-state">{stateWord(r)}</span>{#if r.letter}{FROM}<a
					class="from"
					href={'#' + r.letter}
					onclick={(e) => (e.preventDefault(), pickLetter(r.letter!))}>{excerpt(r.letter)}</a
				>{when(r.letter)}{:else if r.source}{' · ' + r.source}{/if}</small
		>
		{#if isPicked}
			{@const earlier = rowChain(rows, r).slice(1)}
			{#if earlier.length}
				<ol class="row-earlier" aria-label="Earlier words">
					{#each earlier as old (old.n)}
						<li>
							<del>{old.words}</del>
							<small
								>{'row ' + old.n}{#if old.letter}{BY}<a
										class="from"
										href={'#' + old.letter}
										onclick={(e) => (e.preventDefault(), pickLetter(old.letter!))}
										>{excerpt(old.letter)}</a
									>{when(old.letter)}{/if}</small
							>
						</li>
					{/each}
				</ol>
			{:else}
				<p class="row-earlier none">never rewritten</p>
			{/if}
		{/if}
	</li>
{/snippet}

<section class="wish-top" class:open data-wish={w.wish} aria-label="The wish, now">
	<button
		type="button"
		class="wish-pin"
		aria-expanded={open}
		aria-controls={'wish-top-' + w.wish}
		onclick={() => (open = !open)}
	>
		<Mark m={wishMark(w)} />
		{#if w.needs?.total}<span class="pin-count">{w.needs.met}/{w.needs.total}</span>{/if}
		<span class="pin-line">{w.line}</span>
	</button>
	<div class="wish-body" id={'wish-top-' + w.wish}>
		<div class="meta">
			<Mark m={wishMark(w)} />
			<span>wish</span>
			{#if w.needs?.total}<span class="outline-rows">rows {w.needs.met}/{w.needs.total}</span>{/if}
			{#if lastMove}
				<button
					type="button"
					class="versions"
					aria-pressed={picked?.kind === 'letter' && lastMove.letters.includes(picked.letter)}
					onclick={() => pickLetter(lastMove.letters[0])}
					>headline: {versions.length} versions</button
				>
			{/if}
		</div>
		<p class="wish-line">{w.line}</p>
		{#if moved}
			<div class="headline-moved">
				<small>this letter moved the headline, {timeLabel(moved.at, b.now)}; before it:</small>
				<del>{moved.before}</del>
			</div>
		{/if}
		<ol class="wish-top-rows">
			{#each live as r (r.n)}{@render rowItem(r)}{/each}
		</ol>
		{#if met.length}
			<details class="rows-met">
				<summary>{met.length} met</summary>
				<ol class="wish-top-rows">
					{#each met as r (r.n)}{@render rowItem(r)}{/each}
				</ol>
			</details>
		{/if}
		{#if rewritten.length || dropped.length}
			<p class="rows-gone">
				{[
					rewritten.length ? `${nums(rewritten)} rewritten as later rows` : '',
					dropped.length ? `${nums(dropped)} dropped` : ''
				]
					.filter(Boolean)
					.join('; ')}; a row's earlier words open under it on a tap
			</p>
		{/if}
	</div>
</section>
