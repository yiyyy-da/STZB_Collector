"""受控目录验证必须在实际文件操作前完成。"""

from pathlib import Path

import pytest

from stzb.core.errors import AppError
from stzb.core.files import managed_path


def test_managed_path_resolves_relative_file(tmp_path: Path) -> None:
    assert managed_path(tmp_path, "captures/test.pcap") == tmp_path / "captures" / "test.pcap"


@pytest.mark.parametrize("reference", ["../outside.pcap", ".", "test\x00.pcap"])
def test_managed_path_rejects_escape_directory_and_invalid_path(
    tmp_path: Path, reference: str
) -> None:
    with pytest.raises(AppError) as error:
        managed_path(tmp_path, reference)
    assert error.value.status_code == 400
