<script lang="ts">
	import { searchMetadata } from '$lib/searchMetadata';
	import { onMount } from 'svelte';
	import { resolve } from '$app/paths';
	import { isComplete as legalNoticeIsComplete } from '$lib/legalNotice';
	import { INSTALL_LINE } from '$lib/install';
	// VAT-inclusive EUR figures on this page. Why the note exists and what it
	// must track: $lib/pricing.ts. The numbers themselves are Stripe-derived
	// (#831): fetchPricing refines the baked-in literal below after mount.
	import { fetchPricing, formatPrice, taxNoteFor, type PricingFigures } from '$lib/pricing';
	import { ACCOUNT_PATH } from '$lib/accountPage';
	import SceneBand from '$lib/SceneBand.svelte';

	// The support address (his review of #3036, 2026-12-06).
	const CONTACT = 'support@hugimuni.fr';
	// The guide to reaching your own computer through your own tunnel (#3037).
	const REACH_GUIDE = 'https://hugimuni-labs.github.io/brnrd/guides/reach/';

	// Pricing (his go 10242, 2026-11-05; brnrd-self threads/pricing/design.md):
	// price what costs us, the deployment; not the trust product or the
	// user's fuel. Two tiers: the whole local product free, reach at €12/mo
	// per person, a founding price locked for a live subscription. Stripe
	// Price objects stay authoritative at checkout — this page is the offer,
	// not the invoice. Settled rule, 2026-12-06 (brnrd-self threads/pricing-rule/
	// design.md): what runs on your computer is free, reaching it yourself
	// through your own tunnel included; what runs on ours is paid.
	let pricing = $state<PricingFigures | null>(null);

	const legalNoticeReady = legalNoticeIsComplete();

	onMount(() => {
		// The scene's ground, not the CRT overlay (layout.css, html.board).
		document.documentElement.classList.add('board');
		void fetchPricing().then((figures) => (pricing = figures));
		return () => document.documentElement.classList.remove('board');
	});

	// Stripe-derived, with the accepted decision as the no-JS / pre-refine
	// floor. The live figure shows in its own currency, since it is what
	// checkout charges: a USD Price (before his Stripe step) reads $7, not a
	// €12 the invoice would contradict. The tax note follows the figure:
	// "VAT included" is true only of the inclusive EUR Price.
	let live = $derived(formatPrice(pricing?.public_monthly));
	let premiumMonthly = $derived(live ?? '€12');
	let taxNote = $derived(taxNoteFor(live ? pricing?.public_monthly : null));
	const description =
		searchMetadata('/pricing')?.description ??
		'What runs on your computer is free, with every guard and receipt. What runs on ours is paid: brnrd.dev, Telegram and the GitHub App, at €12 a month.';
</script>

<svelte:head>
	<title>pricing · brnrd</title>
	<meta name="description" content={description} />
	<meta property="og:title" content="pricing · brnrd" />
	<meta property="og:description" content={description} />
	<meta name="twitter:title" content="pricing · brnrd" />
	<meta name="twitter:description" content={description} />
	<!-- canonical + og:url come from +layout.svelte (hasCanonicalMeta) -->
</svelte:head>

