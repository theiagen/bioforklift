# bioforklift Command-Line Interface
The command-line interface comprises several subcommands, each with accessible help menus via `-h/--help`:

1. **configure**: Configure commonly referenced metadata
2. **download**: Download Terra entities
3. **upload**: Upload entities to Terra
4. **launch**: Launch workflow(s)

<br>

## Terra
### Configuration
The `configure` subcommand stores default values for commonly used metadata in a YAML file. These include the workflow repository, branch, project/workspace name, and call_cache/ignore_empty_outputs execution parameters.

Executing the `configure` subcommand write the configuration to `$HOME/.config/bioforklift.cfg`. Command-line arguments executed as part of other subcommands take precedence when they conflict with configuration.

e.g.: Configure a commonly used workspace with call-caching on a dev-branch:

```bash
bioforklift configure \
  -ws <WORKSPACE> \
  -p <PROJECT> \
  -b <BRANCH>
  -cc 
```

<br>

### Downloading and Uploading data
The `download` and `upload` subcommands download and upload Terra data. These subcommands take a space-delimited list of inputs.

e.g. Download a table from Terra with `bioforklift` pre-configured:

```bash
bioforklift download <TABLE_NAME>
```

e.g. Download a table with specific columns, samples, and the GSURI files associated with those columns and samples:
```bash
bioforklift download <TABLE_NAME> \
  -s <SAMPLE1> <SAMPLE2> \
  -c <COL1> <COL2> \
  -F
```

e.g. Compile the outputs of a specific submission, instead of the current contents of a table:
```bash
bioforklift download -id <SUBMISSION_ID>
```

This writes `<SUBMISSION_ID>.tsv` with one row per sample. The first column is the sample ID, named `entity:<TABLE_NAME>_id`, and the remaining columns are the workflow's output names. Samples whose workflow did not succeed are kept as rows without outputs. The filtering, column, and file options above also apply.

e.g. Compile the outputs of every submission in a log written by `bioforklift launch`:
```bash
bioforklift download -sl <WORKSPACE>_<YYYYMMDD_HHMMSS>_submission_log.tsv
```

This writes one TSV per submission to a directory named after the log, separated by workflow. TSVs are named by the launched entity (set) and the first 8 characters of the submission ID:

```
<WORKSPACE>_<YYYYMMDD_HHMMSS>/
├── <WORKFLOW_NAME_1>/
│   ├── <ENTITY_NAME>_<SHORT_ID>.tsv
│   └── <ENTITY_NAME>_<SHORT_ID>/   # files, only with -F
│       └── <COLUMN>/
└── <WORKFLOW_NAME_n>/
    └── ...
```

The directory is created in the current directory, or within `-o` if provided. Downloading the same log again updates the same directory, e.g. once remaining workflows have finished.

Submissions are retrieved from the `workspace` and `project` recorded in the log, unless overridden by `-ws`/`-p`; the configuration is used for logs without these columns. When multiple submissions are requested, those that cannot be compiled, e.g. because no workflows have succeeded, are skipped and reported in an error after the others are downloaded.

When downloading files (`-F`), file names shared by multiple samples in a column are prepended with the sample name, e.g. `<SAMPLE>_quality_summary.tsv`.

e.g. Upload a table from Terra with `bioforklift` pre-configured:
```bash
bioforklift upload \
  <INPUT_TABLE> \
  -t <TERRA_TABLE_NAME> \
  --overwrite # overwrite existing table
```

<br>

### Launching workflows
The `launch` subcommand will execute workflows. 

Command-line arguments take precedence over JSON (`--job_json`) workflow values.

e.g. Launch a workflow with command-line arguments (`-i/-o` are formatted in accord with JSONs downloaded from the Terra workflow):

```bash
bioforklift launch \
  -wf <TERRA_WF_NAME> \
  -t <TERRA_TABLE_NAME> \
  -i <INPUTS_JSON> \
  -o <OUTPUTS_JSON>
```

#### Set workflows

To indicate a set workflow, ensure `-t` contains the suffix "_set".

#### Workflow JSON

A workflow JSON can be provided as input with multiple workflows specified. Redundant execution commands are preferentially chosen based on the following hierarchy: command-line > JSON > bioforklift configuration.

A simple example workflow job JSON (please note workspace, project, branch, and repository are required inputs that can be specified in the backend via `bioforklift configure`):

```json
{
    <LOCAL_WF_NAME_1>: {
        <TERRA_ENTITY_NAME>: { # "null"/""/None will default to `-t` + time 
          "samples": [], # empty list indicates all samples
          "workflow_name": <TERRA_WF_NAME>,
          "table": <TERRA_TABLE>,
          "comment": <EXECUTION_COMMENT>,
          "input_json": <INPUTS_JSON>,
          "output_json": <OUTPUTS_JSON>
      },
    ...
    },
    <LOCAL_WF_NAME_n>: {..}
}
```

e.g. Launch a job from a JSON with `bioforklift` pre-configured:

```bash
bioforklift launch -j <JOB_JSON>
```

#### Submission log

Launching writes `<WORKSPACE>_<YYYYMMDD_HHMMSS>_submission_log.tsv`, named by the launch time, to the current directory with one row per submission and the columns `workflow_name`, `entity_name`, `submission_id`, `workspace`, and `project`. The log is updated after each submission. This log can be supplied to `bioforklift download -sl` to compile the outputs once the workflows finish.

#### Failed launches

A failed launch, e.g. due to invalid inputs, does not prevent the remaining workflows from launching. Failures are logged as errors to the terminal and `bioforklift.log`, summarized once all launches have been attempted, and excluded from the submission log. `bioforklift launch` exits with status 1 if any launch failed.

#### Filtering samples/columns

Workflows can be launched with a subset of sample IDs or samples that meet filtering criteria:

- Sample IDs can be declared as a space-delimited list via `-s`
- String filters can be declared as a space-delimited list via `-f`
- Columns to filter upon can be declared as a space-delimited list via `-fc`
- Perfect string matching can be invoked via `-m`
- Excluding samples, instead of including, can be invoked via `-e`
- A maximum number of rows for each filtering criterium, or for the entire table if no filters are called, can be invoked via `-x`
- Random row extraction can be invoked via `-R`

e.g. Launch a job JSON with only 5 *Shigella* samples

```bash
bioforklift launch -j <JOB_JSON> -f Shigella -fc gambit_predicted_taxon -x 5
```