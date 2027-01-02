<script lang="ts">
	import { durationLabel } from '../../runLedger.ts';
	import { tick, untrack } from 'svelte';
	import { SvelteSet } from 'svelte/reactivity';
	import { board } from './board.svelte.ts';
	import { chatLinks, handedOver, CLAMP_LINES, dayLabel, timeLabel } from '../youandme.ts';
	import { firstWords, routedLine, routedPairs } from '../routed.ts';
	import { deliveries } from '../item.ts';
	import { byAt, dated, stepText, threadColour } from '../text.ts';
	import Thumbs from './Thumbs.svelte';
	import Fold from './Fold.svelte';
	import { replyGesture } from './reply.ts';
	import type { Activity, Letter, DeskReference } from '../types.ts';
	import { allCalls, callKey, resultStrip } from '../calls.ts';
	import { provenanceGraph } from '../provenance.ts';
	import { timeline, timelineWishes, type TimelineNode } from '../timeline.ts';
	import Mark from '../../Mark.svelte';
	import { kindWord } from '../../marks.ts';
	import TraceLines from './TraceLines.svelte';
	import Linked from './Linked.svelte';
	import AskLinked from './AskLinked.svelte';
	import TimelineActions from './TimelineActions.svelte';
	import ResultStrip from './ResultStrip.svelte';
	import { gutterWidth, TimelineTrace } from './timelineTrace.svelte.ts';
	import { GLINT_A, GLINT_B, LINE, N, TEXTURE, tile } from '../dither.ts';

	let {
		letters,
		events = [],
		loading = false
	}: { letters: Letter[]; events?: Activity[]; loading?: boolean } = $props();
	const b = board();
	let list = $state<HTMLDivElement>();
	const phone = $derived(b.phone);
	const callTrace = $derived(b.inspected ? null : b.activeCallTrace);
	// The chat's own page has a letter's words without the ledger's ids (plain.py for_person), so the same heading
	// reads `Delivered: ` there and carries no wish.
	const receiptHeading = /^(?:delivered &(w-[a-z0-9]+)|Delivered): ([^\r\n]*)\r?\n/i;
	// `stamped`: the loom named the delivery on the letter, so its first line is the result the card already shows
	function receiptDetail(body: string, summary?: string, ref?: string, stamped = false) {
		const heading = receiptHeading.exec(body);
		if (!heading) return { title: '', tail: body, matched: false };
		const text = body.slice(heading[0].length);
		const first = text.split('\n', 1)[0];
		const prefix = summary && ref ? `${summary}: ${ref}` : '';
		const matched = !!prefix && (text === prefix || text.startsWith(prefix + '\n'));
		const tail = matched
			? text.slice(prefix.length)
			: stamped && !text.startsWith('Reply ok to accept')
				? text.slice(first.length)
				: text;
		return {
			title: heading[2],
			tail: tail.replace(/(?:^|\n)Reply ok to accept, or say what is off\.(?=\n|$)/, '').trim(),
			matched
		};
	}
	// Older receipts lack an ID. Only fold when the generated receipt
	// identifies exactly one historical result.
	function receiptId(letter: Letter) {
		if (letter.person) return undefined;
		if (letter.delivery_receipt) return letter.delivery_receipt;
		if (letter.re) return undefined;
		const body = letter.body ?? '';
		const heading = receiptHeading.exec(body);
		if (!heading) return undefined;
		const matches = (b.model?.wishes ?? [])
			.filter((w) => (heading[1] ? w.wish === heading[1] : w.line === heading[2]))
			.flatMap((w) => deliveries(w, []).map((d) => d.result))
			.filter((r) => r.delivery_id && receiptDetail(body, r.line, r.ref).matched);
		return matches.length === 1 ? matches[0].delivery_id : undefined;
	}
	const receipts = $derived(
		new Map(
			letters.flatMap((letter) => {
				const id = receiptId(letter);
				return id ? [[id, letter] as const] : [];
			})
		)
	);
	// Older ask letters can exist after the call has left the board snapshot.
	const askHeading = /^ask (w-[a-z0-9]{12,}) from \S+?: /;
	const askId = (letter: Letter) => !letter.person && askHeading.exec(letter.body ?? '')?.[1];
	const askLetters = $derived(
		new Map(
			letters.flatMap((letter) => {
				const id = askId(letter);
				return id ? [[id, letter] as const] : [];
			})
		)
	);
	const wishes = $derived.by(() => {
		const ids = new Set(letters.map((letter) => letter.id));
		const all = b.model?.wishes ?? [];
		return timelineWishes(
			all.filter(
				(wish) =>
					wish.says?.some((say) => ids.has(say.id)) ||
					askLetters.has(wish.wish) ||
					(receipts.size > 0 &&
						Array.isArray(wish.results) &&
						wish.results.some((r) => r.delivery_id && receipts.has(r.delivery_id))) ||
					(callTrace?.thread === 'inbox' && callTrace.wish === wish.wish)
			),
			all
		);
	});
	// A step noted on the way was never handed to the person: under the wish's own line it read as the finished thing.
	// It stays a step when its merge later makes it count as delivered (`held`).
	// Desk has its own History. Keep each real message in Chat, including the original
	// question or receipt, without injecting a second copy as a timeline card.
	const nodes = $derived.by(() => {
		if (b.deskMode) return [];
		const internalDeliveries = new Set(
			(b.model?.wishes ?? []).flatMap(({ results }) =>
				Array.isArray(results)
					? results.filter((r) => !handedOver(r)).map((r) => r.delivery_id)
					: []
			)
		);
		const chatWishes = wishes.map((wish) => ({
			...wish,
			results: Array.isArray(wish.results) ? wish.results.filter(handedOver) : wish.results
		}));
		const ids = new Set(wishes.map((wish) => wish.wish));
		const mail = new Set(letters.map((letter) => letter.id));
		const calls = allCalls(b.model?.threads ?? [])
			.filter((call) => !call.delivery_id || !internalDeliveries.has(call.delivery_id))
			.filter(
				(call) =>
					ids.has(call.wish) ||
					(call.kind === 'ask' &&
						(askLetters.has(call.wish) || !!(call.letter && mail.has(call.letter)))) ||
					(callTrace?.thread === 'inbox' && callTrace.key === callKey(call)) ||
					!!(call.delivery_id && receipts.has(call.delivery_id))
			);
		return timeline({ id: 'inbox' }, chatWishes, letters, calls, b.pending).filter(
			(node): node is TimelineNode => 'mark' in node && dated(node)
		);
	});
	const graph = $derived(provenanceGraph(nodes, wishes));
	const trace = new TimelineTrace(() => graph);
	const trail = $derived(trace.trail);
	$effect(() => {
		const request = callTrace;
		if (phone && request?.thread === 'inbox') trace.selected = request.item;
	});

	// The letter an ask was asked in shows as the ask's own card; shown again as a plain letter it read twice (his
	// screenshot, 2026-12-15). Only where the card is on this screen.
	const sourceFor = (node: TimelineNode) =>
		node.askStatus && node.wish
			? node.askLetter
				? (letters.find((letter) => letter.id === node.askLetter) ??
					b.model?.byId.get(node.askLetter))
				: askLetters.get(node.wish)
			: undefined;
	// The card that shows each letter, by the letter's id: one letter can ask two things, and its text stands once.
	const askMails = $derived.by(() => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- temporary index for this derivation
		const cards = new Map<string, string>();
		for (const node of nodes) {
			const source = sourceFor(node);
			if (source && !cards.has(source.id)) cards.set(source.id, node.id);
		}
		return cards;
	});
	// my own words in an ask's letter: older ones open with the ask's id and thread
	const spoken = (letter: Letter) =>
		askId(letter) ? (letter.body ?? '').replace(askHeading, '') : letter.body;
	const routed = $derived(routedPairs(b.deskMode ? [] : letters));
	const links = $derived(chatLinks(b.deskMode ? b.model : null));
	function inspect(ref: DeskReference) {
		if (ref.kind === 'thread') return void b.go(ref.thread);
		const id = ref.kind === 'ask' ? ref.id + ':ask' : ref.id;
		b.deskOpen?.(ref.thread, id, id);
	}

	function deliveryLink(ref?: string) {
		if (!ref) return undefined;
		try {
			const url = new URL(ref);
			return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password
				? url
				: undefined;
		} catch {
			return undefined;
		}
	}
	const represented = $derived(
		new Set(
			nodes.filter((n) => n.mark.kind === 'delivery' && (n.result || n.call?.ref)).map((n) => n.id)
		)
	);
	const foldedReceipt = (letter: Letter) => {
		const id = receiptId(letter);
		return id != null && represented.has(id) && receipts.get(id)?.id === letter.id;
	};
	const items = $derived(
		[
			...letters
				.filter(dated)
				.filter(
					(letter) =>
						!askMails.has(letter.id) && !routed.shown.has(letter.id) && !foldedReceipt(letter)
				)
				.map((letter) => ({
					id: letter.from_draft ? letter.from_draft + ':' + (letter.body ?? '') : letter.id,
					at: letter.pressed_at ?? letter.at,
					letter
				})),
			...routed.pairs.map((pair) => ({ id: pair.letter.id, at: pair.letter.at, routed: pair })),
			...nodes.filter((node) => !node.letter).map((node) => ({ id: node.id, at: node.at, node })),
			...events.filter(dated).map((event, i) => ({ id: 'event-' + i, at: event.at, event }))
		].sort(byAt)
	);
	// Replying to a message more than a screen up (board-lens row 6): the messages between it and the box fold into one
	// 'n hidden' row that opens on a click, so the dot's rail runs a short way, not across the screen.
	let folded = $state<string | null>(null);
	$effect(() => {
		const id = b.deskMode ? undefined : b.replying?.id;
		untrack(() => {
			folded = null;
			if (!id || !list) return;
			const key = CSS.escape(id);
			const row = list.querySelector<HTMLElement>(
				`[data-letter="${key}"], [data-ask-letter="${key}"]`
			);
			const pane = list.closest<HTMLElement>('.messages');
			const end = list.lastElementChild;
			if (!row || !pane || !end) return;
			const gap = end.getBoundingClientRect().bottom - row.getBoundingClientRect().bottom;
			if (gap <= pane.clientHeight) return;
			folded = id;
			void tick().then(() => (pane.scrollTop = pane.scrollHeight));
		});
	});
	const foldAt = $derived(
		folded
			? items.findIndex(
					(item) =>
						item.id === folded ||
						('letter' in item && item.letter?.id === folded) ||
						('node' in item && item.node && sourceFor(item.node)?.id === folded)
				)
			: -1
	);
	const hidden = $derived(foldAt >= 0 ? items.length - foldAt - 1 : 0);
	const rows = $derived(hidden ? items.slice(0, foldAt + 1) : items);
	const opened = new SvelteSet<string>();
	// An ask that waits for him shows its whole message: folded, "my three picks?" stood without the picks (his letter,
	// 2026-12-23). `shut` holds the ones he folded himself.
	const shut = new SvelteSet<string>();
	const whole = (id: string, waiting = false) => opened.has(id) || (waiting && !shut.has(id));
	// the loom sends no `body` for a letter with no words (a picture alone): nothing to clamp
	const long = (body = '') => body.split('\n').length > CLAMP_LINES || body.length > 200;
	function openItem(node: TimelineNode) {
		const call = node.call;
		if (!phone) {
			if (call) b.choose(callKey(call), 'inbox');
			else b.choose(node.id, 'inbox', node.wish);
		} else if (call?.kind === 'verdict' && trace.selected !== node.id)
			b.choose(callKey(call), null);
		else trace.toggle(node.id);
	}
	// a letter grows in place on every screen; only a wish or a call on the phone selects a trace
	function toggle(id: string, open = opened.has(id)) {
		if (open) {
			opened.delete(id);
			shut.add(id);
		} else {
			opened.add(id);
			shut.delete(id);
		}
	}
	// The bar over the write box says a new ask is there. Once the ask's own buttons are on the screen it says the same
	// thing twice, so it goes.
	$effect(() => {
		const wish = b.fresh;
		if (!wish || !list || !nodes.some((node) => node.item === wish + ':ask')) return;
		const buttons = list.querySelector(`[data-item="${CSS.escape(wish)}:ask"] .ask-buttons`);
		if (!buttons) return;
		const seen = new IntersectionObserver(
			(entries) => {
				if (entries.some((entry) => entry.isIntersecting) && b.fresh === wish) b.fresh = null;
			},
			{ threshold: 1 }
		);
		seen.observe(buttons);
		return () => seen.disconnect();
	});
	const eventLabel: Record<Activity['kind'], string> = {
		delivered: 'Result sent',
		ask: 'Asked you',
		agree: 'You accepted it',
		correct: 'You asked for a change',
		merged: 'Merged',
		opened: 'Pull request opened'
	};
	const day = (at: string) => new Date(at).toDateString();
	// his reply names my message by `re`: its first words, one line above his own
	const answered = (re: string) =>
		letters.find((l) => l.id === re || l.id === 'letter:' + re) ?? b.model?.byId.get(re);
	// the first words of the letter a reply answers, on one line; null when it is not known
	const quoted = (re: string) => {
		const parent = answered(re);
		const delivered = !parent?.person && receiptHeading.exec(parent?.body ?? '')?.[2];
		const words = stepText(delivered || parent?.body || '')
			.replace(/^ask w-[a-z0-9]{12,} from \S+?: /, '')
			.replace(/\s+/g, ' ')
			.trim();
		return words || null;
	};
	// the letter answered, where it stands in this chat; one older than the page loaded is found by the board
	function goTo(id: string) {
		const key = CSS.escape(id);
		const row = list?.querySelector<HTMLElement>(
			`[data-letter="${key}"], [data-ask-letter="${key}"]`
		);
		if (!row) return void b.openThing(id, 'inbox');
		row.scrollIntoView({ block: 'center', behavior: 'instant' });
		b.highlight = id;
		setTimeout(() => {
			if (b.highlight === id) b.highlight = null;
		}, 1800);
	}
	// his letter written with a thread's dot on the box (board-lens): it stands here, carrying that thread's dot
	const about = (l: Letter) => (l.person ? l.threads?.find((t) => t !== 'inbox') : undefined);
	const mine = (l: Letter) => !l.person && !l.notice && l.from !== 'loom';
	// a handoff: a sub-wish handed to a thread, named by its thread and linked up to the parent wish it hangs from
	const handoffLabel = (h: { thread?: string }) => (h.thread ? `handoff → ${h.thread}` : 'handoff');
	const parentLine = (id: string) => {
		const line = stepText(b.model?.wishes.find((w) => w.wish === id)?.line ?? '')
			.replace(/\s+/g, ' ')
			.trim();
		return line ? (line.length > 60 ? line.slice(0, 59).trimEnd() + '…' : line) : id;
	};
	// the wish's glitter (wish-glow): a still dither on its edge, two glint bands that fade in and out on it
	const EDGE = tile(N, ...LINE);
	const HAZE = tile(N, ...TEXTURE);
	const GLINT_A_TILE = tile(N, ...GLINT_A);
	const GLINT_B_TILE = tile(N, ...GLINT_B);
