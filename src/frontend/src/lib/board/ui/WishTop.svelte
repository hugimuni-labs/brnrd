<script lang="ts">
	// A thread's wish on top of its page, read as the record of a request and its revisions (12809, 12822). It
	// is one line until tapped: the count and the headline. Open, its rows are plain numbered lines, 1 to n on screen
	// (12824), and met rows fold to one line. A tapped row opens its short chain: when it was asked, each rewording
	// with the earlier words struck, and where it stands now; the timeline draws its line to the letters behind it.
	// A picked letter lights the rows it touched and shows the headline it replaced.
	import Mark from '../../Mark.svelte';
	import { wishMark } from '../item.ts';
	import { rowChain, shownRows, type Pick } from '../needs.ts';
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
	const shown = $derived(shownRows(rows));
	const number = $derived(new Map(shown.map((r, i) => [r.n, i + 1])));
	const live = $derived(shown.filter((r) => r.state === 'open' || r.state === 'proposed'));
	const met = $derived(shown.filter((r) => r.state === 'met'));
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
	let open = $state(false);
	// a pick that touches this wish opens it, so what it lit is in sight
	$effect(() => {
		if (picked?.kind === 'row' && picked.wish === w.wish) open = true;
		else if (picked?.kind === 'letter' && (moved || rows.some((r) => lit(w, r)))) open = true;
	});
	const lastMove = $derived(
		[...versions].reverse().find((v, k) => k < versions.length - 1 && v.letters.length)
	);

	const excerpt = (id: string, width = 40) => {
		// the letter's own first words: a quoted line is someone else's
		const lines = (b.model?.byId.get(id)?.body ?? '').split('\n').filter((l) => l.trim());
		const body = (lines.find((l) => !l.trimStart().startsWith('>')) ?? lines[0] ?? '').trim();
		return body.length > width ? body.slice(0, width - 1).trimEnd() + '…' : body || id;
	};
	// a tapped row is the whole body: the row and its story, so its letters stay in sight below
	const focus = $derived(
		picked?.kind === 'row' && picked.wish === w.wish
			? shown.find((r) => r.n === (picked as { n: number }).n)
			: undefined
	);
	// a picked letter opens the wish to the rows it touched, the rest behind 'all N rows' (12832)
	const touched = $derived(picked?.kind === 'letter' ? shown.filter((r) => lit(w, r)) : []);
	let wide = $state(false);
	$effect(() => {
		void picked;
		wide = false;
	});
	const when = (at: string | undefined) => (at ? timeLabel(at, b.now) : '');
	const pickRow = (r: Need) =>
		(picked =
			picked?.kind === 'row' && picked.wish === w.wish && picked.n === r.n
				? null
				: { kind: 'row', wish: w.wish, n: r.n });
	const pickLetter = (id: string) =>
		(picked =
			picked?.kind === 'letter' && picked.letter === id ? null : { kind: 'letter', letter: id });
	// the separator kept as a value: a template's own spaces would wrap it away
	const DOT = ' · ';
	// a row's story, oldest first: asked, each rewording, and where it stands
	type Step = { verb: string; at?: string; letter?: string; struck?: string };
	const story = (r: Need): Step[] => {
		const chain = rowChain(rows, r).reverse();
		const steps: Step[] = chain.map((row, i) => ({
			verb: i === 0 ? 'asked' : 'reworded',
			// the letter's own time, as its card in the timeline shows it; the stamp's when there is no letter
			at: (row.letter && b.model?.byId.get(row.letter)?.at) || row.at,
			letter: row.letter,
			struck: i < chain.length - 1 ? row.words : undefined
		}));
		if (r.state === 'met')
			steps.push({
				verb: r.met_by === 'checked' ? 'met, checked against a file' : 'met, on your word'
			});
		else if (r.state === 'proposed') steps.push({ verb: 'proposed, waits on you' });
		return steps;
	};
</script>

{#snippet rowItem(r: Need)}
	{@const isPicked = picked?.kind === 'row' && picked.wish === w.wish && picked.n === r.n}
	<li
		class:picked={isPicked}
		class:lit={lit(w, r)}
		data-row={r.n}
		data-row-state={r.state}
		data-trace-node={isPicked || lit(w, r) ? `row:${w.wish}:${r.n}` : undefined}
	>
		<button type="button" class="row-pick" aria-pressed={isPicked} onclick={() => pickRow(r)}>
			<span class="n">{number.get(r.n)}</span><span class="words"
				>{r.words}{#if r.state === 'proposed'}<span class="row-tag">waits on you</span>{/if}</span
			>
		</button>
		{#if isPicked}
			<ol class="row-story" aria-label="This row's story">
				{#each story(r) as step, i (i)}
					<li>
						<span class="verb">{step.verb}</span>{#if step.at}{' ' +
								when(step.at)}{/if}{#if step.letter}{DOT}<a
								class="row-letter"
								href={'#' + step.letter}
								onclick={(e) => (e.preventDefault(), pickLetter(step.letter!))}
								>{excerpt(step.letter)}</a
							>{/if}
						{#if step.struck}<del>{step.struck}</del>{/if}
					</li>
				{/each}
			</ol>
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
	{#if open}
		<div class="wish-body" id={'wish-top-' + w.wish}>
			{#if moved}
				<div class="headline-moved">
					<small>this letter set the headline, {timeLabel(moved.at, b.now)}; before it:</small>
					<del>{moved.before}</del>
				</div>
			{/if}
			{#if focus}
				<ol class="wish-top-rows">{@render rowItem(focus)}</ol>
				<button type="button" class="all-rows" onclick={() => (picked = null)}
					>all {shown.length} rows</button
				>
			{:else if touched.length && !wide}
				<p class="wish-line">{w.line}</p>
				<ol class="wish-top-rows">
					{#each touched as r (r.n)}{@render rowItem(r)}{/each}
				</ol>
				<button type="button" class="all-rows" onclick={() => (wide = true)}
					>all {shown.length} rows</button
				>
			{:else}
				<p class="wish-line">{w.line}</p>
				<ol class="wish-top-rows">
					{#each live as r (r.n)}{@render rowItem(r)}{/each}
				</ol>
			{/if}
			{#if met.length && !focus && !(touched.length && !wide)}
				<details class="rows-met">
					<summary>{met.length} met</summary>
					<ol class="wish-top-rows">
						{#each met as r (r.n)}{@render rowItem(r)}{/each}
					</ol>
				</details>
			{/if}
			{#if lastMove && !focus}
				<button
					type="button"
					class="versions"
					aria-pressed={picked?.kind === 'letter' && lastMove.letters.includes(picked.letter)}
					onclick={() => pickLetter(lastMove.letters[0])}
					>the headline was reworded {versions.length - 1}×</button
				>
			{/if}
		</div>
	{/if}
</section>
