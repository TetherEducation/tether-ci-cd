# Github Actions CI/CD workflows

This repo contains our CI/CD Github Actions workflows defined in folder [workflows/](.github/workflows/).
It also syncs the workflows via pull requests to all repositories defined in [.github/syncs.yml][2] (using action [GitHub File Sync][1]).

## Usage

Remember that master branch is protected. So you need to either use *dev* branch or create a new branch for PR's. Don't forget to delete any new branches after you merge them. If you use *dev* it will be automatically reset every time something is merged to master.

### Create workflows

Create or modify a yaml file in [workflows/](.github/workflows/). Also update README.md with details about your workflow and remember that this is a public repository.

Push your changes to dev or a separate branch. Once you are done with all your changes. Merge into master.

## Workflows

Descriptions of our current workflows.

### Explorer Cloud Run deployments

Both `deploy-explorer-docker` workflows publish their existing image tags and
deploy the exact linux/amd64 image built for each region. Each deployment
checks the revision's digest, readiness and allocated traffic against the
service's routing policy. A split with 20% on latest keeps 20% on the new
revision. A named rollback with no traffic on latest stops the deployment
before the service update and, for Django, before that region's migrations.
Review the routing policy before retrying. The workflows never reset traffic.

Deployment checks include tag targets even at zero percent traffic.
Django migrations and schema checks must run on the same job generation
and immutable image as the release. Serialize callers sharing a migration job.

Publish this workflow before TetherEducation/core enables `core_buildkit: true`
together with its Dockerfile secret mount. BuildKit receives `GH_PAT` as
`github_token`. This option rejects custom build arguments. Core services
must use GCP settings and mount the external key before migrations. The
workflow sets `SECRET_SOURCE=gcp` on Core migration jobs.

Run `python -m unittest discover -s tests` with Python 3 and PyYAML to test
the deployment steps without connecting to Cloud Run.