</script>

<!-- a letter's own block: its text whole or folded. An ask's card shows its letter with the same one, under the
     card's own mark and time (`stamp` off) -->
{#snippet message(
	letter: Letter,
	key: string,
	words: string | undefined,
	stamp: boolean,
	open: boolean
)}
	<div
		class="say"
		role="button"
		tabindex="0"
		aria-expanded={open}
		onclick={() => String(getSelection() ?? '') || toggle(key, open)}
		onkeydown={(e) => {
			if (e.target !== e.currentTarget || (e.key !== 'Enter' && e.key !== ' ')) return;
			e.preventDefault();
			toggle(key, open);
		}}
	>
		<!-- what it answers: its first words on the time's line, after a ↩︎, never a row of its own (board-lens
	     row 1; reply-look: a ring in the gutter said nothing); a tap goes to it -->
		<span class="at"
			>{#if letter.re && quoted(letter.re)}{#if stamp && !b.deskMode}<span class="when"
						>{timeLabel(letter.pressed_at ?? letter.at, b.now)}</span
					>{/if}<button
					type="button"
					class="quote-line"
					title={'Answers: ' + quoted(letter.re)}
					onclick={(e) => {
						e.stopPropagation();
						goTo(answered(letter.re!)!.id);
					}}><span class="quote-words">{quoted(letter.re)}</span></button
				>{:else if stamp && !b.deskMode}{timeLabel(
					letter.pressed_at ?? letter.at,
					b.now
				)}{/if}</span
		>
		{#if letter.body}<span class="body" class:clamp={!open && !b.deskMode}
				>{#if letter.person}<AskLinked text={words} />{:else}<Linked
						text={words}
						markdown={true}
					/>{/if}</span
			>{/if}
		{#if !b.deskMode && long(letter.body)}<span class="more">{open ? 'Less' : 'More'}</span>{/if}
	</div>
{/snippet}
{#snippet facts(letter: Letter)}
	{#if letter.threads?.length}<span>{letter.threads.join(', ')}</span>{/if}
	<span>{letter.id}</span>
	{#if letter.page}
		<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- an external live page -->
		<a href={letter.page.url} target="_blank" rel="noopener noreferrer">{letter.page.name}</a>
	{/if}
{/snippet}

<div
	class="you"
	class:desk-messages={b.deskMode}
	class:traced={phone && trace.hasLinks}
	bind:this={list}
	style:--trace-gutter={gutterWidth + 'px'}
	style:--dither-edge={EDGE}
	style:--dither-haze={HAZE}
	style:--glint-a={GLINT_A_TILE}
	style:--glint-b={GLINT_B_TILE}
>
	{#if trail?.edges.length}<TraceLines {list} edges={trail.edges} tag="div" glow />{/if}
	{#each rows as item, i (item.id)}
		{#if i === 0 || day(rows[i - 1].at) !== day(item.at)}
			<div class="day">
				{dayLabel(item.at, b.now)}{#if b.deskMode}
					/ Main Chat{/if}
			</div>
		{/if}
		{#if 'routed' in item && item.routed}
			{@const pair = item.routed}
			<div class="routed" data-routed={pair.thread}>
				<span class="at">{timeLabel(pair.letter.at, b.now)}</span>
				<button
					type="button"
					class="routed-line"
					data-letter={pair.letter.id}
					onclick={() => void b.go(pair.thread)}>{routedLine(pair.thread, pair.letter)}</button
				>
				{#if pair.answer}<button
						type="button"
						class="routed-answer"
						title={'Open ' + pair.thread}
						onclick={() => void b.go(pair.thread)}>{firstWords(pair.answer.body)}</button
					>{/if}
			</div>
		{:else if 'letter' in item && item.letter}
			{@const letter = item.letter}
			{@const open = opened.has(item.id)}
			{@const decision =
				!b.deskMode &&
				letter.person &&
				letter.wish &&
				['agree', 'correct', 'drop'].includes(letter.verdict ?? '')}
			{@const decisionWish = decision
				? b.model?.wishes.find((w) => w.wish === letter.wish)
				: undefined}
			{@const words =
				decision && ['agree', 'done'].some((act) => letter.body === `${act} &${letter.wish}`)
					? ''
					: b.deskMode
						? letter.body
						: spoken(letter)}
			{@const queued =
				letter.id === letter.from_draft ? b.outbox.find((q) => q.id === letter.id) : undefined}
			<article
				class:his={letter.person}
				class:decision-row={!!decision}
				class:open
				class:trace-parent={trail?.parents.has(letter.id)}
				class:trace-dim={trail && !trail.visible.has(letter.id)}
				data-trace-node={phone ? letter.id : undefined}
				class:highlight={b.highlight === letter.id}
				class:about-on={b.replying?.id === letter.id}
				data-letter={letter.id}
				data-chat-message={letter.from_draft ?? letter.id}
				data-outbox={queued?.id}
				use:replyGesture={mine(letter) ? () => b.startReply(letter) : null}
			>
				{#if b.deskMode}
					<div class="speaker">
						<Mark
							m={{
								kind: 'letter',
								state: letter.person ? (letter.processed ? 'processed' : 'sent') : 'res'
							}}
						/>
						<strong>{letter.person ? 'You' : letter.notice ? 'Notice' : 'brnrd'}</strong>
						<time datetime={item.at}>{timeLabel(item.at, b.now)}</time>
					</div>
				{/if}
				{#if b.replying?.id === letter.id}<span
						class="about-dot"
						data-about-dot
						style:--dot={b.aboutColour}
						aria-hidden="true"
					></span>{/if}
				<!-- a div, not a button: a held mouse selects text in a div in every engine, and in no WebKit button -->
				{#if decision}
					<button
						type="button"
						class="decision"
						onclick={() =>
							void b.openThing(letter.wish!, decisionWish?.thread ?? 'inbox', letter.delivery_id)}
					>
						<span class="at">{timeLabel(letter.pressed_at ?? letter.at, b.now)}</span>
						<span
							>{letter.verdict === 'agree'
								? 'You accepted'
								: letter.verdict === 'correct'
									? 'You asked for a change'
									: 'You dropped'}: {decisionWish?.line ??
								receiptHeading.exec(letter.body ?? '')?.[2] ??
								'this delivery'}</span
						>
					</button>
				{/if}
				{#if !decision || words}
					{@render message(letter, item.id, words, true, open)}
				{/if}
				{#if !b.deskMode && about(letter)}{@const thread = about(letter)!}<button
						type="button"
						class="thread-dot"
						style:--dot={threadColour(thread)}
						title={'About ' + thread}
						aria-label={'About ' + thread + ', open it'}
						onclick={() => void b.go(thread)}
					></button>{/if}
				<Thumbs {letter} files={queued?.files} />
				{#if b.deskMode}
					{@const aboutRef = letter.desk?.about}
					{@const result = links.results.get(letter.delivery_id ?? receiptId(letter) ?? '')}
					{@const question = links.asks.get(letter.id)}
					{#if aboutRef}<button type="button" class="followed" onclick={() => inspect(aboutRef)}
							>About {aboutRef.label} ↗</button
						>{/if}
					{#if result}<button type="button" class="followed" onclick={() => inspect(result)}
							>{result.label} ↗</button
						>{/if}
					{#if question}<button type="button" class="followed" onclick={() => inspect(question)}
							>Open request →</button
						>{/if}
					{#each links.following.get(letter.id) ?? [] as [thread, line] (thread)}
						<button
							type="button"
							class="followed"
							onclick={() => b.deskOpen?.(thread, letter.id, letter.id)}
							>{line} · What followed →</button
						>
					{:else}
						{#if about(letter) && !aboutRef && !result}<button
								type="button"
								class="followed"
								onclick={() => void b.go(about(letter)!)}>{about(letter)} →</button
							>{/if}
					{/each}
				{/if}
				{#if queued}
					<div class="chat-queue">
						<span role="status"
							>{queued.held ||
								b.outboxFailures.get(queued.id) ||
								'not sent yet, kept on this device'}</span
						>
						{#if queued.blocksQueue && b.outbox.some((q) => !q.held && q.at >= queued.at)}
							<span>the others wait for this one</span>
						{/if}
						<button
							type="button"
							disabled={b.activeSend === queued.id}
							onclick={() => b.retryQueued(queued.id)}>Retry</button
						>
						<button
							type="button"
							disabled={b.activeSend === queued.id}
							onclick={() => b.dropQueued(queued.id)}>drop</button
						>
					</div>
				{/if}
				{#if letter.timing}
					<div class="reply-time">
						{#if letter.timing.intake_to_read === null}
							Read time unavailable
						{:else}
							Received to read {durationLabel(letter.timing.intake_to_read)}
						{/if}
						{#if letter.timing.read_to_reply !== null}
							<span> · Read to reply {durationLabel(letter.timing.read_to_reply)}</span>
						{:else if letter.timing.replied}
							<span> · Reply time unavailable</span>
						{:else}
							<span> · No confirmed reply</span>
						{/if}
					</div>
				{/if}
				{#if askId(letter) && (!b.deskMode || !links.asks.has(letter.id))}
					<p class="ask-status">Status unavailable</p>
					<button type="button" class="reply ask-reply" onclick={() => b.startReply(letter)}
						>Reply</button
					>
				{/if}
				{#if mine(letter) && !askId(letter)}<button
						type="button"
						class="reply-to"
						aria-label="Reply to this message"
						title="Reply to this message"
						onclick={() => b.startReply(letter)}>↩︎</button
					>{/if}
				{#if open}
					<div class="details">
						{@render facts(letter)}
						{#if mine(letter) && !askId(letter)}<button
								type="button"
								class="reply-link"
								onclick={() => b.startReply(letter)}>Reply</button
							>{/if}
					</div>
				{/if}
			</article>
		{:else if 'node' in item && item.node}
			{@const node = item.node}
			{@const receipt = receipts.get(node.id)}
			{@const askSource = sourceFor(node)}
			{@const asked = askSource && askMails.get(askSource.id) === node.id ? askSource : undefined}
			{@const ref = node.result?.ref ?? node.call?.ref}
			{@const link = node.mark.kind === 'delivery' ? deliveryLink(ref) : undefined}
			{@const summary = node.result?.line ?? node.call?.result}
			{@const receiptExtra =
				receipt && represented.has(node.id)
					? receiptDetail(receipt.body ?? '', summary, ref, !!receipt.delivery_receipt)
					: undefined}
			{@const result = resultStrip(
				node.result,
				node.call?.kind === 'verdict' ? node.call : undefined
			)}
			<article
				class="trace-item"
				class:delivery={node.mark.kind === 'delivery'}
				data-trace-node={node.id}
				data-letter={receipts.get(node.id)?.id}
				data-item={node.item}
				data-ask-letter={askSource?.id}
				class:about-on={!!node.askStatus &&
					!!b.replying &&
					(b.replying.id === askSource?.id || b.replying.id === node.wish)}
				class:highlight={!!askSource && b.highlight === askSource.id}
				class:trace-parent={trail?.parents.has(node.id)}
				class:trace-selected={trace.selected === node.id}
				class:trace-dim={trail && !trail.visible.has(node.id)}
				class:wish-glow={node.mark.kind === 'wish'}
			>
				{#if node.mark.kind === 'wish'}<span class="glint a" aria-hidden="true"></span><span
						class="glint b"
						aria-hidden="true"
					></span>{/if}
				<button
					type="button"
					class="say"
					aria-pressed={trace.selected === node.id}
					onclick={() => openItem(node)}
				>
					<span class="at"
						>{node.handoff ? handoffLabel(node.handoff) : kindWord(node.mark.kind)} · {timeLabel(
							node.at,
							b.now
						)}</span
					>
					{#if node.mark.kind === 'ask' && !node.askStatus}Ask closed{:else if !node.askStatus}{node
							.mark.kind === 'delivery'
							? (wishes.find((w) => w.wish === node.wish)?.line ?? receiptExtra?.title ?? node.line)
							: node.line}{/if}
					{#if summary}<span class="delivery-summary">{summary}</span>{/if}
				</button>
				{#if node.askStatus}
					{#if asked?.body}
						{@render message(
							asked,
							node.id,
							spoken(asked),
							false,
							whole(node.id, node.askStatus === 'Open')
						)}
						{#if opened.has(node.id)}<div class="details">{@render facts(asked)}</div>{/if}
					{:else}
						<p class="ask-line"><Linked text={node.line} markdown /></p>
					{/if}
					{#if asked}<Thumbs letter={asked} />{/if}
					<!-- its buttons say it is open; the word alone read as one more button -->
					{#if node.askStatus !== 'Open'}<p class="ask-status">{node.askStatus}</p>{/if}
					<!-- an ask that still has its buttons is answered by them: one of those is the reply -->
					{#if node.wish && !node.call?.actionable}
						<button
							type="button"
							class="reply ask-reply"
							onclick={() =>
								b.startReply(
									{ id: askSource?.id ?? node.wish!, body: stepText(node.line) },
									askSource
										? 'inbox'
										: (b.model?.wishes.find((wish) => wish.wish === node.wish)?.thread ?? 'inbox')
								)}>Reply</button
						>
					{/if}
				{/if}
				{#if node.handoff}<button
						type="button"
						class="handoff-parent"
						data-handoff-parent={node.handoff.parent}
						title={'Parent wish ' + node.handoff.parent}
						onclick={(e) => {
							e.stopPropagation();
							void b.openThing(node.handoff!.parent);
						}}>↳ {parentLine(node.handoff.parent)}</button
					>{/if}
				{#if link}
					<!-- eslint-disable svelte/no-navigation-without-resolve -- validated external URL -->
					<a
						class="result-strip delivery-link"
						href={link.href}
						target="_blank"
						rel="noopener noreferrer"
					>
						{node.result?.kind === 'pr'
							? 'Open pull request'
							: node.result?.kind === 'file'
								? 'Open file'
								: 'Open result'} · {link.hostname}
					</a>
					<!-- eslint-enable svelte/no-navigation-without-resolve -->
				{:else if result && result.kind !== 'link'}
					<ResultStrip strip={{ ...result, detail: result.ref }} onOpen={() => openItem(node)} />
				{/if}
				{#if receipt && receiptExtra}
					{#if receiptExtra.tail}<p class="receipt-extra">
							<Linked text={receiptExtra.tail} />
						</p>{/if}
					<Thumbs letter={receipt} />
					{#if receipt.page && deliveryLink(receipt.page.url) && receipt.page.url !== link?.href}
						<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- validated external page -->
						<a href={receipt.page.url} target="_blank" rel="noopener noreferrer"
							>{receipt.page.name}</a
						>
					{/if}
					<button type="button" class="reply" onclick={() => b.startReply(receipt)}>Reply</button>
				{/if}
				{#if node.call && (node.call.kind !== 'ask' || node.call.actionable)}<TimelineActions
						call={node.call}
						thread="inbox"
					/>{/if}
			</article>
		{:else if 'event' in item && item.event}
			<div class="event">
				<span class="at">{timeLabel(item.at, b.now)}</span>{eventLabel[item.event.kind]}
			</div>
		{/if}
	{:else}
		{#if !loading}<p class="none">No messages yet.</p>{/if}
	{/each}
	{#if hidden}<Fold count={hidden} onopen={() => (folded = null)} />{/if}
</div>

<style>
	.you.desk-messages {
		padding: 0;
		gap: 0;
		max-width: none;
		font-size: 16px;
	}
	.desk-messages article,
	.desk-messages article.his {
		align-self: stretch;
		text-align: left;
		max-width: 100%;
	}
	.desk-messages .body,
	.desk-messages .his .body {
		padding: 4px 0;
		background: none;
		border: 0;
	}
	.desk-messages .day,
	.desk-messages .speaker {
		font:
			650 12px/1.35 ui-monospace,
			Menlo,
			monospace;
		text-align: left;
		color: #645c52;
		letter-spacing: normal;
	}
	.desk-messages .day {
		margin: 0 0 6px;
	}
	.desk-messages .speaker {
		min-height: 28px;
		padding-right: 36px;
		display: flex;
		align-items: center;
		gap: 9px;
	}
	.desk-messages .speaker strong {
		font:
			700 15px/1.35 system-ui,
			sans-serif;
		color: var(--ink);
	}
	.desk-messages .his .speaker strong {
		color: var(--action);
	}
	.desk-messages .his :global(.thumbs),
	.desk-messages .his .at {
		justify-content: flex-start;
	}
	.desk-messages article .body {
		line-height: 1.5;
		border-radius: 0;
	}
	.desk-messages .followed {
		display: block;
		text-align: left;
		font-size: 15px;
	}
	.desk-messages .reply-to {
		right: 10px;
		top: 10px;
		border-radius: 3px;
	}
	.desk-messages .at:empty {
		display: none;
	}

	.decision-row .say {
		width: fit-content;
		max-width: 100%;
		margin-inline-start: auto;
	}
	.decision + .say {
		margin-block-start: 4px;
	}
	.decision-row .say > .at {
		display: none;
	}
	.decision-row {
		width: 100%;
	}
	.decision {
		border: 0;
		background: transparent;
		padding: 0;
		min-height: 0;
		width: 100%;
		flex-direction: column;
		align-items: flex-end;
		display: flex;
		gap: 0;
		max-width: 100%;
		font-size: 0.75rem;
		line-height: 1.15;
		text-align: right;
	}
	.decision .at {
		flex: none;
		white-space: nowrap;
	}
	.decision > span:last-child {
		min-width: 0;
		overflow: hidden;
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		text-overflow: ellipsis;
	}
	.chat-queue {
		contain: inline-size;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
		font-size: 0.75rem;
	}
	.chat-queue button {
		min-width: 44px;
		min-height: 44px;
	}

	.ask-line {
		margin: 0.25rem 0;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	.ask-status {
		font-size: 0.75rem;
		margin: 0.25rem 0;
	}
	.ask-reply {
		min-width: 44px;
		min-height: 44px;
	}
	@media (pointer: coarse), (max-width: 799px) {
		.trace-item :global(.ask-buttons button) {
			min-height: 44px;
			min-width: 44px;
		}
	}

	.receipt-extra {
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	.delivery-summary {
		display: block;
		overflow-wrap: anywhere;
	}
	.delivery :global(button.result-strip) {
		display: flex;
		align-items: baseline;
		gap: 5px;
		max-width: 100%;
		margin-top: 4px;
		padding: 0;
		border: 0;
		background: transparent;
		color: inherit;
		font: inherit;
		text-align: left;
		text-decoration: underline;
	}
	.delivery :global(.rs-kind),
	.delivery :global(.rs-go) {
		flex: none;
		white-space: nowrap;
	}
	.delivery :global(.rs-line) {
		min-width: 0;
		overflow-wrap: anywhere;
	}
	article:not(.his) :global(.thumbs) {
		justify-content: flex-start;
	}
	.delivery-link {
		display: inline-block;
		text-decoration: underline;
		margin-inline-end: 0.75rem;
	}

	.reply-time {
		font-size: 0.75rem;
		opacity: 0.8;
		margin-top: 0.25rem;
	}

	.you {
		position: relative;
		display: flex;
		flex-direction: column;
		gap: 12px;
		max-width: 62ch;
		margin: 0 auto;
		padding: 10px 22px 16px;
		font-family: system-ui, sans-serif;
		font-size: 15px;
		line-height: 1.4;
	}
	.you.traced {
		padding-inline-start: var(--trace-gutter);
	}
	.trace-parent .say {
		background: #f2f4f0;
	}
	.trace-selected:not(.delivery) > button.say,
	.delivery.trace-selected {
		outline: 1px solid #83917e;
	}
	.trace-dim {
		opacity: 0.55;
	}
	.trace-item {
		border-inline-start: 2px solid #83917e;
		padding-inline-start: 8px;
	}
	.handoff-parent {
		display: block;
		max-width: 100%;
		margin-top: 2px;
		padding: 0;
		border: 0;
		background: none;
		color: #6b6358;
		font: inherit;
		font-size: 0.78rem;
		text-align: left;
		text-decoration: underline;
		text-underline-offset: 2px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		cursor: pointer;
	}
	/* the wish (wish-glow): no rule but a 3 px edge of amber checkerboard, and a haze of a sparser band of the same
	   matrix fading into the block. The glints are two more bands on layers of their own; only their opacity moves,
	   so the shimmer runs on the compositor and an idle chat paints nothing */
	.trace-item.wish-glow {
		position: relative;
		isolation: isolate;
		border-inline-start: 0;
		padding-inline-start: 10px;
	}
	.trace-item.wish-glow::before,
	.trace-item.wish-glow::after,
	.trace-item.wish-glow .glint {
		content: '';
		position: absolute;
		inset: 0;
		z-index: -1;
		pointer-events: none;
		image-rendering: pixelated;
	}
	.trace-item.wish-glow::before {
		right: auto;
		width: 3px;
		background: var(--dither-edge);
	}
	.trace-item.wish-glow::after,
	.trace-item.wish-glow .glint {
		-webkit-mask-image: linear-gradient(90deg, #000 3px, rgb(0 0 0 / 0.35) 4px, transparent 75%);
		mask-image: linear-gradient(90deg, #000 3px, rgb(0 0 0 / 0.35) 4px, transparent 75%);
	}
	.trace-item.wish-glow::after {
		background: var(--dither-haze);
		opacity: 0.6;
	}
	.trace-item.wish-glow .glint {
		background: var(--glint-a);
		opacity: 0;
		will-change: opacity;
		animation: glint 5.3s ease-in-out infinite;
	}
	.trace-item.wish-glow .glint.b {
		background: var(--glint-b);
		animation-duration: 7.1s;
		animation-delay: -3.2s;
	}
	.trace-item.wish-glow.trace-selected .say {
		outline-color: var(--amber);
	}
	@keyframes glint {
		0%,
		100% {
			opacity: 0;
		}
		50% {
			opacity: 0.9;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.trace-item.wish-glow .glint {
			animation: none;
			opacity: 0.45;
		}
	}
	article {
		align-self: flex-start;
		min-width: 0;
		max-width: 86%;
		overflow-wrap: anywhere;
	}
	article.his {
		align-self: flex-end;
		text-align: right;
	}
	article {
		position: relative;
	}
	/* the line it answers, after the time: as quiet as the time, cut to the width it has */
	.at {
		display: flex;
		align-items: baseline;
		gap: 8px;
		min-width: 0;
	}
	.his .at {
		justify-content: flex-end;
	}
	.when {
		flex: none;
		white-space: nowrap;
	}
	.quote-line {
		display: flex;
		align-items: baseline;
		gap: 4px;
		min-width: 0;
		min-height: 0;
		max-width: 34ch;
		padding: 0;
		border: 0;
		background: transparent;
		color: #8a8174;
		font: inherit;
		letter-spacing: 0.02em;
		text-align: left;
		cursor: pointer;
	}
	.quote-line::before {
		content: '↩︎';
		flex: none;
	}
	.quote-line:hover,
	.quote-line:focus-visible {
		color: #25211d;
	}
	.quote-line:hover .quote-words {
		text-decoration: underline;
	}
	/* the thread his letter was about: its dot in the gutter, at the foot, clear of the answer's mark at the top */
	.thread-dot {
		position: absolute;
		left: -20px;
		bottom: 3px;
		width: 20px;
		height: 20px;
		padding: 0;
		border: 0;
		background: transparent;
		cursor: pointer;
	}
	.thread-dot::before {
		content: '';
		position: absolute;
		left: 5.5px;
		top: 5.5px;
		width: 9px;
		height: 9px;
		border-radius: 50%;
		background: var(--dot);
	}
	.quote-words {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.reply-link {
		margin-left: auto;
		min-height: 32px;
		padding: 0 4px;
		border: 0;
		background: transparent;
		color: #25211d;
		font: inherit;
		font-size: 12px;
		text-decoration: underline;
		cursor: pointer;
	}
	/* a desktop pointer: the reply control shows on hover or keyboard focus; a phone has the swipe */
	.reply-to {
		position: absolute;
		top: 0;
		right: -28px;
		width: 26px;
		height: 26px;
		padding: 0;
		border: 1px solid #c9c1b5;
		border-radius: 13px;
		background: #fff;
		color: #60584d;
		opacity: 0;
	}
	article:hover .reply-to,
	.reply-to:focus-visible {
		opacity: 1;
	}
	@media not ((hover: hover) and (pointer: fine)) {
		.reply-to:not(:focus-visible) {
			position: absolute;
			width: 1px;
			height: 1px;
			overflow: hidden;
			clip-path: inset(50%);
		}
	}
	.say {
		display: block;
		min-height: 44px;
		width: 100%;
		padding: 0;
		text-align: inherit;
		font: inherit;
		color: inherit;
		border: 0;
		background: transparent;
		cursor: pointer;
		user-select: text;
		-webkit-user-select: text;
	}
	.at,
	.day,
	.more,
	.details {
		color: #60584d;
		font-size: 11px;
		letter-spacing: 0.08em;
	}
	.at {
		margin-bottom: 2px;
	}
	.day {
		text-align: center;
		text-transform: uppercase;
	}
	.body {
		display: block;
		padding: 2px 0 2px 10px;
		border-left: 2px solid #25211d;
		text-align: left;
		white-space: pre-wrap;
	}
	.his .body {
		padding: 8px 12px;
		background: #ece7df;
		border: 0;
		border-radius: 14px 14px 4px 14px;
	}
	.body.clamp {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 6;
		line-clamp: 6;
		overflow: hidden;
	}
	.more {
		text-transform: uppercase;
	}
	.details,
	.event {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 4px 10px;
		margin-top: 4px;
	}
	.event,
	.none {
		color: #60584d;
		font-size: 13px;
	}
	/* his letter written straight to a thread, and the thread's answer under it: one line each, click opens the thread */
	.routed {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 2px;
	}
	.routed .at {
		margin: 0;
	}
	.routed-line,
	.routed-answer {
		padding: 0;
		border: 0;
		background: transparent;
		font: inherit;
		text-align: left;
		cursor: pointer;
	}
	.routed-line {
		min-height: 32px;
		color: #25211d;
	}
	.routed-answer {
		color: #60584d;
		font-size: 13px;
	}
	.routed-answer::before {
		content: '↳ ';
	}
	.routed-line:hover,
	.routed-answer:hover {
		text-decoration: underline;
	}
</style>
