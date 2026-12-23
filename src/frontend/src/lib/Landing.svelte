<script lang="ts">
	import { iosApp } from '$lib/iosApp';
	import { INSTALL_LINE } from '$lib/install';
	import { resolve } from '$app/paths';
	import { DOCS_URL, GITHUB_REPO } from '$lib/publicStats';
	import { isComplete as legalNoticeIsComplete } from '$lib/legalNotice';
	import { SHELLS, HOSTED_REACH_NAMES, joinOr } from '$lib/supportMatrix';
	import { slideNumber } from '$lib/landingStory';

	const hostedReachSentence = `brnrd.dev carries letters from ${joinOr(HOSTED_REACH_NAMES)} to your loom and shows its board.`;

	// The landing is the mock page told as five slides (brnrd-self threads/landing-story, agreed
	// 2026-12-07). Every slide is plain HTML that reads whole with the scene off: the scene behind it
	// only changes what it attends to as a slide comes into view (landingScene/mount.ts).
	let copied = $state(false);
	// a phone's nav gets its own ground once the page has left the hero's dark top
	let scrollY = $state(0);
	let copyTimer: ReturnType<typeof setTimeout> | undefined;
	// Slides settle into place. With a mouse or a trackpad, proximity: mandatory fights a trackpad's
	// momentum. On a touch screen, mandatory and one slide per flick (scroll-snap-stop below):
	// proximity only catches a scroll that ends close to a slide's top, and a phone flick carries far
	// past that, so it rarely caught (WebKit at 390x844: a scroll ending 144 px short of a slide
	// snapped, 312 and 395 px did not). A slide taller than the screen (Work on a phone) also snaps
	// at its end, and so does the footer, so mandatory traps nothing.
	$effect(() => {
		const root = document.documentElement;
		const before = root.style.scrollSnapType;
		const touch = matchMedia('(pointer: coarse)');
		const apply = () => {
			root.style.scrollSnapType = touch.matches ? 'y mandatory' : 'y proximity';
			root.toggleAttribute('data-snap-touch', touch.matches);
		};
		apply();
		touch.addEventListener('change', apply);
		return () => {
			touch.removeEventListener('change', apply);
			root.style.scrollSnapType = before;
			root.removeAttribute('data-snap-touch');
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

	// How it works, in three steps (agreed 2026-12-08). The example is a plain one; the link under it is
	// a real pull request from brnrd building brnrd.
	const REAL_PR = `${github}/pull/3039`;
	const STEPS = [
		['You say', '“Sign-up emails land in spam. Fix it.”'],
		[
			'It works',
			'Finds the cause, changes the code, runs the tests. If an agent runs out or a session dies, the next one picks up where it stopped.'
		],
		[
			'You get',
			'A pull request with the fix and the reason, ready to merge. One message when it is done.'
		]
	];
</script>

<svelte:window bind:scrollY />

<div class="story">
	<header class="nav" class:grounded={scrollY > 8}>
		<a href={resolve('/')} class="mark" aria-label="brnrd home"
			><img src="/bd-mark-header-dark.png" alt="" width="26" height="28" />brnrd</a
		>
		<nav aria-label="site">
			<a href={DOCS_URL} rel="external">docs</a>
			<a href={github} rel="external">github</a>
			{#if !iosApp()}<a href={resolve('/pricing')}>pricing</a>{/if}
			<a href={resolve('/faq')}>faq</a>
			<a href="#install">install</a>
			<a href={resolve('/demo')} data-sveltekit-reload>See a demo</a>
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
			<p class="label">{slideNumber('work')} / how it works</p>
			<h2 id="h-work">Ask once. Get the finished thing back.</h2>
			<p class="lede">
				You write what you want in chat, like to a colleague. It works on your computer while you do
				something else.
			</p>
			<ol class="steps">
				{#each STEPS as [who, what], i (who)}
					<li>
						<span class="n">{i + 1}</span>
						<h3>{who}</h3>
						<p>{what}</p>
					</li>
				{/each}
			</ol>
			<p class="small"><a href={REAL_PR} rel="external">See a real one →</a></p>
		</div>
		<span class="snap-end" aria-hidden="true"></span>
	</section>

	<section id="start" data-step="start" class="slide" aria-labelledby="h-start">
		<div class="copy wide">
			<p class="label">{slideNumber('start')} / start</p>
			<div class="scrim">
				<h2 id="h-start">Let your work continue.</h2>
				<div class="columns">
					<div>
						<h3>On your computer</h3>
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
							{hostedReachSentence}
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
				{#if !iosApp()}<a class="button" href={resolve('/pricing')}>Pricing</a>{/if}
				<a class="button" href={`${DOCS_URL}getting-started/install/`} rel="external">Docs</a>
				<a class="button" href={github} rel="external">GitHub</a>
			</div>
		</div>
		<span class="snap-end" aria-hidden="true"></span>
	</section>

	<footer>
		<a href={resolve('/faq')}>faq</a>
		<a href={resolve('/terms')}>terms</a>
		<a href={resolve('/privacy')}>privacy</a>
		{#if legalNoticeReady}<a href={resolve('/legal-notice')}>mentions légales</a>{/if}
		<a href={`${github}/blob/main/SECURITY.md`} rel="external">security</a>
		<div class="membership">
			<img src="/nvidia-inception.svg" alt="NVIDIA Inception Program" width="150" height="65" />
			<p>HugiMuni is a member of the NVIDIA Inception program.</p>
		</div>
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
		display: inline-flex;
		align-items: center;
		gap: 0.5rem;
		font-size: 1.25rem;
		font-weight: 600;
		letter-spacing: -0.01em;
	}
	.mark img {
		display: block;
		width: auto;
		height: 1.75rem;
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
		position: relative;
		min-height: 100svh;
		display: flex;
		align-items: center;
		padding: 6rem clamp(1.25rem, 8vw, 8rem);
		scroll-margin-top: 0;
		scroll-snap-align: start;
	}
	/* the hero snaps to the very top, nav included, not to its own edge under the nav */
	.hero {
		scroll-margin-top: 100svh;
	}
	/* a slide taller than the screen can be read to its end, then left */
	.snap-end {
		position: absolute;
		bottom: 0;
		left: 0;
		width: 1px;
		height: 1px;
		scroll-snap-align: end;
	}
	:global(html[data-snap-touch]) .slide {
		scroll-snap-stop: always;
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
	.steps {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr));
		gap: 1.5rem;
		margin-top: 2rem;
	}
	.steps li {
		padding-top: 1rem;
		border-top: 1px solid var(--line);
	}
	.n {
		font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
		font-size: 0.8rem;
		color: #c5ab7c;
	}
	.steps h3 {
		margin-top: 0.4rem;
	}
	.steps p {
		margin-top: 0.4rem;
		color: #cfd2d0;
		line-height: 1.5;
	}
	.flat .small a {
		text-decoration: underline;
		text-underline-offset: 3px;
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
		/* break at the spaces; split a token only when it cannot fit a line */
		overflow-wrap: anywhere;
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
		scroll-snap-align: end;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 1.2rem;
		padding: 2rem clamp(1.25rem, 8vw, 8rem) 3rem;
		font-size: 0.8rem;
		color: var(--quiet);
	}
	.membership {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.25rem 0.75rem;
		margin-inline-start: auto;
		max-width: 100%;
	}
	.membership img {
		display: block;
		width: 150px;
		max-width: 100%;
		height: auto;
	}
	.membership p {
		max-width: 20rem;
		line-height: 1.5;
	}
	@media (max-width: 760px) {
		.membership {
			flex-basis: 100%;
			margin-inline-start: 0;
		}
	}
	/* a phone already has the layer's own shade under the copy (scene.css); the scrim only tops it up */
	@media (max-width: 760px) {
		.scrim::before {
			background: rgb(7 8 8 / 40%);
		}
	}
</style>
