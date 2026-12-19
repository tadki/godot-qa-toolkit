extends RefCounted


func _is_test_script(script):
	var from = script.get_base_script()
	while(from and from.resource_path != 'res://addons/gut/test.gd'):
		from = from.get_base_script()

	return from != null


func _show_errors(errs):
	var text = "Cannot run tests"
	for e in errs:
		text += str('*  ', e, "\n")
	return text
