<script lang="ts">
	import { INSTALL_LINE } from '$lib/install';
	import { resolve } from '$app/paths';
	import { DOCS_URL, GITHUB_REPO } from '$lib/publicStats';
	import { isComplete as legalNoticeIsComplete } from '$lib/legalNotice';
	import { SHELLS } from '$lib/supportMatrix';
	import { slideNumber } from '$lib/landingStory';

	// The landing is the mock page told as five slides (brnrd-self threads/landing-story, agreed
	// 2026-12-07). Every slide is plain HTML that reads whole with the scene off: the scene behind it
	// only changes what it attends to as a slide comes into view (landingScene/mount.ts).
	let copied = $state(false);
	// a phone's nav gets its own ground once the page has left the hero's dark top
	let scrollY = $state(0);
	let copyTimer: ReturnType<typeof setTimeout> | undefined;
	// Slides settle into place when a scroll ends near one. Proximity, not mandatory: mandatory traps
	// a slide taller than the viewport (Work on a phone) and fights a trackpad's momentum.
	$effect(() => {
		const root = document.documentElement;
		const before = root.style.scrollSnapType;
		root.style.scrollSnapType = 'y proximity';
		return () => {
			root.style.scrollSnapType = before;
		};
	});
	async function copyInstall() {
		try {
			await navigator.clipboard.writeText(INSTALL_LINE);
			copied = true;
			clearTimeout(copyTimer);
			copyTimer = setTimeout(() => (copied = false), 1500);
		} catch {
			// Clipboard unavailable or denied: the line stays selectable.
		}
	}
	const legalNoticeReady = legalNoticeIsComplete();
	const signinHref = resolve('/login');
	const github = `https://github.com/${GITHUB_REPO}`;
	const shells = SHELLS.map((s) => s.label);
	const shellList = `${shells.slice(0, -1).join(', ')} and ${shells.at(-1)}`;

	// A real wish from brnrd building brnrd. Times are the pull request's own, read from GitHub.
	const PR = 3039;
	const WORK = [
		{
			word: 'wish',
			text: 'The seen and typing marks in Telegram should mean something. Both appeared the instant a message was sent.',
			when: '2026-12-06'
		},
		{
			word: 'thread',
			text: 'A strand traced each mark to where it was emitted: two places marked a message on arrival, before the resident had read it.',
			when: '2026-12-06'
		},
		{
			word: 'receipt',
			text: `Pull request #${PR}: the seen mark when a session is shown the letter, typing once it has read it, failures logged.`,
			when: '2026-12-06 19:00 UTC',
			href: `${github}/pull/${PR}`
		},
		{
			word: 'merged',
			text: 'Merged into main. The thread keeps the decision and the reason for it.',
			when: '2026-12-06 23:39 UTC',
			href: `${github}/pull/${PR}`
		}
	];
	const WORDS = [
		['wish', 'an outcome you name once'],
		['thread', 'where its work, plan and decisions live'],
		['strand', 'one agent session working a thread'],
		['receipt', 'what comes back: a commit, a pull request, a file or a reply']
	];
</script>

<svelte:window bind:scrollY />

