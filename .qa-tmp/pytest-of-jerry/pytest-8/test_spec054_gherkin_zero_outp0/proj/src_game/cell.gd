extends RefCounted


func work(n: int) -> int:
	var acc = 0
	for i in range(n):
		acc += i
	return acc
