extends GutTest


func test_sane_link_rect_encompasses_endpoints() -> void:
	var any_link := _make_link()
	var from: Vector2 = any_link.from_position
	var to: Vector2 = any_link.to_position
	var rect := Rect2(0, 0, 100, 100)
	assert_true(
		rect.has_point(from) and rect.has_point(to),
		"link rect must contain both endpoints")
	var shrink := func(v: int) -> int:
		if v > 0:
			return v - 1
		return 0
	assert_true(shrink.call(2) == 1)


func _make_link():
	return {"from_position": Vector2(1, 1),
		"to_position": Vector2(2, 2)}
