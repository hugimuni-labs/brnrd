<script lang="ts">
	import { iosApp } from '$lib/iosApp';
	import RenderScope from './board/ui/RenderScope.svelte';
	import HomeAccess from '$lib/HomeAccess.svelte';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';

	import { site, loadSite } from '$lib/site';
	import { searchMetadata } from '$lib/searchMetadata';
	import { HOME_TITLE, SOCIAL_IMAGE } from '$lib/seo';
	import { onMount } from 'svelte';
	import Board from '$lib/board/ui/Board.svelte';
	import BoardRecovery from '$lib/board/ui/BoardRecovery.svelte';
	import Landing from '$lib/Landing.svelte';

	import { BASE, leaving, probeBoard } from '$lib/board/parts';
	import { cached, forget, restore, type Held } from '$lib/board/cache';
	import { holdShell } from '$lib/board/shell';

	// One bundle, two doors. /v1/site declares the loopback: it always draws the board, whose own loading state
	// handles missing parts. Cloud and older backends retain the index/sign-in/consent flow. The last page's cached
	// parts paint independently of the declaration; a cloud 401 still forgets them.
	let { view = 'board' }: { view?: 'board' | 'topics' } = $props();
	let connecting = $state(false);
	let shareNote = $state('');
	const setupUrl = 'https://brnrd.dev/mac';

	async function shareSetup() {
		shareNote = '';
		try {
			if (navigator.share) await navigator.share({ title: 'Set up brnrd', url: setupUrl });
			else {
				await navigator.clipboard.writeText(setupUrl);
				shareNote = 'Setup link copied.';
			}
		} catch (error) {
			if (!(error instanceof DOMException && error.name === 'AbortError')) {
				shareNote = 'Copy brnrd.dev/mac and open it on your computer.';
			}
		}
	}
	let renderError = $state('');
	let mode = $state<'?' | 'anon' | 'board' | 'refused' | 'error' | 'account' | 'bare'>('?');
	// Inside the iPhone app (apps/ios BoardWeb.swift) the key opens /v1/loom only: the account page has no sign-in
	// there and sends the person, who has just signed in, back to the sign-in page.
	const app = iosApp();
	let holding = $state(cached());
	let held = $state<Held | null>(null);
	let pending: ReturnType<typeof probeBoard> | null = null;
	let gone = false;
	function refuse() {
		if (gone) return;
		held = null;
		void forget();
		mode = 'refused';
		document.documentElement.classList.add('board');
	}
	const show = (j: unknown) => {
		index = j;
		mode = 'board';
		document.documentElement.classList.add('board');
	};
	async function readPart(path: string) {
		const response = await fetch(path, { cache: 'no-store', signal: leaving() });
		if (response.status === 402) refuse();
		if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
		return response.json();
	}
	let index: unknown = null;
	// the board's first read of the index is the answer the probe already holds, or the probe still in flight
	const get = (path: string) => {
		if (path !== `${BASE}/index`) return readPart(path);
		const had = index;
		index = null;
		if (had) return Promise.resolve(had);
		const p = pending;
		pending = null;
		if (!p) return readPart(path);
		return p.then((j) => {
			if (j.kind === 'ready') return j.index;
			throw new Error(`${path}: ${j.kind === 'anon' ? 'HTTP 401' : 'no board'}`);
		});
	};
	onMount(() => {
		gone = false;
		const deployment = loadSite();
		// in parallel with /v1/site: waiting for it would put a second round trip before a signed-in phone's board
		const probe = probeBoard();
		// The last page's parts, when the browser holds them (a few ms to read). Whichever answers first paints the
		// board: the cache alone (the probe becomes the board's first index read), or the probe with the cache primed
		// behind it, so the thread parts are fetched only where their hash moved. The parts, not the index, are the
		// seconds on a phone.
		const fromCache: Promise<Held | null> = cached()
			? restore().catch(() => null)
			: Promise.resolve(null);
		fromCache.then((h) => {
			if (gone || mode !== '?') return;
			if (!h) return void (holding = false);
			held = h;
			pending = probe;
			mode = 'board';
			document.documentElement.classList.add('board');
		});
		deployment.then(async (s) => {
			if (s?.deployment !== 'loopback') return;
			const h = await fromCache;
			if (gone || mode === 'board') return;
			held = h;
			pending = probe;
			mode = 'board';
			document.documentElement.classList.add('board');
		});
		probe.then(async (j) => {
			const s = await deployment;
			if (gone || s?.deployment === 'loopback') return;
			if (j.kind === 'ready') {
				// his board, signed in on brnrd.dev: its shell is held on this device for an open with no network
				if (s?.deployment === 'cloud') void holdShell();
				const h = await fromCache;
				if (gone || mode === 'board') return;
				held = h;
				return show(j.index);
			}
			// No answer is not a refusal. With no network the board the cache holds stays on the screen, and its top
			// bar says how old it is (the ios-app split); wiping it here dropped a phone with no signal to the landing.
			if (j.kind === 'error') {
				const h = await fromCache;
				if (gone) return;
				if (h) {
					if (mode === 'board') return;
					held = h;
					pending = probe;
					mode = 'board';
					document.documentElement.classList.add('board');
					return;
				}
			}
			// not his board: whatever the cache held is not to be shown again on this browser
			held = null;
			holding = false;
			if (mode === 'board') mode = '?';
			void forget();
			if (j.kind === 'anon') return void (mode = 'anon');
			if (j.kind === 'refused') return refuse();
			if (j.kind === 'missing' && app) {
				mode = 'bare';
				document.documentElement.classList.add('board');
				return;
			}
			if (j.kind === 'missing') {
				mode = 'account';
				void goto(resolve('/account'), { replaceState: true });
				return;
			}
			renderError = 'Could not load your board.';
			mode = 'error';
		});
		return () => {
			gone = true;
			document.documentElement.classList.remove('board');
		};
	});

	const description = searchMetadata('/')?.description;
