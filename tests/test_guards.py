from ci_doctor.guards import check_patch

GOOD = """--- a/requirements.txt
+++ b/requirements.txt
@@ -1 +1 @@
-werkzeug
+werkzeug<3.0
"""

SKIP = """--- a/tests/test_app.py
+++ b/tests/test_app.py
@@ -1,3 +1,4 @@
+@pytest.mark.skip(reason="broken")
 def test_home():
     assert client.get("/").status_code == 200
"""

DELETE = """--- a/tests/test_app.py
+++ b/tests/test_app.py
@@ -1,3 +0,0 @@
-def test_home():
-    assert client.get("/").status_code == 200
"""

IGNORE_CI = """--- a/.github/workflows/ci.yml
+++ b/.github/workflows/ci.yml
@@ -10,1 +10,2 @@
       - run: pytest
+        continue-on-error: true
"""


def test_real_fix_passes():
    assert check_patch(GOOD).ok


def test_skip_rejected():
    assert not check_patch(SKIP).ok


def test_deleted_test_rejected():
    r = check_patch(DELETE)
    assert not r.ok and any("removes" in x for x in r.reasons)


def test_ignore_ci_rejected():
    assert not check_patch(IGNORE_CI).ok
