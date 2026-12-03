extends RefCounted
func pressed() -> bool:
	return Input.is_pressed("x")
