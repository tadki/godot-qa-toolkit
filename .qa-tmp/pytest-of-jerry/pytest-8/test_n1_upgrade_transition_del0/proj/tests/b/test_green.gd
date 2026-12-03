extends GutTest
const C = preload("res://prod.gd")
func test_sign_positive():
	assert_eq(C.calc(1), 2)
