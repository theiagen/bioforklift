import argparse
import pandas as pd
import pytest
from unittest.mock import patch
from bioforklift.scripts.configure import CLIConfig
from bioforklift.scripts.download import (
    download,
    download_args,
    file_download_mngr,
    _collect_gcs_uris,
)

ID_COL = "entity:sample_id"


@pytest.fixture
def config(tmp_path):
    return CLIConfig(
        {"workspace": "ws", "project": "proj"}, config_path=str(tmp_path / "none.cfg")
    )


@pytest.fixture
def mock_terra():
    with patch("bioforklift.scripts.download.Terra") as terra:
        yield terra.return_value


def parse(*args):
    return download_args(argparse.ArgumentParser()).parse_args(args)


@pytest.fixture
def outputs_df():
    return pd.DataFrame(
        {
            ID_COL: ["s1", "s2"],
            "assembly": ["gs://bucket/s1.fa", None],
            "length": ["100", None],
        },
        dtype=object,
    )


class TestDownloadSubmission:
    def test_writes_tsv(self, mock_terra, config, outputs_df, tmp_path):
        mock_terra.submissions.get_submission_outputs.return_value = outputs_df
        download(parse("-id", "sub1", "-o", str(tmp_path)), config)

        mock_terra.submissions.get_submission_outputs.assert_called_once_with("sub1")
        mock_terra.entities.list_entity_types.assert_not_called()
        assert (tmp_path / "sub1.tsv").read_text() == (
            f"{ID_COL}\tassembly\tlength\ns1\tgs://bucket/s1.fa\t100\ns2\t\t\n"
        )

    def test_sample_and_column_selection(
        self, mock_terra, config, outputs_df, tmp_path
    ):
        mock_terra.submissions.get_submission_outputs.return_value = outputs_df
        args = parse("-id", "sub1", "-s", "s1", "-c", "length", "-o", str(tmp_path))
        download(args, config)
        assert (tmp_path / "sub1.tsv").read_text() == f"{ID_COL}\tlength\ns1\t100\n"

    def test_collect_files(self, outputs_df):
        outputs_df["all_empty"] = None
        assert _collect_gcs_uris(outputs_df) == {"assembly": {"bucket": ["s1.fa"]}}


class TestFileDownload:
    def test_shared_file_names_are_not_overwritten(self, tmp_path):
        df = pd.DataFrame(
            {
                ID_COL: ["s1", "s2", "s3", "s4"],
                "shared": ["gs://b/1/qc.tsv", "gs://b/2/qc.tsv", "gs://c/3/qc.tsv", None],
                "unique": ["gs://b/s1.fa", "gs://b/s2.fa", "gs://b/ref.fa", "gs://b/ref.fa"],
            },
            dtype=object,
        )
        with patch("bioforklift.scripts.download.storage"), patch(
            "bioforklift.scripts.download.transfer_manager"
        ) as manager:
            manager.download_many.return_value = []
            file_download_mngr(df, tmp_path)

        paths = [
            path
            for call in manager.download_many.call_args_list
            for _, path in call.args[0]
        ]
        assert sorted(paths) == sorted(
            str(tmp_path / name)
            for name in (
                "shared/s1_qc.tsv",
                "shared/s2_qc.tsv",
                "shared/s3_qc.tsv",
                "unique/s1.fa",
                "unique/s2.fa",
                "unique/ref.fa",
            )
        )


class TestDownloadTable:
    def test_table_download_unchanged(self, mock_terra, config, outputs_df, tmp_path):
        mock_terra.entities.list_entity_types.return_value = ["sample", "sample_set"]
        mock_terra.entities.download_table.return_value = outputs_df
        download(parse("sam*", "-o", str(tmp_path)), config)

        mock_terra.entities.download_table.assert_called_once_with("sample")
        mock_terra.submissions.get_submission_outputs.assert_not_called()
        assert (tmp_path / "sample.tsv").is_file()


@pytest.mark.parametrize(
    "args,message",
    [([], "are required"), (["sample", "-id", "sub1"], "mutually exclusive")],
)
def test_requires_table_or_submission(mock_terra, config, args, message):
    with pytest.raises(ValueError, match=message):
        download(parse(*args), config)
