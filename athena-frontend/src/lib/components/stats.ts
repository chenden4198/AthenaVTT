// Shared blockout stat types for the stats panel and mech sheet modal.

export type StatPair = { value: number; max: number };

export type MechStats = {
	hp: StatPair;
	heat: StatPair;
	structure: StatPair;
	stress: StatPair;
	speed: number;
	sens: number;
	eva: number;
	edef: number;
};
