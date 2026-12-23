import { createScene } from './scene';
import { SLIDES } from '$lib/landingStory';
import { sceneSettings } from './settings';
import './scene.css';

// The scene stands fixed behind the page. Scroll changes what it attends to, never its time (P27):
// the slide nearest the middle of the viewport picks the camera view, whether the stones stand, and
// how dim the scene is. Ambient motion runs on the clock, and transitions run on their own.
export function attachScene(
	content: HTMLElement,
	canvas: HTMLCanvasElement,
	context: WebGLRenderingContext | WebGL2RenderingContext,
	release: () => void
): () => void {
	const layer = document.createElement('div');
	layer.className = 'landing-scene-layer';
	layer.setAttribute('aria-hidden', 'true');
	const grain = document.createElement('div');
	grain.className = 'landing-scene-grain';
	layer.append(canvas, grain);
	const pause = document.createElement('button');
	pause.type = 'button';
	pause.className = 'landing-scene-pause';
	const verb = document.createTextNode('pause');
	const motion = document.createElement('span');
	motion.textContent = ' motion';
	pause.append(verb, motion);
	pause.setAttribute('aria-label', 'pause motion');

	const scene = createScene(canvas, context, grain);
	// pictures of a transition at a set point (e2e/zz-strip.mjs); never in a build
	if (import.meta.env.DEV) Object.assign(window, { landingScene: scene });
	let frame = 0;
	let visible = true;
	let disposed = false;
	let paused = false;
	let width = 0;
	let height = 0;
	let clock = 0;
	let last = performance.now();
	let step = -1;
	const sections = SLIDES.map((s) => content.querySelector<HTMLElement>(`[data-step="${s.id}"]`));

	function resize() {
		const w = document.documentElement.clientWidth;
		const h = window.innerHeight;
		if (w !== width || h !== height) {
			width = w;
			height = h;
			scene.resize(w, h);
		}
	}

	function choose() {
		const middle = window.innerHeight / 2;
		let next = 0;
		sections.forEach((section, i) => {
			if (section && section.getBoundingClientRect().top <= middle) next = i;
		});
		if (next === step) return;
		const first = step < 0;
		const slide = SLIDES[next];
		scene.setView(slide.view, first);
		scene.stage(slide.stones, next > step, first);
		layer.dataset.step = slide.id;
		layer.classList.toggle('dim', !!slide.dim);
		step = next;
		schedule();
	}

	function tick(now: number) {
		frame = 0;
		try {
			clock += Math.min(0.1, (now - last) / 1000);
			last = now;
			scene.render(clock, sceneSettings.session);
			if (!layer.classList.contains('ready')) {
				layer.classList.add('ready');
				content.classList.add('landing-scene-active');
			}
			schedule();
		} catch (error) {
			dispose();
			console.warn('The landing scene stopped rendering', error);
		}
	}

	function schedule() {
		if (!disposed && !frame && visible && !paused && !document.hidden) {
			last = performance.now();
			frame = requestAnimationFrame(tick);
		}
	}

	function toggle() {
		paused = !paused;
		verb.data = paused ? 'play' : 'pause';
		pause.setAttribute('aria-label', `${verb.data} motion`);
		pause.setAttribute('aria-pressed', String(paused));
		if (paused) {
			cancelAnimationFrame(frame);
			frame = 0;
		} else schedule();
	}

	const intersection = new IntersectionObserver(([entry]) => {
		visible = entry.isIntersecting;
		if (visible) schedule();
		else {
			cancelAnimationFrame(frame);
			frame = 0;
		}
	});

	function dispose() {
		if (disposed) return;
		disposed = true;
		cancelAnimationFrame(frame);
		intersection.disconnect();
		window.removeEventListener('resize', resize);
		window.removeEventListener('scroll', choose);
		document.removeEventListener('visibilitychange', schedule);
		canvas.removeEventListener('webglcontextlost', dispose);
		pause.removeEventListener('click', toggle);
		layer.remove();
		pause.remove();
		content.classList.remove('landing-scene-active');
		scene.dispose();
		release();
	}

	try {
		resize();
		choose();
		canvas.dataset.landingScene = '';
		content.prepend(layer);
		// among the menu's links, so a phone's rows make room for it; a wide page pins it to the corner
		const signin = content.querySelector('header nav a:last-child');
		if (signin) signin.before(pause);
		else content.append(pause);
		canvas.addEventListener('webglcontextlost', dispose);
		pause.addEventListener('click', toggle);
		window.addEventListener('resize', resize);
		window.addEventListener('scroll', choose, { passive: true });
		document.addEventListener('visibilitychange', schedule);
		intersection.observe(content);
		schedule();
	} catch (error) {
		dispose();
		throw error;
	}
	return dispose;
}