<div class="story">
	<header class="nav" class:grounded={scrollY > 8}>
		<a href={resolve('/')} class="mark" aria-label="brnrd home">brnrd</a>
		<nav aria-label="site">
			<a href={DOCS_URL} rel="external">docs</a>
			<a href={github} rel="external">github</a>
			<a href={resolve('/pricing')}>pricing</a>
			<a href={resolve('/faq')}>faq</a>
			<a href="#install">install</a>
			<a href={signinHref} rel="external" class="solid">sign in</a>
		</nav>
	</header>

	<section id="presence" data-step="presence" class="slide hero" aria-labelledby="landing-h1">
		<div class="copy">
			<p class="label">brnrd / the resident</p>
			<h1 id="landing-h1">Intelligence that carries work forward.</h1>
			<p class="lede">
				A persistent resident for your AI agents. Give it work, and keep the context, decisions and
				results across sessions.
			</p>
			<div class="actions">
				<a class="button primary" href="#start">Get started</a>
				<a class="button" href="#continuity">See how it works</a>
			</div>
			<p class="trust">Open source · local-first</p>
		</div>
	</section>

	<section id="continuity" data-step="continuity" class="slide" aria-labelledby="h-continuity">
		<div class="copy">
			<p class="label">{slideNumber('continuity')} / continuity</p>
			<h2 id="h-continuity">Your agents change. Your context stays.</h2>
			<p class="lede">
				{shellList} come and go between sessions. What the work learned stays behind as plain files in
				a git repository you own: every thread, decision and receipt. The next session reads it and starts
				where the last one stopped.
			</p>
		</div>
	</section>

	<section id="multiplicity" data-step="multiplicity" class="slide" aria-labelledby="h-many">
		<div class="copy">
			<p class="label">{slideNumber('multiplicity')} / multiplicity</p>
			<h2 id="h-many">Many minds. One continuing context.</h2>
			<p class="lede">
				Run several sessions at once. Each takes one thread, works in its own checkout of your repo,
				and writes back to the same memory, so you stop carrying the context from one to the next.
			</p>
			<p class="small">Works with {shellList}, on the plans you already pay for.</p>
		</div>
	</section>

	<section id="work" data-step="work" class="slide flat" aria-labelledby="h-work">
		<div class="copy wide">
			<p class="label">{slideNumber('work')} / the work</p>
			<h2 id="h-work">Give it a wish. Follow what becomes of it.</h2>
			<p class="lede">One wish from brnrd building brnrd, as its board followed it.</p>
			<ol class="trail">
				{#each WORK as step (step.word)}
					<li>
						<span class="word">{step.word}</span>
						<p>
							{#if step.href}<a href={step.href} rel="external">{step.text}</a
								>{:else}{step.text}{/if}
						</p>
						<time>{step.when}</time>
					</li>
				{/each}
			</ol>
			<dl class="words">
				{#each WORDS as [word, meaning] (word)}
					<div>
						<dt>{word}</dt>
						<dd>{meaning}</dd>
					</div>
				{/each}
			</dl>
		</div>
	</section>

	<section id="start" data-step="start" class="slide" aria-labelledby="h-start">
		<div class="copy wide">
			<p class="label">{slideNumber('start')} / start</p>
			<div class="scrim">
				<h2 id="h-start">Let your work continue.</h2>
				<div class="columns">
					<div>
						<h3>On your machine</h3>
						<p>
							The loom runs locally on macOS or Linux, with your repos, your credentials and the
							agent CLIs on the plans you already pay for.
						</p>
					</div>
					<div>
						<h3>Your memory</h3>
						<p>Plain markdown in a git repository you can read, diff and keep.</p>
					</div>
					<div>
						<h3>Hosted, if you want it</h3>
						<p>
							brnrd.dev carries letters from Telegram, WhatsApp or GitHub to your loom and shows its
							board.
						</p>
					</div>
				</div>
			</div>
			<div id="install" class="install">
				<pre aria-label="install brnrd"><code><span class="prompt">$ </span>{INSTALL_LINE}</code
					></pre>
				<button type="button" data-copy-install onclick={copyInstall}
					>{copied ? 'copied' : 'copy'}</button
				>
				<span class="sr-only" role="status">{copied ? 'Install command copied' : ''}</span>
			</div>
			<div class="actions">
				<a class="button primary" href={signinHref} rel="external">Sign in</a>
				<a class="button" href={resolve('/pricing')}>Pricing</a>
				<a class="button" href={`${DOCS_URL}getting-started/install/`} rel="external">Docs</a>
				<a class="button" href={github} rel="external">GitHub</a>
			</div>
		</div>
	</section>

	<footer>
		<a href={resolve('/faq')}>faq</a>
		<a href={resolve('/terms')}>terms</a>
		<a href={resolve('/privacy')}>privacy</a>
		{#if legalNoticeReady}<a href={resolve('/legal-notice')}>mentions légales</a>{/if}
		<a href={`${github}/blob/main/SECURITY.md`} rel="external">security</a>
	</footer>
</div>

<style>
	.story {
		--ink: #ecece8;
		--quiet: #a3a7a5;
		--line: rgb(236 236 232 / 16%);
		position: relative;
		color: var(--ink);
		font-family:
			-apple-system, BlinkMacSystemFont, 'Inter', 'Segoe UI', Roboto, 'Helvetica Neue', Arial,
			sans-serif;
		background:
			linear-gradient(90deg, rgb(7 8 8 / 82%), rgb(7 8 8 / 45%) 40%, transparent 62%) fixed,
			#070808 url('/landing-poster.jpg') center / cover fixed no-repeat;
	}
	.story:global(.landing-scene-active) {
		background: transparent;
	}
	.nav {
		position: sticky;
		top: 0;
		z-index: 2;
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 1rem;
		padding: 1.1rem clamp(1.25rem, 5vw, 4rem);
		background: linear-gradient(rgb(7 8 8 / 80%), transparent);
	}
	/* the ground sits behind the nav's own content and runs past its lower edge to fade out there */
	.nav::before {
		content: '';
		position: absolute;
		z-index: -1;
		inset: 0 0 -1.5rem;
		background: linear-gradient(rgb(7 8 8 / 94%) calc(100% - 2.5rem), transparent);
		opacity: 0;
		transition: opacity 0.3s ease;
		pointer-events: none;
	}
	@media (max-width: 760px) {
		.nav.grounded::before {
			opacity: 1;
		}
	}
	.mark {
		font-size: 1.25rem;
		font-weight: 600;
		letter-spacing: -0.01em;
	}
	nav {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: 0.4rem 1.2rem;
		font-size: 0.9rem;
		color: var(--quiet);
	}
	nav a:hover,
	footer a:hover {
		color: var(--ink);
	}
	nav .solid {
		color: #070808;
		background: var(--ink);
		padding: 0.2rem 0.7rem;
	}
	.slide {
		min-height: 100svh;
		display: flex;
		align-items: center;
		padding: 6rem clamp(1.25rem, 8vw, 8rem);
		scroll-margin-top: 0;
		scroll-snap-align: start;
	}
	.copy {
		max-width: 34rem;
	}
	.copy.wide {
		max-width: 62rem;
	}
	.label {
		font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
		font-size: 0.75rem;
		letter-spacing: 0.12em;
		color: var(--quiet);
		text-transform: lowercase;
	}
	h1,
	h2 {
		margin-top: 1rem;
		font-weight: 500;
		letter-spacing: -0.025em;
		line-height: 1.02;
	}
	h1 {
		font-size: clamp(2.6rem, 6.2vw, 6.25rem);
	}
	h2 {
		font-size: clamp(2.2rem, 4.6vw, 4.5rem);
	}
	.lede {
		margin-top: 1.4rem;
		max-width: 32rem;
		font-size: clamp(1.05rem, 1.35vw, 1.25rem);
		line-height: 1.5;
		color: #cfd2d0;
	}
	.small {
		margin-top: 1rem;
		color: var(--quiet);
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		margin-top: 2rem;
	}
	.button {
		border: 1px solid var(--line);
		padding: 0.75rem 1.3rem;
		font-size: 0.95rem;
		background: rgb(7 8 8 / 40%);
	}
	.button:hover {
		border-color: var(--ink);
	}
	.button.primary {
		color: #070808;
		background: var(--ink);
		border-color: var(--ink);
	}
	.trust {
		margin-top: 1.6rem;
		font-size: 0.85rem;
		color: var(--quiet);
	}
	/* Start sits where the camera looks down the lit hall: a soft local shade keeps every column on
	   dark stone without dimming the scene around it (the Work slide dims the whole layer) */
	#start {
		overflow-x: clip;
	}
	.scrim {
		position: relative;
		z-index: 0;
	}
	.scrim::before {
		content: '';
		position: absolute;
		z-index: -1;
		inset: -2rem -6rem -2.5rem;
		/* heavier on the right, where the hall's light falls */
		background: linear-gradient(90deg, rgb(7 8 8 / 70%), rgb(7 8 8 / 92%) 60%);
		filter: blur(2rem);
		pointer-events: none;
	}
	.flat .copy {
		width: 100%;
		padding: clamp(1.25rem, 3vw, 2.5rem);
		background: #0d0f0f;
		border: 1px solid var(--line);
	}
	.trail {
		margin-top: 2rem;
		border-left: 1px solid var(--line);
	}
	.trail li {
		display: grid;
		grid-template-columns: 6rem 1fr auto;
		gap: 1rem;
		align-items: baseline;
		padding: 0.8rem 0 0.8rem 1.2rem;
	}
	.trail a {
		text-decoration: underline;
		text-underline-offset: 3px;
	}
	.word,
	dt {
		font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
		font-size: 0.8rem;
		color: #c5ab7c;
	}
	time {
		font-size: 0.8rem;
		color: var(--quiet);
		white-space: nowrap;
	}
	.words {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr));
		gap: 1rem;
		margin-top: 2rem;
		padding-top: 1.2rem;
		border-top: 1px solid var(--line);
		font-size: 0.9rem;
		color: var(--quiet);
	}
	.columns {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr));
		gap: 1.5rem;
		margin-top: 2rem;
	}
	h3 {
		font-weight: 600;
	}
	.columns p {
		margin-top: 0.5rem;
		color: #cfd2d0;
		line-height: 1.5;
	}
	.install {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
		margin-top: 2.2rem;
	}
	pre {
		min-width: 0;
		padding: 0.7rem 1rem;
		font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
		font-size: 0.9rem;
		white-space: pre-wrap;
		word-break: break-all;
		background: rgb(7 8 8 / 70%);
		border: 1px solid var(--line);
	}
	pre code {
		font: inherit;
	}
	.prompt {
		color: var(--quiet);
		user-select: none;
	}
	.install button {
		min-height: 2.75rem;
		padding: 0 1.1rem;
		border: 1px solid var(--line);
		font-size: 0.85rem;
	}
	footer {
		display: flex;
		flex-wrap: wrap;
		gap: 1.2rem;
		padding: 2rem clamp(1.25rem, 8vw, 8rem) 3rem;
		font-size: 0.8rem;
		color: var(--quiet);
	}
	/* a phone already has the layer's own shade under the copy (scene.css); the scrim only tops it up */
	@media (max-width: 760px) {
		.scrim::before {
			background: rgb(7 8 8 / 40%);
		}
	}
	@media (max-width: 640px) {
		.trail li {
			grid-template-columns: 1fr;
			gap: 0.3rem;
		}
	}
</style>
