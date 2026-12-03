extends RefCounted
var hp: int = 10
func damage(n: int) -> int:
	return hp - n
