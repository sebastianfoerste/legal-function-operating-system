"""The README works as the page of the package on PyPI.

PyPI shows the README outside the repository, so a relative link or image there leads
nowhere. The package is installed by its name.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
BLOB = "https://github.com/sebastianfoerste/legal-function-operating-system/blob/main/"
RAW = "https://raw.githubusercontent.com/sebastianfoerste/legal-function-operating-system/main/"


class PyPiReadmeTest(unittest.TestCase):
    def test_every_link_and_image_is_absolute(self) -> None:
        targets = re.findall(r"\]\(([^)\s]+)\)", README)
        self.assertGreater(len(targets), 10)
        self.assertEqual([t for t in targets if not t.startswith("https://")], [])

    def test_the_repository_files_it_links_to_exist(self) -> None:
        for target in re.findall(r"\]\(([^)\s]+)\)", README):
            for base in (BLOB, RAW):
                if target.startswith(base):
                    with self.subTest(target):
                        self.assertTrue((ROOT / target.removeprefix(base).split("#")[0]).is_file())

    def test_it_installs_the_package_by_name(self) -> None:
        self.assertIn("```bash\nuvx legal-function-os\n```", README)
        self.assertNotIn("git+https", README)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('\nname = "legal-function-os"\n', pyproject)
        self.assertIn('\nreadme = "README.md"\n', pyproject)


if __name__ == "__main__":
    unittest.main()
