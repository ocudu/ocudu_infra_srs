# Fork the Repository

Create your own copy of this repository to customize it for your infrastructure:

```bash
# Clone your forked repository
git clone https://gitlab.com/your_user_or_group/ocudu_infra_srs.git
cd ocudu_infra_srs
```

**Note:** If you also want to fork OCUDU itself, follow the [OCUDU fork setup guide](https://gitlab.com/ocudu/ocudu/-/blob/dev/.gitlab/README.md) or see the [OCUDU documentation](https://ocudu.gitlab.io/ocudu_docs).

## 1. Basic CI/CD Configuration

This repository's CI/CD is configured to access OCUDU from a repository **in the same GitLab instance**. Cross-instance configuration (having `ocudu_infra_srs` in a different GitLab instance than `ocudu`) is not currently supported.

**Default configuration:**

- Expects OCUDU repository at path: `ocudu/ocudu`
- Uses default branch references

**To customize:**

1. Edit [.gitlab-ci.yml](../../.gitlab-ci.yml) and modify the `spec`/`inputs` section to change the default `ocudu_path` and `ocudu_ref`

2. Configure `OCUDU_*` variables as GitLab CI/CD variables:
   - These variables must be accessible from the `ocudu_infra_srs` repository
   - Set them at the **Group level** (recommended for shared access) or in both projects
   - See OCUDU's [CI/CD configuration guide](https://gitlab.com/ocudu/ocudu/-/blob/dev/.gitlab/README.md#21-configure-cicd-variables) for variable details

## 2. Configure the GitLab Project

### GitOps

This repository uses a Terraform/OpenTofu solution to configure the GitLab project itself, including project settings, pipeline schedules, protected branches, approval rules, and more.

**Setup:**

1. Create a CI/CD variable called `GITLAB_TOKEN`:
   - Type: Project Access Token or Personal Access Token
   - Role: `Maintainer`
   - Scopes: `api`, `read_user`, `read_repository`, `write_repository`

2. Modify [.gitlab/main.tf](../../.gitlab/main.tf) according to your needs

3. Commit to main branch (via MR or directly)

For more details, see the [Terraform module documentation](https://gitlab.com/ocudu/ocudu/-/blob/dev/.gitlab/ci-shared/gitlab_settings/README.md).

### Manual

If you don't create the `GITLAB_TOKEN` CI variable, GitOps won't be used and you can manage configuration manually.

Check the scheduled pipelines defined at the end of [.gitlab/main.tf](../../.gitlab/main.tf) to replicate them manually in your project's **Settings → CI/CD → Schedules**.

## 3. E2E Testing Variables

- [Amarisoft ZMQ Configuration](../../e2e/README.md#prerequisites)
- [FTP Server Configuration](../../templates/README.md#ftp-server-configuration)

## 4. Retina CI/CD Configuration

You can fork the repository, update your fork from upstream, and open a merge request without configuring Retina CI/CD variables.

### Option A: Use Prebuilt Retina Images and Packages

Forks use the public OCUDU registries by default. These registries provide the images and packages for Retina versions published by OCUDU.

### Option B: Publish Retina Images and Packages

Set `PUBLISH_RETINA` to a non-empty value such as `1` in **Settings → CI/CD → Variables** on each project that publishes Retina. To disable publishing, remove the variable or clear its value.

| Variable | Purpose | Example |
|----------|---------|---------|
| `RETINA_PROJECT_PATH` | GitLab project path for Retina container images | `your-group/ocudu_infra_srs` |
| `RETINA_PROJECT_ID` | GitLab project ID for the Retina Python package registry | `12345678` |

A push to the project's default branch builds and publishes missing versioned images and Python packages, then updates the image tags. This also works for the first push to a project with an empty registry.

You can also build images from a merge request between branches in your fork. Add the `ci-retina-force` label to publish Python packages and build the containers regardless of which files changed.

Image publishing on protected branches uses the shared builder's signing variables `COSIGN_PRIVATE_KEY_B64`, `COSIGN_PASSWORD`, and `COSIGN_PUBLIC_KEY`.

### Advanced Registry Configuration

Use these overrides for custom setups such as hosting outside GitLab or pulling from a private registry.

| Variable | Purpose | Example |
|----------|---------|---------|
| `RETINA_REGISTRY_URI` | Full container registry path for Retina image pulls and pushes | `registry.example.com/team/project/retina` |
| `OCUDU_REGISTRY_URI` | Registry path for OCUDU builder images. Set this alongside the Retina variables when using a fork of OCUDU. | `registry.gitlab.com/your-group/ocudu` |
| `RETINA_PYPI_INDEX` | Package index for installing Retina packages | `https://packages.example.com/simple` |
| `DOCKER_AUTH_CONFIG` | GitLab Runner credentials for pulling from a private container registry | See the example below. |

To configure private image pulls through the CI/CD variable, use this format for `DOCKER_AUTH_CONFIG`. [GitLab Runner registry authentication](https://docs.gitlab.com/ci/docker/using_docker_images/#access-an-image-from-a-private-container-registry)

```json
{
  "auths": {
    "registry.example.com": {
      "auth": "<base64(username:token)>"
    }
  }
}
```

To generate the base64 encoded auth string:

```bash
echo -n "username:token" | base64
```

For GitLab Container Registry, create a [Deploy Token](https://docs.gitlab.com/ee/user/project/deploy_tokens/) with `read_registry` scope in the source project.

To push images to an external registry, configure `REGISTRY_AUTH_SERVER`, `REGISTRY_AUTH_USERNAME`, and `REGISTRY_AUTH_PASSWORD` with credentials that can write to the registry.

For Python package uploads, configure Twine separately.

| Variable | Value | Example |
|----------|-------|---------|
| `TWINE_USERNAME` | PyPI registry username | `gitlab-ci-token` or custom username |
| `TWINE_PASSWORD` | PyPI registry password/token | `$CI_JOB_TOKEN` or custom token |
| `TWINE_REPO` | PyPI registry URL | `https://gitlab.example.com/api/v4/projects/123/packages/pypi` |
