.PHONY: test compile test-gst run

PYTHON ?= python3

compile:
	$(PYTHON) -m py_compile *.py

test: compile
	$(PYTHON) test_beats.py
	$(PYTHON) test_scan_sort.py
	$(PYTHON) test_player_order.py
	$(PYTHON) test_pleione_p0.py
	$(PYTHON) test_p1.py

test-gst:
	$(PYTHON) test_gst.py

run:
	$(PYTHON) pleione_player.py
