import pytest
from datetime import datetime
from unittest.mock import Mock, create_autospec
import requests
from bioforklift.terra import TerraSubmissions
from bioforklift.terra import WorkflowConfig, WorkflowMetadata, SubmissionInfo
from bioforklift.terra import TerraServerError


@pytest.fixture
def mock_response():
    """Create a mock response with json method"""
    response = Mock(spec=requests.Response)
    response.ok = True
    return response


@pytest.fixture
def mock_terra_client():
    client = Mock()
    return client


@pytest.fixture
def workflow_ops(mock_terra_client):
    return TerraSubmissions(mock_terra_client)


class TestWorkflowSubmission:
    def test_submit_workflow(self, workflow_ops, mock_terra_client, mock_response):
        """Test basic workflow submission"""
        config = WorkflowConfig(
            methodConfigurationNamespace="broad",
            methodConfigurationName="processing",
            entityType="sample",
            entityName="test_set",
            expression="this.samples",
        )

        # Mock successful submission
        expected_response = {"submissionId": "123"}
        mock_response.json.return_value = expected_response
        mock_terra_client.post.return_value = mock_response

        result = workflow_ops.submit_workflow(config)

        # Verify correct endpoint and data
        mock_terra_client.post.assert_called_once()
        args = mock_terra_client.post.call_args
        assert args[0][0] == "submissions"

        # Verify response
        assert result == expected_response


class TestSubmissionStatus:
    def test_get_submission_status(
        self, workflow_ops, mock_terra_client, mock_response
    ):
        """Test getting submission status"""
        response_data = {"submissionId": "123", "status": "Done", "workflows": []}
        mock_response.json.return_value = response_data
        mock_terra_client.get.return_value = mock_response

        result = workflow_ops.get_submission_status("123", use_destination=False)

        mock_terra_client.get.assert_called_once_with(
            "submissions/123", use_destination=False
        )
        assert result["status"] == "Done"


class TestGetAllSubmissions:
    def test_get_all_submissions(self, workflow_ops, mock_terra_client, mock_response):
        """Test getting all submissions"""
        response_data = [
            {
                "submissionId": "123",
                "status": "Done",
                "submissionDate": "2024-02-18T10:00:00Z",
                "submissionEntity": {"entityName": "test_set"},
            },
            {
                "submissionId": "124",
                "status": "Running",
                "submissionDate": "2024-02-18T11:00:00Z",
                "submissionEntity": {"entityName": "test_set_2"},
            },
        ]
        mock_response.json.return_value = response_data
        mock_terra_client.get.return_value = mock_response

        submissions = workflow_ops.get_all_submissions()

        mock_terra_client.get.assert_called_once_with("submissions")
        assert len(submissions) == 2
        assert all(isinstance(sub, SubmissionInfo) for sub in submissions)
        assert submissions[0].submission_id == "123"
        assert submissions[1].status == "Running"

    def test_get_all_submissions_skip_aborted(
        self, workflow_ops, mock_terra_client, mock_response
    ):
        """Test skipping aborted submissions"""
        response_data = [
            {
                "submissionId": "123",
                "status": "Done",
                "submissionDate": "2024-02-18T10:00:00Z",
                "submissionEntity": {"entityName": "test_set"},
            },
            {
                "submissionId": "124",
                "status": "Aborted",
                "submissionDate": "2024-02-18T11:00:00Z",
                "submissionEntity": {"entityName": "test_set_2"},
            },
        ]
        mock_response.json.return_value = response_data
        mock_terra_client.get.return_value = mock_response

        submissions = workflow_ops.get_all_submissions(skip_aborted=True)

        assert len(submissions) == 1
        assert submissions[0].submission_id == "123"


def _workflow(name, status="Succeeded"):
    return {
        "workflowId": f"wf-{name}",
        "status": status,
        "workflowEntity": {"entityType": "sample", "entityName": name},
    }


