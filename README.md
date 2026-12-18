# eu-electricity-forecast

The 'eu-electricity-forecast' project was generated using the Databricks
default-python template and renamed for an ENTSO-E electricity forecasting pipeline.
The source code currently contains the starter taxi examples.

See the [step-by-step implementation plan](docs/implementation-plan.md) for the
proposed ingestion, streaming features, global model, monitoring, and automated
retraining workflow. The first modeling decision is the price product and forecast
cutoff: day-ahead prices are generally already known one hour before delivery.

The ENTSO-E survey and ingestion commands, setup notes, and token configuration
are documented in [docs/entsoe-ingestion.md](docs/entsoe-ingestion.md).

* `src/`: Python source code for this project.
  * `src/eu_electricity_forecast/`: Shared Python code that can be used by jobs and pipelines.
* `resources/`:  Resource configurations (jobs, pipelines, etc.)
* `tests/`: Unit tests for the shared Python code.
* `fixtures/`: Fixtures for data sets (primarily used for testing).


## Getting started

Choose how you want to work on this project:

(a) Directly in your Databricks workspace, see
    https://docs.databricks.com/dev-tools/bundles/workspace.

(b) Locally with an IDE like Cursor or VS Code, see
    https://docs.databricks.com/dev-tools/vscode-ext.html.

(c) With command line tools, see https://docs.databricks.com/dev-tools/cli/databricks-cli.html

If you're developing with an IDE, dependencies for this project should be installed using uv:

*  Make sure you have the UV package manager installed.
   It's an alternative to tools like pip: https://docs.astral.sh/uv/getting-started/installation/.
*  Run `make install` to install the project and its development and documentation dependencies.


# Using this project using the CLI

The Databricks workspace and IDE extensions provide a graphical interface for working
with this project. It's also possible to interact with it directly using the CLI:

1. Authenticate to your Databricks workspace, if you have not done so already:
    ```
    $ databricks configure
    ```

2. To deploy a development copy of this project, type:
    ```
    $ databricks bundle deploy --target dev
    ```
    (Note that "dev" is the default target, so the `--target` parameter
    is optional here.)

    This deploys everything that's defined for this project.
    For example, the default template would deploy a pipeline called
    `[dev yourname] eu_electricity_forecast_etl` to your workspace.
    You can find that resource by opening your workpace and clicking on **Jobs & Pipelines**.

3. Similarly, to deploy a production copy, type:
   ```
   $ databricks bundle deploy --target prod
   ```
   Note the default template has a includes a job that runs the pipeline every day
   (defined in resources/eu_electricity_forecast.job.yml). The schedule
   is paused when deploying in development mode (see
   https://docs.databricks.com/dev-tools/bundles/deployment-modes.html).

4. To run a job or pipeline, use the "run" command:
   ```
   $ databricks bundle run
   ```

5. To run the local quality commands, use:
   ```
   $ make test
   $ make black
   $ make lint
   ```

## Documentation

The MkDocs site contains the project overview, architecture, ENTSO-E ingestion
guide, implementation roadmap, and generated Python API reference.

~~~sh
make docs
make docs-build
~~~

See [docs/index.md](docs/index.md) for the documentation home page.
