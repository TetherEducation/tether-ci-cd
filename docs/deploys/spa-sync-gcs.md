# SPA Sync to GCS

Reusable GitHub Action that deploys a single-page app (SPA) build to Google Cloud Storage without breaking pages that are open during or after the deploy, and sets correct cache behavior for the HTML shell.

## What it does

1. **Uploads every file** of the build directory (e.g. `dist/`) except the index to `gs://<bucket>/<path>/` and deletes nothing. Until the new index is up, visitors get the old one, which needs the old files.
2. **Uploads the index file** (and optionally a fallback/404 page) with `Cache-Control: no-cache, no-store, must-revalidate` so the HTML is not cached and the app always loads the latest JS/CSS.
3. **Optionally** runs `gcloud compute url-maps invalidate-cdn-cache` for the given URL map and path so CDN edge caches are cleared after deploy.
4. **Removes old files**, but only those that left the build more than `keep_old_files_days` ago, because open pages and cached HTML still ask for them. [How this works](../../.github/actions/spa-sync-gcs/README.md#old-files)

A deploy that fails or is cancelled at any point leaves a working page: the old one before step 2, the new one after it.

## When to use it

Use this action in workflows that deploy a frontend to GCS behind a load balancer (e.g. explorer-web, other Tether SPAs). The job must already be authenticated (e.g. via `google-github-actions/auth` with a service account that has `storage.objects.create` on the target bucket).

## Uso

Add the action as a step after checkout, build, and GCP auth:

```yaml
jobs:
  deploy-spa:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Build SPA
        run: npm ci && npm run build

      - name: Authenticate to Google Cloud
        uses: google-github-actions/auth@v2
        with:
          workload_identity_provider: ${{ secrets.WIF_PROVIDER }}
          service_account: ${{ secrets.WIF_SA }}

      - name: Set up Cloud SDK
        uses: google-github-actions/setup-gcloud@v2

      - name: Sync SPA to GCS
        uses: TetherEducation/tether-ci-cd/.github/actions/spa-sync-gcs@staging
        with:
          bucket: my-bucket
          path_prefix: dnk
          source_dir: dist/
          url_map: my-url-map
          project: my-gcp-project
          path: /*
```

## Inputs

| Input                 | Tipo   | Requerido | Default                                  | Descripcion                                                                 |
| --------------------- | ------ | --------- | ---------------------------------------- | --------------------------------------------------------------------------- |
| `bucket`              | string | Si        | -                                        | GCS bucket name                                                             |
| `path_prefix`         | string | No        | `''`                                     | Object prefix (e.g. tenant ID `dnk` or empty for root)                       |
| `source_dir`          | string | No        | `dist/`                                  | Local build directory to sync                                               |
| `index_file`          | string | No        | `index.html`                             | Index file name, uploaded last with no-cache (e.g. `index.html`, `app.html`) |
| `index_cache_control` | string | No        | `no-cache, no-store, must-revalidate`    | Cache-Control for index, fallback and `no_cache_paths`                      |
| `gzip_extensions`     | string | No        | `''`                                     | Extensions to store gzip-compressed (files in folders only, never root-level files) |
| `asset_cache_control` | string | No        | `''`                                     | Cache-Control for all other files (e.g. `public, max-age=31536000, immutable`) |
| `no_cache_paths`      | string | No        | `''`                                     | Unhashed files that change, uploaded with `index_cache_control`             |
| `keep_old_files_days` | string | No        | `30`                                     | Days to keep a file after it leaves the build; `0` deletes it on the next deploy |
| `fallback_path`       | string | No        | `''`                                     | Optional file to upload with the same Cache-Control as the index (e.g. `404.html`) |
| `url_map`             | string | No        | `''`                                     | URL map name for CDN cache invalidation                                    |
| `project`             | string | No        | `''`                                     | GCP project for CDN invalidation                                            |
| `path`                | string | No        | `/*`                                     | Path(s) to invalidate (e.g. `/*` or `/`)                                   |
| `host`                | string | No        | `''`                                     | Optional host for CDN invalidation                                          |

If `url_map` and `project` are set, the action runs CDN cache invalidation after the sync.

## Permissions / IAM

- **GCS:** The service account (or WIF identity) must have `storage.objects.list`, `get`, `create`, `update` and `delete` on the objects it deploys (`roles/storage.objectAdmin`). Without `update`, old files are never removed.
- **CDN invalidation:** For optional cache invalidation, the identity needs e.g. `compute.urlMaps.invalidateCache` (or roles such as `compute.networkAdmin` / `compute.loadBalancerAdmin`).
