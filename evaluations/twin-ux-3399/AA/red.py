"""Writes tests/test_ui_tmp_red_3399.py into the worktree named: the test as it was before the mend, with the order forced."""
import sys
w=sys.argv[1]
s=open(w+"/tests/test_ui_twin_status_3399.py").read()
i=s.index("def test_a_running_search_and_a_failed_stop"); j=s.index("\ndef ",i+5)
b=s[i:j].rstrip()+"\n"
h="    page = home(own_stack)\n"
b=b.replace("plain_words(","plain_words_red(").replace(h,h+'''    page.on("request", lambda r: print("SENT", r.method, r.url.split("/", 3)[3])
            if r.method == "POST" and r.url.endswith(("/stop", "/mission/start")) else None)
''')
t='''    expect(page.locator(START)).to_be_enabled(timeout=10000)
    page.click(START)
    expect(page.locator(START)).to_have_text("Start", timeout=15000)
'''
assert b.count(t)==1
b=b.replace(t,'''    expect(page.locator(START)).to_have_text("Start", timeout=15000)      # the forced order
    print("FORCED: the button says Start before the second tap")
    expect(page.locator(START)).to_be_enabled(timeout=10000)
    page.click(START)
    expect(page.locator(START)).not_to_have_text("Start", timeout=10000)  # the look is a late one
    expect(page.locator(START)).to_have_text("Start", timeout=15000)
''')
# only fixtures and constants, no other test
k=s.index("\ndef test_")
import re
pre=s[:i]
# drop other tests from the head
parts=re.split(r"(?m)^(?=@pytest\.mark|def |@pytest\.fixture|@contextlib|[A-Z_]+ = )",pre)
keep=[]; skipdeco=False
for p in parts:
    if p.startswith("def test_") or p.startswith("@pytest.mark"): continue
    keep.append(p)
open(w+"/tests/test_ui_tmp_red_3399.py","w").write("".join(keep)+b)
