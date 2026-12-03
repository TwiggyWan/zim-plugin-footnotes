#!/usr/bin/python3

# Run the plugin test suite against a zim source checkout.
#
# Reuses zim's own "tests" package so the run gets isolated XDG folders
# (under <zim>/tests/tmp) and never touches the installed zim or its
# configuration.
#
#   ZIM_SRC=/path/to/zim-desktop-wiki ./run_tests.py
#
# ZIM_SRC is required: a zim source checkout (with its "tests" folder).

import os
import sys
import importlib.util
import unittest

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_FILE = "footnotes.py"
ZIM_SRC_VAR = "ZIM_SRC"
EXIT_USAGE = 2
VERBOSE = 2  # unittest level: one line per test
TEST_FILE = os.path.join(REPO_DIR, "test_footnotes.py")


def fail(message):
    sys.stderr.write("error: %s\n" % message)
    sys.exit(EXIT_USAGE)


def main():
    if not os.environ.get(ZIM_SRC_VAR):
        fail("""
                set %s to a zim source checkout
                get one by cloning the zim-desktop-wiki github repository.
                """ % ZIM_SRC_VAR)

    zim_src = os.path.abspath(os.environ[ZIM_SRC_VAR])
    if not os.path.isdir(os.path.join(zim_src, "tests")):
        fail('%s=%s has no "tests" folder' % (ZIM_SRC_VAR, zim_src))

    sys.path.insert(0, zim_src)
    os.chdir(zim_src)  # zim tests resolve data relative to the source root

    # zim locates its "data" folder (icons, templates) from argv[0]
    sys.argv = [os.path.join(zim_src, "zim.py")]

    import tests  # sets up isolated XDG folders, must come before zim imports
    import zim.plugins

    # Expose footnotes.py as "zim.plugins.footnotes" via a symlink in tmp
    plugin_root = os.path.join(tests.TMPDIR, "plugin_src")
    os.makedirs(plugin_root, exist_ok=True)
    link = os.path.join(plugin_root, PLUGIN_FILE)
    if not os.path.lexists(link):
        os.symlink(os.path.join(REPO_DIR, PLUGIN_FILE), link)
    zim.plugins.__path__.insert(0, plugin_root)

    spec = importlib.util.spec_from_file_location("test_footnotes", TEST_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    result = unittest.TextTestRunner(verbosity=VERBOSE).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
