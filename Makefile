VERSION := 1.0.0

.PHONY: all run test test-gui lint integration install uninstall deb fixtures clean

all: lint test

run:
	./pakforge

test:
	python3 -m unittest discover -s tests -v

# Needs xvfb and GTK4/libadwaita; performs a user-scoped install/uninstall via the GUI.
test-gui:
	GTK_A11Y=none GSK_RENDERER=cairo xvfb-run -a -s "-screen 0 1280x900x24" python3 tests/gui_smoke.py

lint:
	python3 -m compileall -q src tests
	@if command -v pyflakes3 >/dev/null 2>&1; then pyflakes3 src tests; \
	elif command -v pyflakes >/dev/null 2>&1; then pyflakes src tests; \
	else echo "pyflakes not installed; skipping import checks"; fi

# End-to-end test: installs dummy packages system-wide using sudo, then removes them.
integration:
	./tests/integration.sh

install:
	./install.sh

uninstall:
	./uninstall.sh

deb:
	./packaging/build-deb.sh

fixtures:
	python3 tests/make_fixtures.py build/fixtures

clean:
	rm -rf build dist
	find src tests -type d -name __pycache__ -prune -exec rm -rf {} +
