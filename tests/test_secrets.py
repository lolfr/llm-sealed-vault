# SPDX-License-Identifier: AGPL-3.0-or-later
from sealed_vault.secrets import read_secret


def test_file_wins_over_environment(tmp_path):
    (tmp_path / "OWNER_TOKEN").write_text("from-file\n")
    assert read_secret("OWNER_TOKEN", env={"OWNER_TOKEN": "from-env"},
                       secrets_dir=str(tmp_path)) == "from-file"


def test_environment_is_only_a_fallback(tmp_path):
    assert read_secret("OWNER_TOKEN", env={"OWNER_TOKEN": "from-env"},
                       secrets_dir=str(tmp_path)) == "from-env"


def test_missing_everywhere_is_empty(tmp_path):
    assert read_secret("OWNER_TOKEN", env={}, secrets_dir=str(tmp_path)) == ""