<div class="page">
	<SceneBand section="pricing" image="/pricing-band.jpg">
		{#snippet head()}
			<p class="eyebrow-s">pricing</p>
			<h1 id="pricing-title">
				What runs on your computer is free. <span>What runs on ours is paid.</span>
			</h1>
			<p class="lead">
				brnrd runs on your own computer and uses the AI subscription you already pay for. We charge
				only for the service we keep running so you can reach it from anywhere. We do not charge for
				how much you use it, for your projects, or for the guards that make it safe to hand work
				over.
			</p>
		{/snippet}
	</SceneBand>

	<main>
		<section aria-labelledby="plans-title">
			<h2 id="plans-title" class="sr-only">plans</h2>
			<!-- A price list, not two boxes (his 12650, 12680): a hairline across, a rule
			     between the plans, a large thin figure, numbered rows. -->
			<div class="plans">
				<article class="plan" aria-labelledby="free-title" data-pricing-plan="free">
					<h3 id="free-title" class="eyebrow-s">free</h3>
					<p class="figure">€0</p>
					<p class="sub">what runs on your computer · free, forever</p>
					<ul class="rows">
						<li>brnrd itself, on your computer, using your own AI subscription</li>
						<li>your own GitHub account, with unlimited repositories and threads</li>
						<li>the board on your computer, where you see the work</li>
						<li>
							every guard and every receipt: the checks on its work, and the record of what it did
						</li>
						<li>
							<!-- one child: a row is a grid of number and text -->
							<span>
								reaching your computer from elsewhere on your own, through a tunnel you set up: a
								private network such as Tailscale, or a public tunnel. Nothing passes through our
								servers.
								<a class="link" href={REACH_GUIDE}>The guide.</a>
							</span>
						</li>
					</ul>
					<div class="act">
						<pre class="install" aria-label="install brnrd"><code
								><span class="prompt">$ </span>{INSTALL_LINE}</code
							></pre>
					</div>
				</article>

				<article class="plan ours" aria-labelledby="premium-title" data-pricing-plan="premium">
					<h3 id="premium-title" class="eyebrow-s">premium · what runs on ours</h3>
					<p class="figure">
						{premiumMonthly}<span class="per">/mo per person</span>
					</p>
					<p class="sub">{taxNote}</p>
					<p class="sub gold">founding price · locked: no price change for a live subscription</p>
					<ul class="rows">
						<li>everything in free</li>
						<li>a ready-made way to reach your computer from anywhere, kept running for you</li>
						<li>brnrd.dev: your board in any browser, on your phone too</li>
						<li>the Telegram bot, so you can write to brnrd from your phone</li>
						<li>the GitHub connection, set up and looked after by us</li>
						<li>several computers, when that is ready</li>
					</ul>
					<p class="fine">
						Try it free for 14 days. The clock starts when your computer first connects. No card
						needed. One plan, one price per person. If you cancel, the founding price ends with the
						subscription.
					</p>
					<div class="act">
						<!-- after the sign-in, the page with the subscribe button, not the board -->
						<!-- eslint-disable svelte/no-navigation-without-resolve -- resolve() takes no query; its path is resolved -->
						<a class="btn" href={`${resolve('/login')}?next=${encodeURIComponent(ACCOUNT_PATH)}`}
							>subscribe · {premiumMonthly}/mo</a
						>
						<!-- eslint-enable svelte/no-navigation-without-resolve -->
					</div>
				</article>
			</div>
		</section>

		<div class="notes">
			<section aria-labelledby="cannot-pay-title">
				<h2 id="cannot-pay-title" class="eyebrow-s">if you cannot pay</h2>
				<p>
					Want to reach brnrd from anywhere and cannot pay for it? Write to
					<a class="link" href={`mailto:${CONTACT}`}>{CONTACT}</a>
					and you get it.
				</p>
			</section>
			<section aria-labelledby="bring-title">
				<h2 id="bring-title" class="eyebrow-s">bring someone</h2>
				<p>
					When someone you brought subscribes, write to the same address. You both get a month.
					b¬ᴗ¬d
				</p>
			</section>
			<section aria-labelledby="never-title">
				<!-- "not", not "never": credits or a cloud computer may be sold one day, as
				     a separate thing a person chooses to buy (his 12680). -->
				<h2 id="never-title" class="eyebrow-s">not priced</h2>
				<p>
					Tokens, projects, threads, and how much brnrd remembers. Tokens are how AI use is counted:
					you pay your AI provider for them directly, and brnrd does not meter them.
				</p>
			</section>
		</div>

		<footer>
			<p>
				prices at checkout are set by Stripe and shown, VAT included, before you pay ·
				<a href={resolve('/terms')}>terms</a>
				·
				<a href={resolve('/privacy')}>privacy</a>
				<!-- Same gate as the landing footer: linked only once the notice
				     actually identifies the publisher (see $lib/legalNotice). -->
				{#if legalNoticeReady}
					· <a href={resolve('/legal-notice')}>mentions légales</a>
				{/if}
			</p>
		</footer>
	</main>
</div>

<style>
	.page {
		min-height: 100vh;
		background: var(--scene-bg);
		color: var(--scene-ink);
		font: 16px/1.55 var(--scene-sans);
		-webkit-font-smoothing: antialiased;
	}
	.sr-only {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}
	.eyebrow-s {
		margin: 0;
		font-size: 12px;
		font-weight: 500;
		letter-spacing: 0.18em;
		text-transform: uppercase;
		color: var(--scene-quiet);
	}
	.ours .eyebrow-s {
		color: var(--scene-gold);
	}
	#pricing-title {
		font-size: clamp(34px, 5.2vw, 60px);
		line-height: 1.02;
		letter-spacing: -0.03em;
		font-weight: 650;
		margin: 14px 0 18px;
	}
	#pricing-title span {
		color: var(--scene-soft);
	}
	.lead {
		color: var(--scene-soft);
		max-width: 520px;
		margin: 0;
	}
	main {
		padding: 0 clamp(20px, 6vw, 72px) 80px;
		max-width: 1180px;
		margin: 0 auto;
	}
	.plans {
		display: grid;
		grid-template-columns: 1fr;
		margin-top: 18px;
		border-top: 1px solid var(--scene-edge);
	}
	.plan {
		position: relative;
		display: flex;
		flex-direction: column;
		padding: 26px 0 30px;
	}
	.plan.ours {
		border-top: 1px solid var(--scene-edge);
		padding: 30px 0 6px;
	}
	.plan.ours::before {
		content: '';
		position: absolute;
		left: 0;
		top: -1px;
		width: 64px;
		height: 2px;
		background: var(--scene-gold);
	}
	.figure {
		margin: 26px 0 10px -5px;
		font-size: clamp(88px, 11.5vw, 136px);
		font-weight: 250;
		line-height: 0.9;
		letter-spacing: -0.055em;
	}
	.figure .per {
		margin-left: 10px;
		font-size: 14px;
		font-weight: 400;
		letter-spacing: 0;
		color: var(--scene-quiet);
	}
	.sub {
		margin: 6px 0 0;
		font-size: 15px;
		color: var(--scene-soft);
	}
	.sub.gold {
		color: var(--scene-gold);
	}
	.rows {
		list-style: none;
		padding: 0;
		margin: 34px 0 0;
		counter-reset: n;
	}
	.rows li {
		counter-increment: n;
		display: grid;
		grid-template-columns: 40px 1fr;
		padding: 13px 0;
		border-top: 1px solid rgba(255, 255, 255, 0.08);
		color: #cfd4d1;
		font-size: 15px;
	}
	.rows li::before {
		content: counter(n, decimal-leading-zero);
		font: 11px/2.1 var(--scene-mono);
		letter-spacing: 0.06em;
		color: var(--scene-quiet);
	}
	.ours .rows li::before {
		color: var(--scene-gold);
		opacity: 0.75;
	}
	.fine {
		margin: 14px 0 0;
		font-size: 13px;
		color: var(--scene-quiet);
	}
	.act {
		margin-top: auto;
		padding-top: 34px;
	}
	.install {
		margin: 0;
		padding: 14px 0;
		overflow-x: auto;
		white-space: pre-wrap;
		font: 13px/1.5 var(--scene-mono);
		color: #dfe4e1;
		border-top: 1px solid rgba(255, 255, 255, 0.08);
		border-bottom: 1px solid rgba(255, 255, 255, 0.08);
	}
	.prompt {
		color: var(--scene-quiet);
		user-select: none;
	}
	.btn {
		display: inline-block;
		padding: 12px 20px;
		font-size: 14px;
		font-weight: 550;
		text-decoration: none;
		background: var(--scene-ink);
		color: #0b0c0c;
		border: 1px solid var(--scene-ink);
	}
	.link {
		color: var(--scene-sky);
	}
	.notes {
		display: grid;
		grid-template-columns: 1fr;
		gap: 22px;
		margin-top: 64px;
	}
	.notes p {
		margin: 8px 0 0;
		color: var(--scene-soft);
		font-size: 15px;
	}
	footer {
		margin-top: 72px;
		padding-top: 20px;
		border-top: 1px solid #1e2120;
		color: var(--scene-quiet);
		font-size: 12px;
	}
	footer p {
		margin: 0;
	}
	footer a {
		color: inherit;
	}
	@media (min-width: 768px) {
		.plans {
			grid-template-columns: 1fr 1fr;
		}
		.plan {
			padding: 30px 56px 6px 0;
		}
		.plan.ours {
			padding: 30px 0 6px 56px;
			border-top: 0;
			border-left: 1px solid #242827;
		}
		.plan.ours::before {
			left: 56px;
		}
		.notes {
			grid-template-columns: repeat(3, 1fr);
		}
	}
</style>
