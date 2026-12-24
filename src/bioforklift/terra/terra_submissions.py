import json
import pandas as pd
from typing import Dict, Any, List, Optional
from datetime import datetime
from .models import WorkflowConfig, WorkflowMetadata, SubmissionInfo
from .client import TerraClient
from bioforklift.forklift_logging import setup_logger

logger = setup_logger("terra_submissions.py")


class TerraSubmissions:
    """Class meant to handle Terra workflow/submissions"""

    def __init__(self, client: TerraClient):
        self.client = client

    def submit_workflow(
        self,
        config: WorkflowConfig,
        use_destination: bool = True,
    ) -> Dict[str, Any]:
        """
        Submit a workflow for execution

        Args:
            config: WorkflowConfig containing all workflow configuration
            use_destination: Whether to use destination workspace (True) or source workspace

        Returns:
            Dict containing submission response
        """

        logger.info(f"Submitting workflow with config:")
        for key, value in config.model_dump().items():
            logger.info(f"{key}: {value}")

        return self.client.post(
            "submissions",
            data=config.model_dump(exclude_none=True),
            use_destination=use_destination,
        ).json()

    def get_submission_status(
        self,
        submission_id: str,
        use_destination: bool = True,
    ) -> Dict[str, Any]:
        """
        Get status of a workflow submission

        Args:
            submission_id: ID of the submission to check
            use_destination: Whether to use destination workspace (True) or source workspace
        """
        logger.info(f"Fetching status for submission ID: {submission_id}")
        return self.client.get(
            f"submissions/{submission_id}", use_destination=use_destination
        ).json()

    def get_all_submissions(
        self,
        skip_aborted: bool = True,
        use_destination: bool = True,
    ) -> List[SubmissionInfo]:
        """
        Get all submissions from workspace

        Args:
            skip_aborted: Whether to skip aborted submissions
            use_destination: Whether to use destination workspace (True) or source workspace (False)

        Returns:
            List of submission information
        """
        logger.info("Fetching all submissions")
        response = self.client.get("submissions").json()
        submissions = []

        for submission in response:
            # Skip aborted submissions if requested
            if skip_aborted and submission.get("status") == "Aborted":
                logger.info(
                    f"Skipping aborted submission: {submission['submissionId']}"
                )
                continue

            if (
                "submissionEntity" in submission
                and "entityName" in submission["submissionEntity"]
            ):
                submissions.append(
                    SubmissionInfo(
                        submission_id=submission["submissionId"],
                        entity_name=submission["submissionEntity"]["entityName"],
                        submission_date=datetime.fromisoformat(
                            submission["submissionDate"].rstrip("Z")
                        ),
                        status=submission.get("status"),
                    )
                )
        logger.info(f"Fetched {len(submissions)} submissions")
        return submissions

    def get_workflows_by_submission(
        self,
        submission_id: str,
        skip_aborted: bool = True,
        use_destination: bool = False,
    ) -> List[WorkflowMetadata]:
        """
        Get all workflows for a submission

        Args:
            submission_id: ID of the submission
            skip_aborted: Whether to skip aborted workflows
            use_destination: Whether to use destination workspace (True) or source workspace (False)

        Returns:
            List of workflow metadata
        """
        logger.info(f"Fetching workflows for submission ID: {submission_id}")
        response = self.client.get(
            f"submissions/{submission_id}", use_destination=use_destination
        ).json()
        logger.info(f"Workflows within {submission_id} fetched.")
        workflows = []
        submission_entity = response.get("submissionEntity", {})
        submission_date = datetime.fromisoformat(response["submissionDate"].rstrip("Z"))

        for workflow in response.get("workflows", []):
            if "workflowId" not in workflow:
                logger.info(
                    f"Skipping workflow with missing workflowId in submission {submission_id}"
                )
                continue

            if skip_aborted and workflow.get("status") == "Aborted":
                logger.info(f"Skipping aborted workflow: {workflow['workflowId']}")
                continue

            if (
                "workflowEntity" in workflow
                and "entityName" in workflow["workflowEntity"]
            ):
                workflows.append(
                    WorkflowMetadata(
                        workflow_id=workflow["workflowId"],
                        status=workflow.get("status", "Unknown"),
                        submission_id=submission_id,
                        entity_name=workflow["workflowEntity"]["entityName"],
                        submission_date=submission_date,
                        upload_source=submission_entity.get("entityName"),
                    )
                )
        logger.info(f"Fetched {len(workflows)} workflows")
        return workflows

    def get_workflow_outputs(
        self,
        submission_id: str,
        workflow_id: str,
        use_destination: bool = False,
        timeout: Optional[tuple] = (30, 120),
        max_retries: int = 3,
    ) -> Dict[str, Any]:
        """
        Get the outputs of a single workflow within a submission

        Args:
            submission_id: ID of the submission
            workflow_id: ID of the workflow within the submission
            use_destination: Whether to use destination workspace (True) or source workspace (False)
            timeout: Request timeout as (connect_timeout, read_timeout) in seconds
            max_retries: Maximum number of retries for transient server errors

        Returns:
            Dict mapping output names, without the WDL workflow name prefix, to their values
        """
        logger.info(f"Fetching outputs for workflow ID: {workflow_id}")
        # TODO: Terra was down when this was written, so a successful response from this
        # endpoint has not been observed. Once Terra is restored, check that:
        #   1. the response is structured as
        #      {"workflowId": <ID>, "tasks": {<TASK>: {"outputs": {"<WF>.<OUTPUT>": <VALUE>}}}}
        #   2. the default read timeout is sufficient for workflows with many outputs
        response = self.client._http_request(
            "GET",
            f"submissions/{submission_id}/workflows/{workflow_id}/outputs",
            use_destination=use_destination,
            timeout=timeout,
            max_retries=max_retries,
        ).json()

        if not isinstance(response, dict) or not isinstance(
            response.get("tasks"), dict
        ):
            raise ValueError(
                f"Unexpected outputs response for workflow {workflow_id}: 'tasks' not found"
            )

        outputs = {}
        for task in response["tasks"].values():
            # tasks that only report logs do not have outputs
            for name, value in (task.get("outputs") or {}).items():
                # <WF>.<OUTPUT> -> <OUTPUT>, which is the default Terra column name
                outputs[name.split(".", 1)[-1]] = value
        return outputs

    @staticmethod
    def _format_output(value: Any) -> Optional[str]:
        """Format an output value as a string, akin to cells in a downloaded Terra table"""
        if value is None or isinstance(value, str):
            return value
        # TODO: check how arrays are returned once Terra is restored. Entity attributes wrap
        # arrays as {"itemsType": <TYPE>, "items": [...]}, so both forms are accepted here
        if isinstance(value, dict) and "itemsType" in value and "items" in value:
            value = value["items"]
        return json.dumps(value)

    def get_submission_outputs(
        self,
        submission_id: str,
        use_destination: bool = False,
    ) -> pd.DataFrame:
        """
        Compile the outputs of all workflows in a submission into a table

        Workflows that did not succeed are retained as rows without outputs.

        Args:
            submission_id: ID of the submission
            use_destination: Whether to use destination workspace (True) or source workspace (False)

        Returns:
            DataFrame with one row per entity (sample) and one column per output. The first
            column is the entity ID, named as in Terra tables ("entity:<TABLE>_id")
        """
        submission = self.get_submission_status(
            submission_id, use_destination=use_destination
        )
        workflows = submission.get("workflows", [])
        if not workflows:
            raise ValueError(f"No workflows found in submission {submission_id}")
        if any("workflowEntity" not in workflow for workflow in workflows):
            raise ValueError(
                f"Submission {submission_id} was not launched on a Terra table, so its outputs cannot be tabulated by sample"
            )
        if not any(workflow.get("status") == "Succeeded" for workflow in workflows):
            raise ValueError(f"No succeeded workflows in submission {submission_id}")

        # all workflows in a submission are launched on the same root entity type
        id_column = f"entity:{workflows[0]['workflowEntity']['entityType']}_id"
        rows = []
        for workflow in workflows:
            entity_name = workflow["workflowEntity"]["entityName"]
            row = {id_column: entity_name}
            if workflow.get("status") == "Succeeded":
                outputs = self.get_workflow_outputs(
                    submission_id,
                    workflow["workflowId"],
                    use_destination=use_destination,
                )
                row.update(
                    {name: self._format_output(val) for name, val in outputs.items()}
                )
            else:
                logger.warning(
                    f"No outputs compiled for '{entity_name}': workflow status is '{workflow.get('status')}'"
                )
            rows.append(row)

        # sort outputs because their order can differ between workflows
        output_columns = sorted({col for row in rows for col in row} - {id_column})
        if not output_columns:
            raise ValueError(f"No outputs found for submission {submission_id}")
        logger.info(
            f"Compiled {len(output_columns)} outputs for {len(rows)} entities from submission {submission_id}"
        )
        return pd.DataFrame(rows, columns=[id_column] + output_columns, dtype=object)

    def get_workflows_by_entity(
        self,
        entity_names: List[str],
        skip_aborted: bool = True,
        use_destination: bool = False,
    ) -> Dict[str, WorkflowMetadata]:
        """
        Get workflow metadata for specific entities

        Args:
            entity_names: List of entity names to look up
            skip_aborted: Whether to skip aborted workflows
            use_destination: Whether to use destination workspace (True) or source workspace (False)

        Returns:
            Dict mapping entity names to their workflow metadata
        """
        submissions = self.get_all_submissions(
            skip_aborted=skip_aborted, use_destination=use_destination
        )
        workflow_dict = {}

        for submission in submissions:
            workflows = self.get_workflows_by_submission(
                submission.submission_id, skip_aborted=skip_aborted
            )

            for workflow in workflows:
                if workflow.entity_name in entity_names:
                    workflow_dict[workflow.entity_name] = workflow

        return workflow_dict
