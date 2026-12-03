extends RefCounted
func roll(rng: RandomNumberGenerator) -> int:
	return rng.randi_range(1, 6)
