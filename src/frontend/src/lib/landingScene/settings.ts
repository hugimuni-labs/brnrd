// The playground exports these keys as one JSON object. The product supplies its own
// scroll position and always displays the existing headline.
export interface SceneSettings {
	seed: number;
	slabs: number;
	hMin: number;
	hMax: number;
	thick: number;
	width: number;
	spacing: number;
	irregular: number;
	avenue: number;
	nearSlab: boolean;
	clear: boolean;
	inscribed: number;
	glyphs: number;
	body: 'assemblies' | 'rings' | 'recursive';
	order: number;
	broken: number;
	blocks: number;
	fat: number;
	size: number;
	dist: number;
	height: number;
	offAxis: number;
	tilt: number;
	spin: number;
	core: number;
	glow: number;
	pieces: 'casts' | 'real pieces';
	minor: number;
	threads: number;
	threadGlow: number;
	arc: number;
	world: 'lines' | 'structures' | 'both' | 'nothing';
	worldAmount: number;
	apW: number;
	apH: number;
	apPower: number;
	lightY: number;
	light: number;
	fill: number;
	ambient: number;
	haze: number;
	grain: number;
	exposure: number;
	session: number;
	fov: number;
	copy: boolean;
}

export const sceneSettings: SceneSettings = {
	seed: 7,
	// slabs: the self
	slabs: 46,
	hMin: 18,
	hMax: 150,
	thick: 3.5,
	width: 26,
	spacing: 1,
	irregular: 0.35,
	avenue: 26,
	nearSlab: true,
	clear: true,
	inscribed: 0.5,
	glyphs: 0.55,
	// resonance: one session
	body: 'assemblies',
	order: 6,
	broken: 0.45,
	blocks: 96,
	fat: 0.5,
	size: 84,
	dist: 400,
	height: 165,
	offAxis: 105,
	tilt: 62,
	spin: 1,
	core: 0.34,
	glow: 0.26,
	pieces: 'casts',
	minor: 2,
	// threads: attention
	threads: 14,
	threadGlow: 0.9,
	arc: 0.35,
	// floor: the world
	world: 'lines',
	worldAmount: 0.6,
	// light: you
	apW: 2.2,
	apH: 170,
	apPower: 3.2,
	lightY: 34,
	light: 4.2,
	fill: 0.6,
	ambient: 0.04,
	haze: 0.5,
	grain: 0.35,
	exposure: 1.1,
	// session
	session: 0.55,
	// camera
	fov: 46,
	copy: true
};

export const presenceCamera = {
	position: [-9, 3.2, 74],
	target: [44, 74, -300]
} as const;
