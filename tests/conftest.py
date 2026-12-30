import os
import tempfile

os.environ["BANQUISE_CACHE"] = tempfile.mkdtemp(prefix="banquise-test-")
