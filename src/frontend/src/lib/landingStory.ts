// The landing's slides, agreed with Arseni on 2026-12-07 (brnrd-self threads/landing-story).
// One entry per slide: adding or cutting a slide is one row here and its <section> in Landing.svelte.
// A slide picks what the scene attends to (camera view, whether the stones stand, how dim the scene is).
// It never picks time: ambient motion and the session keep their own clock, and scroll never scrubs.
export interface Slide {
	id: string;
	label: string;
	view: string;
	stones: 'built' | 'shed';
	dim?: boolean;
}

export const SLIDES: Slide[] = [
	{ id: 'presence', label: 'presence', view: 'Presence', stones: 'built' },
	// the camera holds the first screen's framing, so the drop is seen where the wheel stood
	{ id: 'continuity', label: 'continuity', view: 'Presence', stones: 'shed' },
	{ id: 'multiplicity', label: 'multiplicity', view: 'Multiplicity', stones: 'built' },
	{ id: 'work', label: 'how it works', view: 'Multiplicity', stones: 'built', dim: true },
	{ id: 'start', label: 'start', view: 'Foundation', stones: 'built' }
];

export const slideNumber = (id: string) =>
	String(SLIDES.findIndex((s) => s.id === id) + 1).padStart(2, '0');
