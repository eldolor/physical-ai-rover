# spy.sh OUT FILES...: a copy whose page prints each press taken as a Stop; which tests meet one
R=$(git rev-parse --show-toplevel); D=$1; shift; rm -rf $D; mkdir -p $D; cd $R
git ls-files -co --exclude-standard | while IFS= read -r f; do [ -e "$f" ] && printf '%s\0' "$f"; done | xargs -0 cp --parents -t $D; cd $D
python - <<'P'
p='web-twin/app.js'; s=open(p).read(); a='  function takeAsStop(was) {\n'; assert s.count(a)==1
open(p,'w').write(s.replace(a,a+'    console.log("TAKEN_AS_STOP");\n'))
P
cat >> tests/conftest.py <<'P'


import os as _os
from playwright.sync_api import Browser as _B
_real = _B.new_context
def _spied(self, *a, **k):
    ctx = _real(self, *a, **k)
    def said(m):
        if m.text == "TAKEN_AS_STOP":
            open(_os.environ["SPY_OUT"], "a").write(_os.environ.get("PYTEST_CURRENT_TEST", "?") + "\n")
    ctx.on("console", said)
    return ctx
_B.new_context = _spied
P
: > $D.spy; SPY_OUT=$D.spy timeout 5400 python -m pytest -n 4 --dist worksteal -vv --tb=short -p no:cacheprovider "$@" > $D.txt 2>&1; echo "exit $?" >> $D.txt
