"""Manual test cases for approval/files.py. Run with: python test_file_access.py

Builds a temporary project folder, so the real project is never touched.
"""

import os
import tempfile

from approval.files import resolve_invoice_file

# A fake project root with a processed/ folder, a PDF inside it, and a
# secret .env file outside processed/.
fake_root = tempfile.mkdtemp()
os.makedirs(os.path.join(fake_root, "processed"))
with open(os.path.join(fake_root, "processed", "doc_01.pdf"), "w") as f:
    f.write("fake pdf")
with open(os.path.join(fake_root, ".env"), "w") as f:
    f.write("SECRET=1")

passed_count = 0
total_count = 0


def show_result(test_number, description, got, expected):
    global passed_count, total_count

    total_count += 1
    line = f"Test {test_number} | {description} | expected: {expected} | got: {got}"
    if got == expected:
        passed_count += 1
        print(line + " | PASS")
    else:
        print(line + " | FAIL")


# Test 1: a normal stored file is found. (realpath, because temp folders on
# some systems are symlinks.)
expected_path = os.path.realpath(os.path.join(fake_root, "processed", "doc_01.pdf"))
show_result(1, "Normal file OK", resolve_invoice_file("processed/doc_01.pdf", fake_root), expected_path)

# Test 2: going up out of the folder is blocked.
show_result(2, "../.env blocked", resolve_invoice_file("../.env", fake_root), None)

# Test 3: an absolute path is blocked.
show_result(3, "/etc/passwd blocked", resolve_invoice_file("/etc/passwd", fake_root), None)

# Test 4: starting inside processed/ and then going up is blocked.
show_result(4, "processed/../.env blocked", resolve_invoice_file("processed/../.env", fake_root), None)

# Test 5: a file that does not exist gives None.
show_result(5, "Missing file gives None", resolve_invoice_file("processed/nope.pdf", fake_root), None)

# Test 6: empty or missing stored_path gives None.
show_result(6, "Empty path gives None", (resolve_invoice_file("", fake_root), resolve_invoice_file(None, fake_root)), (None, None))

# Test 7: the processed folder itself is not a file.
show_result(7, "processed folder itself gives None", resolve_invoice_file("processed", fake_root), None)

# Test 8: a symlink inside processed/ that points outside is blocked.
os.symlink(os.path.join(fake_root, ".env"), os.path.join(fake_root, "processed", "sneaky.pdf"))
show_result(8, "Symlink pointing outside is blocked", resolve_invoice_file("processed/sneaky.pdf", fake_root), None)

print(f"{passed_count} of {total_count} passed")
