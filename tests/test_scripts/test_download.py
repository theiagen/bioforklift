import argparse
import pandas as pd
import pytest
from pathlib import Path
from unittest.mock import patch
from bioforklift.scripts.configure import CLIConfig
from bioforklift.scripts.launch import generate_submission_log
from bioforklift.scripts.download import (
    download,
    download_args,
    file_download_mngr,
    parse_submission_logs,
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
        terra.return_value.constructor = terra
        yield terra.return_value


def written(output_dir):
    """Relative paths of the files written to an output directory"""
    return sorted(
        path.relative_to(output_dir).as_posix()
        for path in output_dir.rglob("*")
        if path.is_file()
    )


def clients_used(mock_terra):
    """(workspace, project) of each Terra client initialized"""
    return [
        (call.kwargs["source_workspace"], call.kwargs["source_project"])
        for call in mock_terra.constructor.call_args_list
    ]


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


class TestDownloadSubmissionLog:
    @pytest.fixture
    def log(self, tmp_path, monkeypatch):
        """Submission log written by bioforklift launch"""
        monkeypatch.chdir(tmp_path)
        generate_submission_log(
            {
                "wf1": [("set1", "url", "sub1"), ("set2", "url", "sub2")],
                "wf2": [("set3", "url", "sub3")],
            },
            "log_ws",
            "log_proj",
            "log_ws_20260101_000000_submission_log.tsv",
        )
        return str(tmp_path / "log_ws_20260101_000000_submission_log.tsv")

    def test_downloads_each_submission(
        self, mock_terra, config, outputs_df, log, tmp_path
    ):
        mock_terra.submissions.get_submission_outputs.return_value = outputs_df
        out = tmp_path / "out"
        download(parse("-sl", log, "-o", str(out)), config)
        assert written(out) == [
            "log_ws_20260101_000000/wf1/set1_sub1.tsv",
            "log_ws_20260101_000000/wf1/set2_sub2.tsv",
            "log_ws_20260101_000000/wf2/set3_sub3.tsv",
        ]
        # the workspace is taken from the log rather than the configuration
        assert clients_used(mock_terra) == [("log_ws", "log_proj")]
        mock_terra.entities.list_entity_types.assert_not_called()

    def test_unusable_submission_does_not_block_others(
        self, mock_terra, config, outputs_df, log, tmp_path
    ):
        mock_terra.submissions.get_submission_outputs.side_effect = [
            ValueError("No succeeded workflows"), outputs_df, outputs_df,
        ]
        out = tmp_path / "out"
        with pytest.raises(ValueError, match="1 of 3 submissions .*: sub1$"):
            download(parse("-sl", log, "-o", str(out)), config)
        assert [Path(path).name for path in written(out)] == [
            "set2_sub2.tsv", "set3_sub3.tsv",
        ]

    def test_repeated_ids_are_parsed_once(self, log):
        submissions = parse_submission_logs([log, log])
        assert list(submissions) == ["sub1", "sub2", "sub3"]
        assert submissions["sub1"] == {
            "workspace": "log_ws",
            "project": "log_proj",
            "output": "log_ws_20260101_000000/wf1/set1_sub1",
        }

    def test_output_names_are_safe(self, tmp_path):
        path = tmp_path / "log.tsv"
        path.write_text(
            "workflow_name\tentity_name\tsubmission_id\n"
            "../my wf/v1\t\t0123456789\n"
            "..\ta/b\tabcdefghij\n"
        )
        submissions = parse_submission_logs([str(path)])
        assert [submission["output"] for submission in submissions.values()] == [
            "log/_my_wf_v1/01234567", "log/a_b_abcdefgh",
        ]

    def test_files_are_beside_the_table(
        self, mock_terra, config, outputs_df, log, tmp_path
    ):
        mock_terra.submissions.get_submission_outputs.return_value = outputs_df
        with patch("bioforklift.scripts.download.file_download_mngr") as manager:
            download(parse("-sl", log, "-F"), config)
        assert [call.args[1] for call in manager.call_args_list] == [
            tmp_path / "log_ws_20260101_000000" / name
            for name in ("wf1/set1_sub1", "wf1/set2_sub2", "wf2/set3_sub3")
        ]

    def test_command_line_workspace_overrides_log(
        self, mock_terra, config, outputs_df, log, tmp_path
    ):
        mock_terra.submissions.get_submission_outputs.return_value = outputs_df
        args = parse("-sl", log, "-ws", "cli_ws", "-p", "cli_proj", "-o", str(tmp_path))
        download(args, config)
        assert clients_used(mock_terra) == [("cli_ws", "cli_proj")]

    def test_multiple_workspaces(
        self, mock_terra, config, outputs_df, log, tmp_path
    ):
        # logs without workspace and project columns use the configuration
        old_log = tmp_path / "old_log.tsv"
        old_log.write_text("workflow_name\tentity_name\tsubmission_id\nwf\t\tsub4\n")
        mock_terra.submissions.get_submission_outputs.return_value = outputs_df
        download(parse("-sl", log, str(old_log), "-o", str(tmp_path)), config)
        assert clients_used(mock_terra) == [("log_ws", "log_proj"), ("ws", "proj")]

    @pytest.mark.parametrize(
        "content,message",
        [
            ("workflow_name\nwf1\n", "No 'submission_id' column"),
            ("workflow_name\tsubmission_id\nwf1\t\n", "No submission IDs found"),
        ],
    )
    def test_malformed_log(self, tmp_path, content, message):
        path = tmp_path / "log.tsv"
        path.write_text(content)
        with pytest.raises(ValueError, match=message):
            parse_submission_logs([str(path)])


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
    [
        ([], "are required"),
        (["sample", "-id", "sub1"], "mutually exclusive"),
        (["-id", "sub1", "-sl", "log.tsv"], "mutually exclusive"),
    ],
)
def test_requires_table_or_submission(mock_terra, config, args, message):
    with pytest.raises(ValueError, match=message):
        download(parse(*args), config)
