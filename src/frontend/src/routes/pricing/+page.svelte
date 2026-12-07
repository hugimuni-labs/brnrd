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

	// The support address (his review of #3036, 2026-12-06).
	const CONTACT = 'support@hugimuni.fr';
	// The guide to reaching your own machine through your own tunnel (#3037).
	const REACH_GUIDE = 'https://hugimuni-labs.github.io/brnrd/guides/reach/';

	// Pricing (his go 10242, 2026-11-05; brnrd-self threads/pricing/design.md):
	// price what costs us, the deployment; not the trust product or the
	// user's fuel. Two tiers: the whole local product free, reach at €12/mo
	// per person, a founding price locked for a live subscription. Stripe
	// Price objects stay authoritative at checkout — this page is the offer,
	// not the invoice. Settled rule, 2026-12-06 (brnrd-self threads/pricing-rule/
	// design.md): what runs on your machine is free, reaching it yourself
	// through your own tunnel included; what runs on ours is paid.
	let pricing = $state<PricingFigures | null>(null);

	const legalNoticeReady = legalNoticeIsComplete();

	onMount(async () => {
		pricing = await fetchPricing();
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
		'What runs on your machine is free, with every guard and receipt. What runs on ours is paid: brnrd.dev, Telegram and the GitHub App, at €12 a month.';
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

<div class="mx-auto max-w-4xl p-6">
	<header class="flex items-start justify-between gap-4">
		<div>
			<a href={resolve('/')} class="font-mono text-3xl font-semibold tracking-tight text-amber-100"
				>brnrd</a
			>
			<p class="mt-1 font-mono text-[11px] tracking-wide text-ink-quiet uppercase">pricing</p>
		</div>
		<nav class="flex items-center gap-4 pt-2">
			<a
				href={resolve('/')}
				class="font-mono text-[11px] tracking-wide text-ink-quiet uppercase hover:text-stone-300"
				>home</a
			>
			<a
				href={resolve('/login')}
				class="border border-amber-700 bg-amber-950/40 px-3 py-1.5 font-mono text-[11px] tracking-wide text-amber-200 uppercase hover:bg-amber-950/70"
				>sign in</a
			>
		</nav>
	</header>

	<main>
		<section class="mt-10 max-w-3xl" aria-labelledby="pricing-title">
			<p class="eyebrow">pricing</p>
			<h1
				id="pricing-title"
				class="mt-2 font-mono text-2xl font-semibold tracking-tight text-amber-100 md:text-3xl"
			>
				What runs on your machine is free. What runs on ours is paid.
			</h1>
			<p class="mt-4 max-w-2xl text-sm leading-relaxed text-stone-400">
				brnrd runs on your machine with the agent CLI and model subscription you already pay for. We
				charge for the reach we keep running, and not for your tokens, your projects, or the guards
				that make it safe to hand work over.
			</p>
		</section>

		<section class="mt-10" aria-labelledby="plans-title">
			<h2 id="plans-title" class="sr-only">plans</h2>
			<!-- A price list, not two boxes (his 12650, 12680): a hairline across, a rule
			     between the plans, a large thin figure, numbered rows. -->
			<div class="plans">
				<article
					class="plan flex h-full flex-col"
					aria-labelledby="free-title"
					data-pricing-plan="free"
				>
					<h3 id="free-title" class="eyebrow">free</h3>
					<p class="figure">€0</p>
					<p class="font-mono text-[11px] text-ink-quiet">
						what runs on your machine · free, forever
					</p>
					<ul class="rows text-sm text-stone-400">
						<li>the loom on your machine, on your own fuel</li>
						<li>your own GitHub, unlimited repositories and threads</li>
						<li>the local board</li>
						<li>every guard and every receipt</li>
						<li>
							<!-- one child: a row is a grid of number and text -->
							<span>
								reaching your own machine yourself, through a tunnel you set up: a private network
								such as Tailscale, or a public tunnel. Our servers are not in that path.
								<a class="text-sky-400 underline" href={REACH_GUIDE}>The guide.</a>
							</span>
						</li>
					</ul>
					<div class="mt-auto pt-6">
						<pre
							class="install overflow-x-auto font-mono text-[12px] whitespace-pre-wrap text-stone-200"
							aria-label="install brnrd"><code
								><span class="text-ink-mute select-none">$ </span>{INSTALL_LINE}</code
							></pre>
					</div>
				</article>

				<article
					class="plan ours flex h-full flex-col"
					aria-labelledby="premium-title"
					data-pricing-plan="premium"
				>
					<h3 id="premium-title" class="eyebrow">premium · what runs on ours</h3>
					<p class="figure">
						{premiumMonthly}<span class="per">/mo per person</span>
					</p>
					<p class="mt-1 font-mono text-[11px] text-ink-quiet">{taxNote}</p>
					<p class="mt-1 font-mono text-[11px] text-amber-200/80">
						founding price · locked: no price change for a live subscription
					</p>
					<ul class="rows text-sm text-stone-400">
						<li>everything in free</li>
						<li>the ready-made reach, kept running for you</li>
						<li>brnrd.dev: your board from anywhere, phone included</li>
						<li>the Telegram bot, through the hosted relay</li>
						<li>the GitHub identity we manage for you</li>
						<li>several machines, when that ships</li>
					</ul>
					<p class="mt-4 text-xs leading-relaxed text-ink-quiet">
						Try it free for 14 days. The clock starts when your computer first connects. No card.
						One plan, one price per person. Cancel and the founding price goes with the
						subscription.
					</p>
					<div class="mt-auto pt-6">
						<!-- after the sign-in, the page with the subscribe button, not the board -->
						<!-- eslint-disable svelte/no-navigation-without-resolve -- resolve() takes no query; its path is resolved -->
						<a
							class="inline-flex w-full items-center justify-center border border-amber-700 bg-amber-950/40 px-3 py-2.5 font-mono text-[12px] tracking-wide text-amber-200 uppercase hover:bg-amber-950/70"
							href={`${resolve('/login')}?next=${encodeURIComponent(ACCOUNT_PATH)}`}
							>subscribe · {premiumMonthly}/mo</a
						>
						<!-- eslint-enable svelte/no-navigation-without-resolve -->
					</div>
				</article>
			</div>
		</section>

		<section class="mt-10 max-w-2xl" aria-labelledby="cannot-pay-title">
			<h2 id="cannot-pay-title" class="eyebrow">if you cannot pay</h2>
			<p class="mt-2 text-sm leading-relaxed text-stone-400">
				Want the reach and cannot pay for it? Write to
				<a class="text-sky-400 underline" href={`mailto:${CONTACT}`}>{CONTACT}</a>
				and you get it.
			</p>
			<h2 class="eyebrow mt-6">bring someone</h2>
			<p class="mt-2 text-sm leading-relaxed text-stone-400">
				Someone you brought subscribes. You write to the same address. You both get a month. b¬ᴗ¬d
			</p>
		</section>

		<section class="mt-10 max-w-2xl" aria-labelledby="never-title">
			<!-- "not", not "never": credits or a cloud machine may be sold one day, as
			     a separate thing a person chooses to buy (his 12680). -->
			<h2 id="never-title" class="eyebrow">not priced</h2>
			<p class="mt-2 text-sm leading-relaxed text-stone-400">
				Tokens, projects, threads, and the size of your resident's memory. You bring your own fuel
				from your model vendor, and brnrd does not meter it.
			</p>
		</section>
	</main>

	<footer class="mt-14 border-t border-stone-800 pt-4">
		<p class="font-mono text-[10px] text-ink-mute">
			prices at checkout are set by Stripe and shown, VAT included, before you pay ·
			<a class="hover:text-stone-300" href={resolve('/terms')}>terms</a>
			·
			<a class="hover:text-stone-300" href={resolve('/privacy')}>privacy</a>
			<!-- Same gate as the landing footer: linked only once the notice
			     actually identifies the publisher (see $lib/legalNotice). -->
			{#if legalNoticeReady}
				· <a class="hover:text-stone-300" href={resolve('/legal-notice')}>mentions légales</a>
			{/if}
		</p>
	</footer>
</div>

<style>
	.plans {
		display: grid;
		grid-template-columns: 1fr;
		border-top: 1px solid #292524;
	}
	.plan {
		position: relative;
		padding: 28px 0 30px;
	}
	.plan.ours {
		border-top: 1px solid #292524;
	}
	.plan.ours::before {
		content: '';
		position: absolute;
		left: 0;
		top: -1px;
		width: 64px;
		height: 2px;
		background: #c5ab7c;
	}
	.figure {
		margin: 22px 0 10px -4px;
		font-family: ui-sans-serif, system-ui, sans-serif;
		font-size: clamp(72px, 10vw, 120px);
		font-weight: 250;
		line-height: 0.9;
		letter-spacing: -0.055em;
		color: #fef3c7;
	}
	.figure .per {
		margin-left: 10px;
		font-size: 14px;
		font-weight: 400;
		letter-spacing: 0;
		color: #8a8f8c;
	}
	.rows {
		margin-top: 28px;
		counter-reset: n;
	}
	.rows li {
		display: grid;
		grid-template-columns: 40px 1fr;
		padding: 11px 0;
		border-top: 1px solid rgba(255, 255, 255, 0.08);
		counter-increment: n;
	}
	.rows li::before {
		content: counter(n, decimal-leading-zero);
		font:
			11px/1.9 ui-monospace,
			monospace;
		letter-spacing: 0.06em;
		color: #6f7471;
	}
	.ours .rows li::before {
		color: #c5ab7c;
		opacity: 0.75;
	}
	.install {
		padding: 14px 0;
		border-top: 1px solid rgba(255, 255, 255, 0.08);
		border-bottom: 1px solid rgba(255, 255, 255, 0.08);
	}
	@media (min-width: 768px) {
		.plans {
			grid-template-columns: 1fr 1fr;
		}
		.plan {
			padding: 30px 48px 6px 0;
		}
		.plan.ours {
			padding: 30px 0 6px 48px;
			border-top: 0;
			border-left: 1px solid #242827;
		}
		.plan.ours::before {
			left: 48px;
		}
	}
</style>
