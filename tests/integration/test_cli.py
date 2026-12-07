import shutil
from pathlib import Path

from dropship.cli import main

ROOT = Path(__file__).resolve().parents[2]


def _project(tmp_path):
    for d in ("config", "tests/fixtures"):
        shutil.copytree(ROOT / d, tmp_path / d)
    (tmp_path / "data").mkdir()
    shutil.copy(ROOT / "tests/fixtures/sku_master.csv", tmp_path / "data/sku_master.csv")
    return tmp_path


def test_cli_end_to_end_dry_run(tmp_path, capsys):
    root = str(_project(tmp_path))
    assert main(["--root", root, "sku", "validate"]) == 0
    assert main(["--root", root, "run-orders"]) == 0
    out = capsys.readouterr().out
    assert "[ドライラン] 新規3件" in out
    # 販売状況が未登録なので在庫チェックNG → 全件要確認
    assert "要確認 2件" in out
    assert (tmp_path / "data/db/app.dryrun.sqlite3").exists()
    assert not (tmp_path / "data/db/app.sqlite3").exists()  # 本番DBには触れない
    assert main(["--root", root, "review", "list"]) == 0
    out = capsys.readouterr().out
    assert "一度も記録されていません" in out and "対応表にないSKU" in out
    assert main(["--root", root, "audit", "show", "503-0000001-0000001"]) == 0
    assert "fetched" in capsys.readouterr().out


def test_cli_other_jobs(tmp_path, capsys):
    root = str(_project(tmp_path))
    assert main(["--root", root, "health"]) == 1          # まだ一度も動いていない
    assert main(["--root", root, "run-orders"]) == 0
    assert main(["--root", root, "run-tracking"]) == 0
    assert main(["--root", root, "run-inventory"]) == 0
    assert main(["--root", root, "health"]) == 0
    assert main(["--root", root, "alerts"]) == 0
    assert main(["--root", root, "report", "--date", "2027-01-06"]) == 0
    assert main(["--root", root, "maintenance"]) == 0
    out = capsys.readouterr().out
    assert "バックアップ" in out and "受注" in out
