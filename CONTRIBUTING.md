# Contributing

## Setup

Clone this repository and zim's source side by side; the tests run on
zim's own test framework:

```
git clone <this repo> zim-plugin-footnotes
git clone https://github.com/zim-desktop-wiki/zim-desktop-wiki.git
cd zim-plugin-footnotes
```

To test against your installed zim version, check out its tag in the zim
clone, e.g. `git -C ../zim-desktop-wiki checkout 0.76.3`.

zim needs PyGObject. Building it with pip needs the GTK and cairo
development headers; a virtualenv on the system Python (3.10 or later)
reuses the distribution's `python3-gi` instead:

```
sudo apt install python3-gi gir1.2-gtk-3.0   # Debian/Ubuntu, if missing
pyenv virtualenv --system-site-packages system zim-footnotes
pyenv activate zim-footnotes
pip install -r requirements.txt
```

`requirements.txt` brings black, coverage and IPython.

In the virtualenv, start scripts with `python`: `./run_tests.py` runs
`/usr/bin/python3`, outside the virtualenv.

## Tests

```
ZIM_SRC=../zim-desktop-wiki python run_tests.py
```

Coverage of `footnotes.py`, kept at 95% or more:

```
COVERAGE_FILE=$PWD/.coverage ZIM_SRC=../zim-desktop-wiki \
python -m coverage run --include='*/footnotes.py' run_tests.py
python -m coverage report -m
```

## Formatting

```
black footnotes.py test_footnotes.py run_tests.py
```

## Debugging

`PYTHONBREAKPOINT=IPython.core.debugger.set_trace` makes `breakpoint()`
open IPython's debugger (`ipdb>`, with completion and colors) instead of
plain pdb. `c` continues, `n` next line, `s` step in, `p expr` prints.

### Breakpoint in the plugin, zim in IPython

Run zim from source on a scratch config and notebook, so your installed
zim, its settings and your notebooks stay untouched. Once:

```
mkdir -p /tmp/zim-dev/data/zim/plugins /tmp/zim-dev/notebook
ln -sf "$PWD/footnotes.py" /tmp/zim-dev/data/zim/plugins/
```

Put `breakpoint()` where to stop, e.g. at the top of `insert_footnote()`,
then:

```
XDG_CONFIG_HOME=/tmp/zim-dev/config XDG_DATA_HOME=/tmp/zim-dev/data \
XDG_CACHE_HOME=/tmp/zim-dev/cache \
PYTHONBREAKPOINT=IPython.core.debugger.set_trace ipython

In [1]: %run ../zim-desktop-wiki/zim.py --standalone /tmp/zim-dev/notebook
```

`--standalone` starts a new zim process instead of handing over to a
running zim. The first time, enable "Footnotes" in Edit > Preferences >
Plugins. Trigger the code (Insert > Footnote): zim freezes and the
`ipdb>` prompt shows in the terminal; `c` gives zim back. zim reads
`footnotes.py` once per process: after editing it, quit zim and IPython
and start again.

### Breakpoint in a test

Put `breakpoint()` in a test of `test_footnotes.py`, or in plugin code a
test calls, then:

```
ZIM_SRC=../zim-desktop-wiki \
PYTHONBREAKPOINT=IPython.core.debugger.set_trace python run_tests.py
```

The run stops at `ipdb>` in that test; `c` goes on with the other tests.
