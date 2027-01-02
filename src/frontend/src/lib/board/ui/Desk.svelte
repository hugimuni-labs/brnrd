<script lang="ts">
	import { page } from '$app/state';
	import { pushState, replaceState } from '$app/navigation';
	import { onMount, tick, untrack } from 'svelte';
	import { board } from './board.svelte.ts';
	import {
		scopeDesk,
		projectDesk,
		type DeskRoute,
		type Picked,
		type Brief,
		type Entry
	} from '../desk.ts';
	import type { Call, DeskReference } from '../types.ts';
	import type { TimelineNode } from '../timeline.ts';
	import DeskNecklace from './DeskNecklace.svelte';
	import ThreadTimeline from './ThreadTimeline.svelte';
	import Composer from './Composer.svelte';
	import ConversationSheet from './ConversationSheet.svelte';
	import Face from './Face.svelte';
	import Mark from '../../Mark.svelte';
	import AskButtons from './AskButtons.svelte';
	import Ref from './Ref.svelte';
	import Thumbs from './Thumbs.svelte';
	import ResultStrip from './ResultStrip.svelte';
	import {
		detailText,
		evidenceLabel,
		artifact,
		deskDate,
		urgent,
		requestContext
	} from '../deskReview.ts';
	import { forgeHref, selfFileHref } from '../bead.ts';
	import { resultStrip } from '../calls.ts';
	import './desk.css';
	let { liveWords, online }: { liveWords: string; online: boolean } = $props();
	const b = board();
	const m = $derived(b.model!);
	const tabs = ['Overview', 'Threads', 'Results'] as const;
	const r = $derived<DeskRoute>(page.state.desk ?? { tab: 'Overview' });
	const projects = $derived(m.desk_projects ?? []);
	const project = $derived(projects.find((x) => x.id === r.scope));
	const scoped = (id: string) => !r.scope || project?.threads.includes(id);
	const view = $derived(scopeDesk(m, b.letters, project));
	const desk = $derived(projectDesk(view.model, view.letters, b.pending));
	const p = $derived(r.pick && scoped(r.pick.thread) ? r.pick : undefined);
	const item = $derived(p?.id ? desk.records.get(p.id) : undefined);
	const thread = $derived(p?.thread ?? 'inbox');
	const brief = $derived(
		desk.rows.find((row) => row.t.id === thread) ??
			(thread === 'inbox'
				? desk.brief(view.model.threads.find((t) => t.id === thread) ?? { id: thread })
				: undefined)
	);
	const matches = (...words: (string | undefined)[]) =>
		!r.search || words.join(' ').toLowerCase().includes(r.search.trim().toLowerCase());
	const records = $derived(
		desk.entries.filter(
			(e) =>
				scoped(e.thread) &&
				matches(
					desk.name(e),
					e.label,
					e.call?.choices?.join(' '),
					e.result?.ref,
					desk.title(e.thread),
					e.wish,
					e.id
				)
		)
	);
	const rows = $derived(
		desk.rows.filter(
			(x) =>
				scoped(x.t.id) &&
				matches(x.t.id, x.t.title, x.mine, x.yours, ...x.wishes.map((w) => w.line))
		)
	);
	const results = $derived(records.filter((e) => e.kind === 'result'));
	const shelf = $derived.by(() => {
		const filtered = results.filter((e) => !r.type || artifact(e) === r.type);
		const ids = new Set(filtered.map((e) => e.id));
		return filtered.filter((e) => !desk.successors.get(e.id)?.some((next) => ids.has(next.id)));
	});
	const requests = $derived(
		records
			.filter((e) => e.kind === 'ask' && e.call)
			.sort(
				(a, b) =>
					Number(urgent(b)) - Number(urgent(a)) ||
					(a.call?.rank ?? Infinity) - (b.call?.rank ?? Infinity)
			)
	);
	const inboxWork = $derived(records.filter((e) => e.kind === 'wish'));
	const today = $derived(new Date(b.now).toISOString().slice(0, 10));
	const checks = $derived(records.filter((e) => e.review).reverse());
	const todo = $derived(records.filter((e) => e.kind === 'result' && e.call));
	const waiting = $derived(
		rows.filter((x) => x.state === 'Waiting' && !x.items.some((e) => e.review))
	);
	const open = $derived(
		rows.filter((x) => x.state === 'Open' && !x.items.some((e) => e.call || e.review))
	);
	const heading = $derived(
		!p
			? r.tab
			: p.kind === 'result'
				? 'Delivery'
				: p.kind === 'history'
					? 'History'
					: p.kind === 'ask'
						? 'Request'
						: p.kind === 'original'
							? 'Letter'
							: p.kind === 'review'
								? 'Review'
								: 'Overview'
	);
	let list: HTMLElement;
	let detail = $state<HTMLElement>();
	function replace(changes: Partial<DeskRoute>) {
		replaceState('', { ...page.state, desk: { ...r, ...changes } });
	}
	function go(changes: Partial<DeskRoute>) {
		replace({ scroll: list?.scrollTop, detail: detail?.scrollTop });
		pushState('', {
			...page.state,
			desk: { ...r, back: r.chat ? 'Chat' : p ? heading : r.tab, ...changes }
		});
	}
	function back() {
		if (r.back) history.back();
		else replace({ chat: false, pick: undefined });
	}
	function pick(next: Picked) {
		if (!r.chat && next.kind === p?.kind && next.thread === thread && next.id === p?.id) return;
		go({ pick: next, chat: false, detail: 0 });
	}
	function inspect(e: Entry) {
		pick({ thread: e.thread, id: e.id, kind: e.kind });
	}
	function trace(id?: string, t = thread) {
		pick({ kind: 'history', thread: t, id });
	}
	function showNode(n: TimelineNode) {
		const e = desk.records.get(n.result?.delivery_id ?? n.id);
		if (e) inspect(e);
		else if (n.letter) pick({ thread, kind: 'original', id: n.letter.id });
		else trace(n.id);
	}
	function follow(ref: DeskReference) {
		const e =
			desk.records.get(ref.id) ??
			desk.records.get(ref.id + ':ask') ??
			desk.records.get('review:' + ref.id);
		if (e) inspect(e);
		else if (ref.kind === 'thread') pick({ thread: ref.thread, kind: 'thread' });
		else trace(ref.id, ref.thread);
	}
	function chat() {
		if (!r.chat) go({ chat: true });
		void tick().then(() => document.querySelector<HTMLTextAreaElement>('#compose #say')?.focus());
	}
	function discuss(e?: Entry) {
		b.discuss(
			e
				? {
						thread: e.thread,
						kind: e.kind,
						id: e.kind === 'ask' ? e.wish : e.id,
						label: e.kind === 'result' ? desk.name(e) + ' · ' + desk.revision(e) : desk.name(e)
					}
				: { kind: 'thread', thread, id: thread, label: desk.title(thread) }
		);
		chat();
	}
	function reply(c: Call, t: string) {
		b.replyToAsk(t, c.wish);
		chat();
	}
	function write() {
		b.writeTo(thread);
		chat();
	}
	function scope(id?: string) {
		go({ scope: id, pick: undefined, chat: false, scroll: 0, expanded: [], search: undefined });
	}
	function openThing(t: string, id: string, focus?: string) {
		const e =
			desk.records.get(focus ?? id) ??
			(!focus ? desk.entries.find((x) => x.wish === id && x.call) : undefined);
		if (e && !m.byId.has(id)) inspect(e);
		else trace(focus ?? id, t);
		return true;
	}
	onMount(() => {
		const old = b.go,
			home = b.home;
		b.go = async (id) => {
			if (id === 'inbox') chat();
			else pick({ thread: id, kind: 'thread' });
			await tick();
		};
		b.home = back;
		b.deskOpen = openThing;
		return () => {
			b.go = old;
			b.home = home;
			b.deskOpen = undefined;
		};
	});
	let landed = false;
	$effect(() => {
		const id = page.url.searchParams.get('thing');
		if (landed || m.partial) return;
		landed = true;
		untrack(() => {
			if (!id || page.state.desk) return;
			const e = desk.records.get(id);
			if (e) inspect(e);
			else void b.openThing(id);
		});
	});
	// Keep both panes mounted across reflow. Restore their independent positions on traversal.
	$effect(() => {
		const state = r;
		if (!state.back && state.scroll === undefined) return;
		void tick().then(() => {
			if (state !== r) return;
			if (list && state.scroll !== undefined) list.scrollTop = state.scroll;
			if (detail && state.detail !== undefined) detail.scrollTop = state.detail;
		});
	});
	const expanded = (name: string) => r.expanded?.includes(name);
	function more(name: string) {
		replace({ expanded: [...(r.expanded ?? []), name], scroll: list.scrollTop });
	}
	let plan = $state('');
	let date = $state('');
	$effect(() => {
		void p;
		plan = '';
		date = '';
	});
	function instruction() {
		const target = item?.review ? item.wish : thread;
		if (b.draft || b.attached.length || b.proposed || b.about) {
			b.sendError = 'Finish or stash your current draft before preparing a request.';
			chat();
			return;
		}
		const words =
			plan === 'Review now'
				? 'Check the existing evidence now. Keep the scheduled report. No new outreach.'
				: plan === 'Change date'
					? 'Move the scheduled review to ' + date + '.'
					: 'Pause new work at the next safe boundary. Report anything already in flight.';
		discuss(item);
		if (b.draft || b.proposed)
			b.sendError =
				'Your existing draft was kept. Finish or stash it before preparing this request.';
		if (!b.draft && !b.proposed && !b.sendError) b.typeDraft(words + ' (' + target + ')');
		plan = '';
	}
	const original = $derived(p?.id ? view.model.byId.get(p.id) : undefined);
	const classic = $derived.by(() => {
		const url = new URL(page.url);
		url.searchParams.set('board', 'classic');
		return url.href;
	});
