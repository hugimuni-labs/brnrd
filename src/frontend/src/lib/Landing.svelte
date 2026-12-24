<script lang="ts">
	import { onMount } from 'svelte';
	import { resolve } from '$app/paths';
	import { iosApp } from '$lib/iosApp';
	import { isComplete as legalNoticeIsComplete } from '$lib/legalNotice';
	import { DOCS_URL, GITHUB_REPO } from '$lib/publicStats';
	import { INSTALL_LINE } from '$lib/install';
	import { mountWeaver } from './weaver.js';
	import './weaver.css';

	const legalNoticeReady = legalNoticeIsComplete();
	const github = `https://github.com/${GITHUB_REPO}`;

	let root: HTMLDivElement;
	let ready = $state(false);
	onMount(() => {
		const unmount = mountWeaver(root);
		ready = true;
		return unmount;
	});
</script>

<div class="weaver" bind:this={root}>
	<header class="top">
		<span class="mark">brnrd<i>.</i></span>
		<span class="pips" aria-hidden="true"><b></b><b></b><b></b><b></b></span>
		<nav class="nav" aria-label="Site">
			<a class="go" href="#install">install</a>
			{#if !iosApp()}<a href={resolve('/pricing')}>pricing</a>{/if}
			<a href={resolve('/login')}>sign in</a>
		</nav>
	</header>

	<main>
		<div class="stage">
			<div
				class="creature"
				role="img"
				aria-describedby="weaver-status"
				aria-label="A weaver: a segmented creature joined to a small computer, with a bone-mask head and the face ^n^. It reaches a limb out to each job."
			>
				<canvas id="cv" aria-hidden="true"></canvas>
			</div>
			<p class="sr" id="weaver-status" role="status">The weaver is asleep. No jobs yet.</p>
		</div>

		<section class="beat" id="b1" data-b="1">
			<p class="k">1 · hand it jobs</p>
			<h1 class="h">Hand it everything. <em>Lose track of nothing.</em></h1>
			<p class="what">
				An assistant on <span class="own"
					><svg viewBox="0 0 20 18" aria-hidden="true"
						><path
							d="M2 1.500h16v10.500H2z"
							fill="none"
							stroke="currentColor"
							stroke-width="2"
							stroke-linejoin="round"
						/><path
							d="M5.500 4.500h5M5.500 7.500h3"
							stroke="currentColor"
							stroke-width="1.600"
							stroke-linecap="round"
						/><path
							d="M8 12v3M12 12v3M5 16h10"
							stroke="currentColor"
							stroke-width="2"
							stroke-linecap="round"
						/></svg
					>your own computer</span
				>. <b>It uses the AI you already pay for.</b>
			</p>
			<form class="ask" id="f1" autocomplete="off">
				<label class="sr" for="i1">Your ask</label>
				<input
					class="cut"
					id="i1"
					disabled={!ready}
					maxlength="90"
					value="find Sunday trains, book nothing"
					enterkeyhint="send"
				/>
				<button class="btn cut call" type="submit" disabled={!ready}>Ask</button>
			</form>
			<div class="chips" id="chips">
				<button class="chip" type="button">fill my Amazon basket, don't pay</button>
				<button class="chip" type="button">free up space on this Mac, delete nothing</button>
			</div>
			<p class="after" id="a1"></p>
			<p class="note" id="n1">
				<span class="wide"
					>Small chores or real work: anything you would hand to Claude Code or Codex.
				</span>{' '}This page is a demo. Your first typed job is saved in this browser for after
				sign-in.
			</p>
		</section>

		<section class="beat" id="b3" data-b="3">
			<p class="k">2 · that night</p>
			<h2 class="h">
				<span class="cl">It ran out of Claude at three.</span>
				<span class="cx">It kept going on Codex.</span>
			</h2>
			<p class="lede">
				Same creature, same jobs, a different machine brain plugged in. When one subscription hits
				its limit, the work can carry on with another one you have. You switch that on once; it is
				off until you do.
			</p>
		</section>

		<section class="beat" id="b5" data-b="5">
			<p class="k">3 · a week later</p>
			<h2 class="h">A week later, <em>it still knows.</em></h2>
			<div class="talk">
				<p class="you"><span>You</span>about that thing from last week…</p>
				<p class="it">
					<span>It</span>You mean <b>&ldquo;<i data-a1 style="font-style:normal"></i>&rdquo;</b>.
					Here is what you asked, what I made and what you said about it.
				</p>
			</div>
			<p class="note">
				What you asked and what it decided are kept as plain files on your computer. The next
				session reads them before it does anything.
			</p>
		</section>

		<section class="beat" id="install" data-b="6">
			<p class="k">let it in</p>
			<h2 class="h">It lives on <em>your computer.</em></h2>
			<p class="lede">
				On the subscriptions you already have. Claude Code, Codex and others: it keeps the same
				memory when you change engines.
			</p>
			<div class="install">
				<div class="box cut">
					<div class="l">
						<span>Install · macOS or Linux</span><button class="copy" type="button" id="cp1"
							>copy</button
						>
					</div>
					<code id="cmd">{INSTALL_LINE}</code>
				</div>
				<div class="box first cut">
					<div class="l">
						<span>Its first letter</span><button class="copy" type="button" id="cp2">copy</button>
					</div>
					<p class="q" data-a1></p>
				</div>
			</div>
			<p class="note">
				Open source. Your accounts and files stay on your machine. Sign in and finish setup to find
				your first typed job in chat, ready to send.
			</p>
		</section>
		<footer>
			<a href={resolve('/faq')}>FAQ</a>
			<a href={DOCS_URL} rel="external">Docs</a>
			<a href={github} rel="external">GitHub</a>
			<a href={`${github}/blob/main/SECURITY.md`} rel="external">Security</a>
			<a href={resolve('/terms')}>Terms</a>
			<a href={resolve('/privacy')}>Privacy</a>
			{#if legalNoticeReady}<a href={resolve('/legal-notice')}>Mentions légales</a>{/if}
		</footer>
	</main>
</div>