</script>

<svelte:head>
	<title>{HOME_TITLE}</title>
	<meta name="description" content={description} />
	<meta property="og:title" content={HOME_TITLE} />
	<meta property="og:description" content={description} />
	<meta property="og:image" content={SOCIAL_IMAGE} />
	<meta name="twitter:title" content={HOME_TITLE} />
	<meta name="twitter:description" content={description} />
	<meta name="twitter:image" content={SOCIAL_IMAGE} />
</svelte:head>

{#if mode === 'anon' || (mode === '?' && !holding && $site?.deployment !== 'loopback')}
	<div data-landing class="contents"><Landing /></div>
{:else if mode === 'board'}
	<svelte:boundary
		onerror={(error) => {
			console.error('[board render]', error, error instanceof Error ? error.stack : '');
			renderError = error instanceof Error ? error.message : String(error);
		}}
	>
		<RenderScope name="Board"><Board {get} {held} {view} onRefused={refuse} /></RenderScope>
		{#snippet failed()}<BoardRecovery message={renderError} />{/snippet}
	</svelte:boundary>
{:else if mode === 'refused'}
	<main class="mx-auto max-w-xl p-6"><HomeAccess refused /></main>
{:else if mode === 'bare'}
	<main class="brd max-w-xl p-6" data-no-computer>
		<section class="first-computer space-y-4 p-5">
			<h1 class="text-xl font-semibold">Connect your first computer</h1>
			<p>Your computer runs brnrd. Its board and replies appear here once it’s connected.</p>
			{#if connecting}
				<div class="space-y-4" id="computer-setup">
					<p class="text-sm">Have a pairing code from a computer you control?</p>
					<a class="underline" href={resolve('/connect')} rel="external">Enter a pairing code</a>
					<p class="text-sm">
						Need to install brnrd? Open <a class="underline" href={resolve('/mac')}>brnrd.dev/mac</a
						>
						on your Mac or Linux computer to get started.
					</p>
					<button type="button" class="border px-4 py-2" onclick={shareSetup}
						>Share setup link</button
					>
					{#if shareNote}<p class="text-sm" role="status">{shareNote}</p>{/if}
				</div>
			{:else}
				<button
					type="button"
					class="border border-amber-700 px-4 py-2 font-semibold"
					onclick={() => (connecting = true)}>Connect a computer</button
				>
			{/if}
			<div class="flex flex-wrap gap-4 text-sm">
				<button type="button" class="underline" onclick={() => location.reload()}
					>Check connection</button
				>
				<button type="button" class="underline" onclick={() => app?.settings()}>Settings</button>
			</div>
		</section>
	</main>
{:else if mode === 'error'}
	<BoardRecovery message={renderError} />
{/if}

<style>
	[data-no-computer] {
		margin-inline: auto;
	}

	.first-computer {
		border: 1px solid #d5ccbd;
		border-top: 4px solid #d9a441;
		background: #fffaf0;
	}
</style>
