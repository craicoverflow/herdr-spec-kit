# make test runs everything; make -j4 test runs the Python test files in parallel.
PY_TESTS := $(basename $(notdir $(wildcard tests/test_*.py)))

.PHONY: test test-python test-mod $(PY_TESTS)

test: test-python test-mod

test-python: $(PY_TESTS)

$(PY_TESTS):
	python3 -m unittest discover -s tests -p $@.py -v

test-mod:
	node --test mods/herdr-spec-kit-control-room/test/*.test.js mods/herdr-chat/test/*.test.js
