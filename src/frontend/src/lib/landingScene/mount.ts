import { whenBooted } from '$lib/boot';
export function mountLandingScene(content: HTMLElement): () => void {
	const motion = matchMedia('(prefers-reduced-motion: reduce)');
	const hero = content.querySelector<HTMLElement>('section');
	const comparison = hero?.nextElementSibling;
	const headline = hero?.querySelector('h1');
	if (!headline || !(comparison instanceof HTMLElement)) return () => {};
	const endSection = comparison;

	let pending = 0;
	let stop: (() => void) | undefined;
	let generation = 0;
	let ready = false;
	const reveal = new MutationObserver(update);
	function reset() {
		generation++;
		cancelAnimationFrame(pending);
		stop?.();
		stop = undefined;
	}

	function update() {
		reset();
		// The intro curtain and the headline reveal both run before the scene.
		// typeReveal keeps aria-label on the heading until its plain text settles.
		if (!ready || motion.matches || headline?.hasAttribute('aria-label')) return;
		const attempt = generation;
		// Leave a paint before fetching or compiling the backdrop.
		pending = requestAnimationFrame(() => {
			pending = requestAnimationFrame(() => void start(attempt));
		});
	}

	async function start(attempt: number) {
		if (attempt !== generation || motion.matches) return;
		const canvas = document.createElement('canvas');
		const options: WebGLContextAttributes = {
			antialias: true,
			powerPreference: 'high-performance'
		};
		const context = canvas.getContext('webgl2', options) ?? canvas.getContext('webgl', options);
		if (!context || context.isContextLost()) return;

		// If we leave while the module loads, the detached canvas still owns a context.
		const release = () => context.getExtension('WEBGL_lose_context')?.loseContext();
		stop = release;
		try {
			const { attachScene } = await import('./attachScene');
			if (attempt !== generation || motion.matches) return;
			stop = attachScene(content, endSection, canvas, context, release);
		} catch (error) {
			if (attempt !== generation) return;
			reset();
			console.warn('The landing scene could not start', error);
		}
	}

	reveal.observe(headline, { attributes: true, attributeFilter: ['aria-label'] });
	motion.addEventListener('change', update);
	const cancelBoot = whenBooted(() => {
		ready = true;
		update();
	});
	return () => {
		cancelBoot();
		reveal.disconnect();
		motion.removeEventListener('change', update);
		reset();
	};
}