</script>

{#snippet row(e: Entry)}
	<button type="button" class="entry" class:chosen={p?.id === e.id} onclick={() => inspect(e)}>
		{#if e.kind === 'review' || e.kind === 'wish'}<Mark m={{ kind: 'wish', state: 'work' }} />
		{:else if e.kind === 'ask'}<Mark m={{ kind: 'ask', state: e.call ? 'open' : 'done' }} />
		{:else}<Mark m={{ kind: 'delivery', state: e.call ? 'open' : 'done' }} />{/if}
		<span
			><strong>{desk.name(e)}</strong><small
				>{#if e.review}{e.review.overdue ? 'Overdue · ' : ''}{deskDate(e.at)} · {desk.title(
						e.thread
					)}
				{:else if e.kind === 'result'}{artifact(e)} · {#if desk.previous.has(e.id)}{desk.revision(
							e
						)} ·
					{/if}{e.status || (e.call ? 'Ready for review' : deskDate(e.at))} · {desk.title(e.thread)}
				{:else}{requestContext(e) || desk.title(e.thread)}{/if}</small
			></span
		><b>›</b>
	</button>
{/snippet}
{#snippet group(name: string, entries: Entry[], limit = 3)}
	{#if entries.length}
		<h3>{name} · {entries.length}</h3>
		{@const shown = entries.filter(
			(e, i) =>
				expanded(name) ||
				i < limit ||
				e.review?.overdue ||
				(e.review && e.at.slice(0, 10) === today) ||
				urgent(e)
		)}
		{#each shown as e (e.id)}{@render row(e)}{/each}
		{#if shown.length < entries.length}<button type="button" class="link" onclick={() => more(name)}
				>{#if name === 'Your next move'}Show {entries.length - shown.length} more {entries.length -
						shown.length ===
					1
						? 'decision'
						: 'decisions'} ▾{:else}All {entries.length} · {entries.length - shown.length} more →{/if}</button
			>{/if}
	{/if}
{/snippet}
{#snippet threads(name: string, items: Brief[], limit: number)}
	{#if name && items.length}<h3>{name} · {items.length}</h3>{/if}
	{#each items.slice(0, expanded(name) ? undefined : limit) as x (x.t.id)}
		<div class="undertaking" class:chosen={p?.thread === x.t.id}>
			<button type="button" class="topic" onclick={() => pick({ thread: x.t.id, kind: 'thread' })}
				><strong>{desk.title(x.t.id)}</strong><span>{x.state}</span></button
			>
			<DeskNecklace
				t={x.t}
				letters={x.letters}
				wishes={x.wishes}
				calls={x.calls}
				onclick={() => trace(undefined, x.t.id)}
			/>
			<small>{x.yours ? 'You · ' + x.yours : x.mine || x.state}</small>
		</div>
	{/each}
	{#if !expanded(name) && items.length > limit}<button
			type="button"
			class="link"
			onclick={() => more(name)}>Show {items.length - limit} more threads ▾</button
		>{/if}
{/snippet}

<div class="desk5" class:reading={!!p && !r.chat} class:talking={r.chat}>
	<section class="shelf" aria-label="Desk">
		<div class="bar">
			<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- reload current URL with classic query -->
			<a href={classic} data-sveltekit-reload title="Classic board and account" class="brand"
				>brnrd</a
			>
			<select
				aria-label="Project"
				value={r.scope ?? ''}
				onchange={(e) => scope(e.currentTarget.value || undefined)}
			>
				<option value="">All projects ▾</option>
				{#each projects as x (x.id)}<option value={x.id}>{x.id}</option>{/each}
			</select>
			<button
				type="button"
				onclick={() => replace({ search: r.search === undefined ? '' : undefined })}
				>{r.search === undefined ? 'Find' : 'Close'}</button
			>
		</div>
		<nav aria-label="Desk views">
			{#each tabs as tab (tab)}
				<button
					type="button"
					aria-pressed={tab === r.tab}
					onclick={() => go({ tab, scroll: 0, chat: false, pick: b.phone ? undefined : p })}
					>{tab}</button
				>
			{/each}
		</nav>
		{#if !online || b.error || b.live === 'offline'}<small role="status"
				>{online ? liveWords : 'Offline · showing saved work'}</small
			>{/if}
		{#if r.search !== undefined}<input
				type="search"
				aria-label="Find on Desk"
				placeholder="Find on Desk"
				value={r.search}
				oninput={(e) => replace({ search: e.currentTarget.value, scroll: 0 })}
			/>{/if}
		<div class="paper" bind:this={list}>
			{#if b.missed}<p role="status">Record unavailable · {b.missed}</p>{/if}
			<div class="title">
				<h2>{r.tab === 'Overview' ? r.scope || 'Our desk' : r.tab}</h2>
				{#if r.tab === 'Threads'}
					<select
						aria-label="State"
						value={r.filter ?? ''}
						onchange={(e) => replace({ filter: e.currentTarget.value, scroll: 0 })}
						><option value="">All states ▾</option><option>Open</option><option>Waiting</option
						><option>Finished</option></select
					>
				{:else if r.tab === 'Results'}
					<select
						aria-label="Type"
						value={r.type ?? ''}
						onchange={(e) => replace({ type: e.currentTarget.value, scroll: 0 })}
						><option value="">All types ▾</option>
						{#each [...new Set(results.map(artifact).filter(Boolean))] as kind (kind)}<option
								>{kind}</option
							>{/each}</select
					>
				{:else if project}<button type="button" onclick={() => more('Context')}>Context ▾</button
					>{/if}
			</div>
			{#if r.search}
				{#each view.letters.filter((l) => l.threads?.some(scoped) && matches(l.body, ...(l.blobs?.map((f) => f.name) ?? []))) as l (l.id)}
					<button
						type="button"
						class="link"
						onclick={() =>
							pick({ thread: l.threads?.find(scoped) ?? 'inbox', kind: 'original', id: l.id })}
						>{l.body?.slice(0, 90) || 'Attachment'} · {l.at.slice(0, 10)}</button
					>
				{/each}
			{/if}
			{#if r.tab === 'Threads'}
				<small>Recent events · newest on the left</small>
				{@const visible = rows.filter((x) => !r.filter || x.state === r.filter)}
				{@render threads('', visible, 6)}
				{#if !visible.length}<p>No matching threads.</p>{/if}
			{:else if r.tab === 'Results'}
				<small>Latest version first. Earlier versions stay with the result.</small>
				{@render group('Latest results', shelf, 12)}
				{#if !shelf.length}<p>No matching results.</p>{/if}
			{:else}
				{#if project}
					<div class="inset">
						<h4>What would count</h4>
						{project.aim || 'No aim recorded.'}
						{#if expanded('Context')}
							{#each project.goals as goal (goal)}<p>
									{m.goals?.find((g) => g.id === goal)?.next || goal}
								</p>{/each}
							{#each project.resources ?? [] as ref (ref)}<Ref {ref} />{:else}<small
									>No linked resources.</small
								>{/each}
							<small>Project membership grants no permissions.</small>
						{/if}
					</div>
				{/if}
				{@render group('Your next move', requests, 2)}
				{@render group('Open work in Inbox', inboxWork)}
				{@render threads('In progress', open, 1)}
				{@render group('My next move', checks, 1)}
				{@render threads('Waiting on others', waiting, 1)}
				{@render group('Ready to review', todo, 1)}
				{#if !inboxWork.length && !todo.length && !requests.length && !checks.length && !open.length && !waiting.length}<p
					>
						No pending items in this view.
					</p>{/if}
				{#if r.scope}<p>This filter follows you across all three tabs.</p>
					<button type="button" class="link" onclick={() => scope()}>Show all projects →</button
					>{/if}
			{/if}
		</div>
		<div class="bar bottom">
			<div><Face onclick={chat} /><button type="button" onclick={chat}>Chat</button></div>
			<button
				type="button"
				class="primary"
				onclick={() => {
					b.writeTo('inbox');
					chat();
				}}>New thought ↗</button
			>
		</div>
	</section>
	{#if p}
		<section class="inspect" aria-label="Inspector">
			<div class="bar">
				<button type="button" onclick={back}>‹ Back</button><strong>{heading}</strong
				>{#if item?.kind === 'ask'}<button type="button" onclick={() => discuss(item)}
						>Discuss this ↗</button
					>
				{:else if item?.kind === 'result'}<button type="button" onclick={() => discuss(item)}
						>Discuss in chat ↗</button
					>
				{:else}<button
						type="button"
						onclick={() => (b.wide ? replace({ pick: undefined, chat: false }) : chat())}
						>{b.wide ? 'Close ×' : 'Chat ↗'}</button
					>{/if}
			</div>
			<div class="paper messages" bind:this={detail}>
				{#if p.kind === 'history' && brief}
					<h2>{desk.title(thread)}</h2>
					{#key thread}
						<ThreadTimeline
							t={brief.t}
							letters={brief.letters}
							wishes={brief.wishes}
							projectWishes={view.model.wishes}
							calls={brief.calls}
							desk
							provenance
							focus={p.id ?? null}
							oninspect={showNode}
							ontrace={(id) => trace(id ?? undefined)}
							onreply={reply}
							onwrite={write}
							onoriginal={(l) => pick({ kind: 'original', thread, id: l.id })}
						/>
					{/key}
				{:else if p.kind === 'original'}
					{#if original}<h4>{original.person ? 'You' : original.from} · {original.at}</h4>
						<p class="original-letter">{original.body}</p>
						<Thumbs letter={original} /><button
							type="button"
							class="link"
							onclick={() => trace(original.id)}>What followed →</button
						>
					{:else}<p>Original letter unavailable.</p>{/if}
				{:else if p.kind === 'thread' && brief}
					<h4>Thread / {brief.state}</h4>
					<h2>{desk.title(thread)}</h2>
					<p>
						{brief.wishes.find((w) => w.line !== desk.title(thread) && w.sender !== 'resident')
							?.line ||
							brief.items.find((e) => e.result)?.label ||
							'No brief recorded.'}
					</p>
					<div class="inset">
						<h4>Your part</h4>
						{brief.yours || 'No decision requested.'}
						<h4>My part</h4>
						{brief.mine || (brief.state === 'Finished' ? 'Finished.' : 'No next move recorded.')}
					</div>
					{#each brief.items.filter((e) => e.call || e.review || e.kind === 'wish') as e (e.id)}{@render row(
							e
						)}{/each}
					<button type="button" class="link" onclick={() => trace()}
						>History &amp; requirements →</button
					>
					<button type="button" class="link" onclick={write}>Write to thread ↗</button>
				{:else if item}
					{@const w = desk.work.get(item.wish)}
					{@const strip = resultStrip(item.result, item.call)}
					{@const before = desk.previous.get(item.id)}
					<small
						>{desk.title(thread)} · {item.kind === 'result'
							? artifact(item) + ' · ' + desk.revision(item)
							: deskDate(item.at)}</small
					>
					{@const headingText = desk.name(item)}
					{@const body = detailText(headingText, item.label)}
					<h2>{headingText}</h2>
					{#if body && body !== (item.result?.ref ?? item.call?.ref)}<p class="original-letter">
							{body}
						</p>{/if}
					{#if item.kind === 'wish'}
						{#each w?.says ?? [] as source (source)}
							<p>{source.quote}</p>
						{/each}
						{#each w?.needs?.rows.filter((n) => n.state === 'open' || n.state === 'proposed') ?? [] as need (need.n)}
							<p>Still open · {need.words}</p>
						{/each}
					{:else if item.kind === 'ask'}
						<p>
							{item.call?.why ||
								item.status ||
								(item.call ? item.call.next : 'No current request.')}
						</p>
						{#if item.call}
							{#if item.call.blocks}<h4>What this unlocks</h4>
								<p>{item.call.blocks}</p>{/if}
							{#each item.call.steps ?? [] as step, i (i)}<p>{step}</p>{/each}
							{#if item.call.rec}<div class="inset">{item.call.rec}</div>{/if}
							<AskButtons
								call={item.call}
								{thread}
								onReply={() => item?.call && reply(item.call, thread)}
							/>
						{/if}
					{:else if item.review}
						<p>{item.review.because}</p>
						<div class="inset">
							<h4>Last evidence</h4>
							{#if w?.results?.length}{#each w.results as result, i (result.delivery_id ?? i)}<p>
										{result.line}
										<Ref ref={result.ref} />
									</p>{/each}
							{:else}Unknown · No result recorded.{/if}
						</div>
						<h4>What I’ll check</h4>
						<p>{item.review.expect}</p>
						<button type="button" class="link" onclick={() => (plan = 'Review now')}
							>Review now</button
						>
						<button type="button" class="link" onclick={() => (plan = 'Change date')}
							>Change date</button
						>
						{#each projects.filter((x) => x.goals.includes(item?.goal ?? '')) as x (x.id)}
							<button type="button" class="link" onclick={() => scope(x.id)}
								>{x.id} · Filter Desk →</button
							>
						{/each}
					{:else}
						{@const ref = item.result?.ref ?? item.call?.ref}
						{@const href =
							ref &&
							(forgeHref(ref) ||
								(strip?.kind === 'file' || item.result?.kind === 'box'
									? selfFileHref(ref, view.model.threads)
									: null))}
						{#if b.demo && strip && strip.ref.startsWith('demo/')}
							<ResultStrip strip={{ ...strip, detail: strip.ref }} />
						{:else if href && ref}
							<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- verified external destination -->
							<a class="evidence" {href} target="_blank" rel="noopener noreferrer"
								>Open {artifact(item).toLowerCase()} · {evidenceLabel(ref, strip?.host)} ↗</a
							>
						{:else if ref && ref !== desk.name(item)}<p><Ref {ref} /></p>{/if}
						<small>{item.status || (item.call ? 'Ready for review' : 'Decision unavailable')}</small
						>
						{#if before}<button type="button" class="link" onclick={() => inspect(before)}
								>Replaces {desk.name(before)} · {desk.revision(before)}</button
							>{/if}
						{#each desk.successors.get(item.id) ?? [] as after (after.id)}
							<button type="button" class="link" onclick={() => inspect(after)}
								>New revision · {desk.name(after)} →</button
							>
						{/each}
						{#if item.call && !item.call.delivery_id}<p>
								Revision ID unavailable. Discuss this delivery before deciding.
							</p>{/if}
						{#if item.call?.delivery_id}<h4>What you accept</h4>
							<p>This revision only. Other requests stay open.</p>{/if}
						{@const needs =
							w?.needs?.rows.filter((n) => n.state === 'open' || n.state === 'proposed') ?? []}
						{@const related = desk.related(item)}
						{#if needs.length || related.length}
							<h4>Still open</h4>
							{#each needs as need (need.n)}<p>{need.words}</p>{/each}
							{#each related as e (e.id)}{@render row(e)}{/each}
						{/if}
					{/if}
					<div>
						<button
							type="button"
							class="link"
							onclick={() => trace(item?.kind === 'review' ? item.wish : item?.id)}
							>Trace this {item.kind === 'result'
								? 'delivery'
								: item.kind === 'wish'
									? 'work'
									: item.kind} →</button
						>
					</div>
					{#if item.kind !== 'result' && item.kind !== 'ask'}<button
							type="button"
							class="link"
							onclick={() => discuss(item)}>Discuss in chat ↗</button
						>{/if}
					<button type="button" class="link" onclick={() => pick({ thread, kind: 'thread' })}
						>{desk.title(thread)} →</button
					>
				{:else}<p>Record unavailable. No action taken.</p>{/if}
				{#if plan}
					<div class="inset">
						<h4>{plan}</h4>
						{#if plan === 'Change date'}<input
								aria-label="Review date"
								type="date"
								bind:value={date}
							/>{:else if plan === 'Review now'}Check early and keep the scheduled report. No new
							outreach.{:else}Ask to pause new work at a safe boundary. This won’t cancel operations
							in flight.{/if}
						<p>Confirm by sending in Chat.</p>
						<button type="button" class="link" onclick={() => (plan = '')}>Cancel</button><button
							type="button"
							class="link"
							disabled={plan === 'Change date' && !date}
							onclick={instruction}>Draft request ↗</button
						>
					</div>
				{/if}
				{#if b.sendError}<p role="alert">{b.sendError}</p>{/if}
			</div>
			{#if item?.kind !== 'ask'}<div class="bar bottom">
					{#if p.kind === 'result' && item?.call?.delivery_id}
						{@const call = item.call}
						<button
							type="button"
							disabled={b.sending.has(call.wish)}
							onclick={() => {
								b.correctResult(
									desk.work.get(call.wish)?.thread || thread,
									call.wish,
									call.delivery_id!
								);
								chat();
							}}>Ask for changes</button
						>
						<button
							type="button"
							class="primary"
							disabled={b.sending.has(call.wish) || !online}
							onclick={() => b.answer(call.wish, 'agree', call.delivery_id)}>Accept delivery</button
						>
					{:else}
						{#if (p.kind === 'thread' && brief?.state !== 'Finished') || p.kind === 'review'}<button
								type="button"
								onclick={() => {
									plan = 'Pause';
									void tick().then(() => detail?.scrollTo(0, detail.scrollHeight));
								}}>Pause</button
							>
						{:else}<button type="button" onclick={() => pick({ thread, kind: 'thread' })}
								>Overview</button
							>{/if}
						{#if item?.kind !== 'result'}<button
								type="button"
								class="primary"
								onclick={() => discuss(item)}>{item ? 'Discuss' : 'Steer in chat'} ↗</button
							>{/if}
					{/if}
				</div>{/if}
		</section>
	{/if}
	<section class="talk" aria-label="Chat">
		<div class="bar">
			<button type="button" onclick={back}>{b.wide ? 'Chat' : '‹ ' + (r.back || r.tab)}</button
			><strong>{b.wide ? 'Main conversation' : 'Chat'}</strong><Face onclick={back} />
		</div>
		<ConversationSheet />
		<Composer desk chatOutbox onInspect={follow} />
	</section>
</div>

<style>
	:global(.brd .desk5) .entry:focus-visible,
	:global(.brd .desk5) .inspect :global(:focus-visible) {
		outline: 2px solid var(--action);
		outline-offset: 2px;
	}
	:global(.brd .desk5) .inspect .paper h4 {
		margin-top: 16px;
	}
	:global(.brd .desk5) .shelf .entry strong {
		line-height: 21px;
	}

	:global(.brd .desk5) .inspect .paper h2 {
		font:
			600 22px/27px -apple-system,
			BlinkMacSystemFont,
			Arial,
			sans-serif;
		letter-spacing: -0.015em;
		margin-block: 7px 12px;
	}
	:global(.brd .desk5) .inspect .paper p {
		font:
			400 16px/23px -apple-system,
			BlinkMacSystemFont,
			Arial,
			sans-serif;
	}
	:global(.brd .desk5) .shelf .entry small,
	:global(.brd .desk5) .inspect small {
		font-size: 14px;
		line-height: 19px;
	}
	:global(.brd .desk5) .shelf .entry strong,
	:global(.brd .desk5) .shelf .entry small {
		display: block;
		overflow: visible;
	}
	:global(.brd .desk5) .entry {
		padding-block: 9px;
	}
	:global(.brd .desk5) .entry:active {
		background: #eadcc5;
	}
	:global(.brd .desk5) .inspect .bar button {
		white-space: normal;
		overflow: visible;
		min-height: 44px;
	}
	:global(.brd .desk5) .inspect .bar {
		padding-inline: 12px;
	}
	:global(.brd .desk5) .inspect .evidence {
		display: inline-block;
		padding-block: 12px;
		color: var(--action);
		text-decoration: underline;
	}
	:global(.brd .desk5) .inspect :global(.ask-buttons button[data-act]) {
		min-height: 44px;
		font-size: 16px;
		max-width: 100%;
		white-space: normal;
	}
</style>
