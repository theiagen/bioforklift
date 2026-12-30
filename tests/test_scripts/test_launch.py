import argparse
import json
import pandas as pd
import pytest
from unittest.mock import Mock, patch
from bioforklift.main import run
from bioforklift.scripts.configure import CLIConfig
from bioforklift.scripts.launch import launch, launch_args, launch_job
from bioforklift.terra import TerraServerError

MODULE = "bioforklift.scripts.launch"


@pytest.fixture
def config(tmp_path):
    return CLIConfig(
        {"workspace": "ws", "project": "proj"}, config_path=str(tmp_path / "none.cfg")
    )


@pytest.fixture
def run_launch(tmp_path, monkeypatch, config):
    """Launch three jobs with mocked Terra calls"""
    monkeypatch.chdir(tmp_path)
    job = {"table": "sample", "input_json": {}, "output_json": {}}
    jobs = {
        "wf1": {"null": {**job, "workflow_name": "wf1"}},
        "wf2": {
            "existing": {**job, "workflow_name": "wf2"},
            "new": {**job, "workflow_name": "wf2"},
        },
    }
    (tmp_path / "jobs.json").write_text(json.dumps(jobs))

    def _run(submissions):
        args = launch_args(argparse.ArgumentParser()).parse_args(["-j", "jobs.json"])
        args.sleep = 0
        with patch(f"{MODULE}.Terra"), patch(f"{MODULE}.prepare_entity_set"), patch(
            f"{MODULE}.check_entity_exists",
            side_effect=lambda terra, name, table: name == "existing",
        ), patch(f"{MODULE}.launch_job", side_effect=submissions):
            return launch(args, config)

    return _run


def read_log(tmp_path):
    (log,) = tmp_path.glob("ws_*_submission_log.tsv")
    return pd.read_csv(log, sep="\t", dtype=str)


def test_log_records_created_sets(run_launch, tmp_path, capsys):
    run_launch([("url1", "sub1"), ("url2", "sub2"), ("url3", "sub3")])
    log = read_log(tmp_path)

    assert log["submission_id"].tolist() == ["sub1", "sub2", "sub3"]
    assert set(log["workspace"]) == {"ws"} and set(log["project"]) == {"proj"}
    unnamed, renamed, new = log["entity_name"]
    assert unnamed.startswith("sample_set_")
    assert renamed.startswith("existing_")
    assert new == "new"
    assert f"[{renamed}](url2)" in capsys.readouterr().out


def test_failed_launch_does_not_block_others(run_launch, tmp_path, caplog):
    failed = run_launch([("url1", "sub1"), KeyError("Invalid I/O"), ("url3", "sub3")])

    assert failed == ["wf2 (existing): KeyError: 'Invalid I/O'"]
    assert read_log(tmp_path)["submission_id"].tolist() == ["sub1", "sub3"]
    errors = [rec.getMessage() for rec in caplog.records if rec.levelname == "ERROR"]
    assert errors == [
        "Failed to launch wf2 (existing): KeyError: 'Invalid I/O'",
        "1 of 3 launches failed:\n\twf2 (existing): KeyError: 'Invalid I/O'",
    ]


def test_all_launches_fail(run_launch, tmp_path, capsys):
    assert len(run_launch([TerraServerError("down")] * 3)) == 3
    assert not list(tmp_path.glob("*_submission_log.tsv"))
    assert "Markdown checklist" not in capsys.readouterr().out


@pytest.mark.parametrize("failed,exits", [([], False), (["wf (set): down"], True)])
def test_exit_status(monkeypatch, failed, exits):
    monkeypatch.setattr("sys.argv", ["bioforklift", "launch", "-j", "jobs.json"])
    with patch("bioforklift.main.launch", return_value=failed):
        if exits:
            with pytest.raises(SystemExit) as error:
                run()
            assert error.value.code == 1
        else:
            run()


def test_failed_status_check_does_not_lose_submission(config):
    terra = Mock()
    terra.submissions.submit_workflow.return_value = {"submissionId": "sub1"}
    terra.submissions.get_submission_status.side_effect = TerraServerError("down")
    job = {
        "workflow_name": "wf",
        "table": "sample",
        "input_json": {},
        "output_json": {},
        "branch": "main",
    }
    with patch(f"{MODULE}.prepare_method_config"), patch(
        f"{MODULE}.validate_method_config"
    ), patch(f"{MODULE}.prepare_workflow_config"):
        url, submission_id = launch_job("set", job, terra, config)
    assert submission_id == "sub1" and url.endswith("/sub1")
