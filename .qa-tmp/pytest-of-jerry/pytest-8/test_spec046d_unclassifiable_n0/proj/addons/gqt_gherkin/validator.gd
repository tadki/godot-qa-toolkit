# test validator stub (real SceneTree script)
extends SceneTree

func _init() -> void:
	var ok := true
	var reasons: Array = []
	var f := FileAccess.open("res://addons/gqt_gherkin/schema.json", FileAccess.READ)
	if f == null:
		ok = false
		reasons.append("schema.json unreadable")
	else:
		if JSON.parse_string(f.get_as_text()) == null:
			ok = false
			reasons.append("schema.json unparseable")
	if not ResourceLoader.exists("res://addons/gqt_gherkin/harness.gd"):
		ok = false
		reasons.append("harness.gd missing")
	var feats := DirAccess.get_files_at("res://addons/gqt_gherkin/features")
	if feats.is_empty():
		ok = false
		reasons.append("features empty")
	print(JSON.stringify({"ok": ok, "supported_majors": [1],
		"reason": "" if ok else "; ".join(reasons)}))
	quit(0)
