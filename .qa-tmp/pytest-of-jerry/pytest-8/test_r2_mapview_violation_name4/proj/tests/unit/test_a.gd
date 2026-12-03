extends GutTest
const C = preload("res://calc.gd")
func test_a():
	assert_eq(C.new().f(1), 1)
