import { whenBooted } from '$lib/boot';
// The page reads whole before and without the scene (F2): the poster stands behind it, and the canvas
// replaces the poster only after its first good frame. Reduced motion keeps the poster (F4).
export function mountLandingScene(content: HTMLElement): () => void {
	const motion = matchMedia('(prefers-reduced-motion: reduce)');
	if (!content.querySelector('[data-step]')) return () => {};

	// Fetch the scene's module while the boot curtain plays: it is the page's largest file, and waiting
	// for the curtain to lift before asking for it only adds the fetch to the time to the first frame.
	let module: Promise<typeof import('./attachScene')> | undefined;
	const load = () => (module ??= import('./attachScene'));
	if (!motion.matches) load().catch(() => (module = undefined));

	let pending = 0;
	let stop: (() => void) | undefined;
	let generation = 0;
	let ready = false;
	function reset() {
		generation++;
		cancelAnimationFrame(pending);
		stop?.();
		stop = undefined;
	}

	function update() {
		reset();
		if (!ready || motion.matches) return;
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
			const { attachScene } = await load();
			if (attempt !== generation || motion.matches) return;
			stop = attachScene(content, canvas, context, release);
		} catch (error) {
			if (attempt !== generation) return;
			reset();
			console.warn('The landing scene could not start', error);
		}
	}

	motion.addEventListener('change', update);
	const cancelBoot = whenBooted(() => {
		ready = true;
		update();
	});
	return () => {
		cancelBoot();
		motion.removeEventListener('change', update);
		reset();
	};
}
