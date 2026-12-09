// The studio chooses how to observe the world, not a second world to animate.
export const studyDefaults = {
	medium: 'cinema',
	projection: 'perspective',
	ground: 'paper',
	framing: 'observer',
	density: 0.55,
	accent: true,
	typeVoice: 'neutral',
	motionRate: 1,
	freeze: false,
	showArchitecture: true,
	showBody: true,
	showThreads: true
};

export type StudySettings = typeof studyDefaults;

export const studies = {
	'Original cinema': {},
	'Engraved archive': { medium: 'etch', projection: 'orthographic', framing: 'plate' },
	'Informational grain': { medium: 'stipple', framing: 'fragment', density: 0.8 },
	'Notational matter': { medium: 'notation', projection: 'orthographic', framing: 'fragment' },
	'Invisible presence': { medium: 'field', showBody: false, ground: 'night', accent: false },
	'High-key encounter': { medium: 'solid', ground: 'paper', framing: 'encounter' },
	'Typographic negative space': {
		medium: 'field',
		framing: 'peripheral',
		typeVoice: 'editorial',
		showBody: false
	}
} satisfies Record<string, Partial<StudySettings>>;
