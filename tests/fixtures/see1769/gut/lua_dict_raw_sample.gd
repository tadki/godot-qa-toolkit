extends RefCounted

const RAW_PATTERN = r"\d+ = \d+"

func build() -> Dictionary:
	var triple = """line one
line two"""
	return {
		"name" = "gut",
		"pattern" = RAW_PATTERN,
		"doc" = triple
	}