class TestSubmissionOutputs:
    # TODO: replace the mocked outputs responses with a captured response once Terra is restored
    @pytest.fixture
    def mock_submission(self, mock_terra_client):
        """Mock the submission and per-workflow outputs endpoints"""

        def _mock(workflows, tasks):
            mock_terra_client.get.return_value.json.return_value = {
                "submissionId": "123",
                "workflows": workflows,
            }

            def outputs(method, endpoint, **kwargs):
                response = Mock()
                response.json.return_value = {"tasks": tasks[endpoint.split("/")[3]]}
                return response

            mock_terra_client._http_request.side_effect = outputs

        return _mock

    def test_get_workflow_outputs(self, workflow_ops, mock_terra_client):
        mock_terra_client._http_request.return_value.json.return_value = {
            "workflowId": "wf",
            "tasks": {
                "my_wf": {"outputs": {"my_wf.assembly": "gs://b/a.fa"}},
                "my_wf.quast": {"logs": [{"stdout": "gs://b/stdout"}]},
            },
        }
        assert workflow_ops.get_workflow_outputs("123", "wf") == {
            "assembly": "gs://b/a.fa"
        }
        args = mock_terra_client._http_request.call_args
        assert args[0] == ("GET", "submissions/123/workflows/wf/outputs")

    @pytest.mark.parametrize("response", [{}, [], {"tasks": None}])
    def test_unexpected_outputs_response(
        self, workflow_ops, mock_terra_client, response
    ):
        mock_terra_client._http_request.return_value.json.return_value = response
        with pytest.raises(ValueError, match="Unexpected outputs response"):
            workflow_ops.get_workflow_outputs("123", "wf")

    def test_compiles_table(self, workflow_ops, mock_submission, mock_terra_client):
        mock_submission(
            [_workflow("s1"), _workflow("s2"), _workflow("s3", "Failed")],
            {
                "wf-s1": {"w": {"outputs": {"w.n": 5, "w.ok": True, "w.taxon": "A"}}},
                "wf-s2": {
                    "w": {
                        "outputs": {
                            "w.plain": ["a", "b"],
                            "w.typed": {"itemsType": "AttributeValue", "items": [1]},
                            "w.taxon": None,
                        }
                    }
                },
            },
        )
        df = workflow_ops.get_submission_outputs("123")

        assert df.columns.tolist() == [
            "entity:sample_id", "n", "ok", "plain", "taxon", "typed",
        ]
        rows = df.astype(object).where(df.notna(), None).values.tolist()
        assert rows == [
            ["s1", "5", "true", None, "A", None],
            ["s2", None, None, '["a", "b"]', None, "[1]"],
            ["s3", None, None, None, None, None],
        ]
        # outputs are not requested for the failed workflow
        assert mock_terra_client._http_request.call_count == 2

    @pytest.mark.parametrize(
        "workflows,message",
        [
            ([], "No workflows found"),
            ([{"workflowId": "wf", "status": "Succeeded"}], "not launched on a Terra"),
            ([_workflow("s1", "Failed")], "No succeeded workflows"),
        ],
    )
    def test_untabulatable_submission(
        self, workflow_ops, mock_submission, workflows, message
    ):
        mock_submission(workflows, {})
        with pytest.raises(ValueError, match=message):
            workflow_ops.get_submission_outputs("123")

    def test_no_outputs_found(self, workflow_ops, mock_submission):
        mock_submission([_workflow("s1")], {"wf-s1": {"w.task": {"logs": []}}})
        with pytest.raises(ValueError, match="No outputs found"):
            workflow_ops.get_submission_outputs("123")

    def test_outputs_error_is_not_swallowed(
        self, workflow_ops, mock_submission, mock_terra_client
    ):
        mock_submission([_workflow("s1")], {})
        mock_terra_client._http_request.side_effect = TerraServerError(
            "down", status_code=502
        )
        with pytest.raises(TerraServerError):
            workflow_ops.get_submission_outputs("123")
