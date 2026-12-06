import { createScene } from './scene';
import './scene.css';

export function attachScene(
	content: HTMLElement,
	endSection: HTMLElement,
	canvas: HTMLCanvasElement,
	context: WebGLRenderingContext | WebGL2RenderingContext,
	release: () => void
): () => void {
	const layer = document.createElement('div');
	layer.className = 'landing-scene-layer';
	layer.setAttribute('aria-hidden', 'true');
	const viewport = document.createElement('div');
	viewport.className = 'landing-scene-viewport';
	const grain = document.createElement('div');
	grain.className = 'landing-scene-grain';
	viewport.append(canvas, grain);
	layer.append(viewport);

	const scene = createScene(canvas, context, grain);
	let frame = 0;
	let visible = true;
	let disposed = false;
	let width = 0;
	let height = 0;
	let end = 1;
	const start = performance.now();

	function resize() {
		const viewportWidth = document.documentElement.clientWidth;
		const viewportHeight = window.innerHeight;
		const contentTop = content.getBoundingClientRect().top + scrollY;
		const sectionBottom = endSection.getBoundingClientRect().bottom + scrollY;
		end = Math.max(1, sectionBottom - viewportHeight);
		layer.style.width = `${viewportWidth}px`;
		layer.style.height = `${sectionBottom - contentTop}px`;
		viewport.style.height = `${viewportHeight}px`;
		if (width !== viewportWidth || height !== viewportHeight) {
			width = viewportWidth;
			height = viewportHeight;
			scene.resize(width, height);
		}
	}

	function draw(now: number) {
		const session = Math.min(1, Math.max(0, scrollY / end));
		scene.render((now - start) / 1000, session);
	}

	function tick(now: number) {
		frame = 0;
		try {
			draw(now);
			schedule();
		} catch (error) {
			dispose();
			console.warn('The landing scene stopped rendering', error);
		}
	}

	function schedule() {
		if (!disposed && !frame && visible && !document.hidden) {
			frame = requestAnimationFrame(tick);
		}
	}

	const layout = new ResizeObserver(resize);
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
		layout.disconnect();
		intersection.disconnect();
		window.removeEventListener('resize', resize);
		document.removeEventListener('visibilitychange', schedule);
		canvas.removeEventListener('webglcontextlost', dispose);
		layer.remove();
		content.classList.remove('landing-scene-active');
		scene.dispose();
		release();
	}

	try {
		resize();
		draw(performance.now());
		canvas.dataset.landingScene = '';
		content.classList.add('landing-scene-active');
		content.prepend(layer);
		canvas.addEventListener('webglcontextlost', dispose);
		window.addEventListener('resize', resize);
		document.addEventListener('visibilitychange', schedule);
		layout.observe(content);
		layout.observe(endSection);
		intersection.observe(layer);
		schedule();
	} catch (error) {
		dispose();
		throw error;
	}
	return dispose;
}
