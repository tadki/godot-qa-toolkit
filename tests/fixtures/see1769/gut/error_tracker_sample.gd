extends RefCounted

var treat_gut_errors_as = 1


func add_gut_error(text) -> Dictionary:
	var stackTrace = []
	var test_entry = {}
	var index = 0
	while(index < stackTrace.size() and test_entry == {}):
		var line = stackTrace[index]
		var function = line.get("function")
		if function == current_test_name:
			test_entry = stackTrace[index]
		else:
			index += 1

	return {
		"test_entry" = test_entry,
		"full_stack" = stackTrace
	}


func _is_error_failable(error):
	var is_it = false
	if(error.handled == false):
		is_it = treat_gut_errors_as == 2
	return is_it
