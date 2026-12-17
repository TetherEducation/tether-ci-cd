# spa-sync-gcs

Deploy a built SPA to Google Cloud Storage without breaking pages that are open during or after the deploy, with correct cache behavior for the HTML shell and optional CDN cache invalidation.

## Usage

Use as a step **after** checkout, build, and GCP authentication (the job must already have `gcloud`/`gsutil` available and be authenticated).

```yaml
- name: Sync SPA to GCS
  uses: TetherEducation/tether-ci-cd/.github/actions/spa-sync-gcs@staging
  with:
    bucket: my-bucket
    path_prefix: dnk          # optional, e.g. tenant ID or empty for root
    source_dir: dist/         # optional, default dist/
    index_file: index.html   # optional, default index.html
    # Optional, for builds with hashed file names:
    gzip_extensions: js,css,svg
    asset_cache_control: public, max-age=31536000, immutable
    no_cache_paths: robots.txt,sitemap.xml
    keep_old_files_days: 30   # optional, default 30
    # Optional CDN invalidation (set both url_map and project):
    url_map: my-url-map
    project: my-gcp-project
    path: /*                  # optional, default /*
    host: ''                  # optional
    # Optional fallback page with same Cache-Control:
    fallback_path: 404.html
```

## What it does

The order matters: until the new index is up, visitors get the old one, which needs the old files.

1. **Uploads every file of the build** except the index to `gs://bucket/path_prefix/` and deletes nothing. Files in `no_cache_paths` get their own `Cache-Control`.
2. **Uploads the index file** (and optionally `fallback_path`) with `Cache-Control: no-cache, no-store, must-revalidate`. From here on visitors get the new build.
3. **Optionally** runs CDN cache invalidation when `url_map` and `project` are set.
4. **Removes old files**, but only those that left the build more than `keep_old_files_days` ago.

A deploy that fails or is cancelled at any point leaves a working page: the old one before step 2, the new one after it.

### Old files

Pages that are already open, and HTML that browsers and crawlers have cached, keep asking for the files of the build they came from. So a file that leaves the build stays for a while. The date it left is stored on the file itself, as its Cloud Storage custom time, and the first deploy after `keep_old_files_days` deletes it. Uploading the file again clears the date.

- To take a file offline at once, remove it from the build **and** delete it from the bucket by hand.
- The index, the fallback and `no_cache_paths` are never removed, even when a build does not include them.
- If the cleanup fails, the deploy still succeeds with a warning, and the next deploy tries again.

## Inputs

| Input | Required | Default | Description |
|-------|----------|---------|-------------|
| `bucket` | Yes | - | GCS bucket name |
| `path_prefix` | No | `''` | Object prefix (e.g. tenant ID or empty for root) |
| `source_dir` | No | `dist/` | Local build directory to sync |
| `index_file` | No | `index.html` | Index file name, uploaded last with no-cache |
| `index_cache_control` | No | `no-cache, no-store, must-revalidate` | Cache-Control for index, fallback and `no_cache_paths` |
| `gzip_extensions` | No | `''` | Extensions to store gzip-compressed (files in folders only, never root-level files) |
| `asset_cache_control` | No | `''` | Cache-Control for all other files (e.g. `public, max-age=31536000, immutable`) |
| `no_cache_paths` | No | `''` | Unhashed files that change, uploaded with `index_cache_control` |
| `keep_old_files_days` | No | `30` | Days to keep a file after it leaves the build; `0` deletes it on the next deploy |
| `fallback_path` | No | `''` | Optional file to upload with the same Cache-Control as the index (e.g. `404.html`) |
| `url_map` | No | `''` | URL map name for CDN invalidation |
| `project` | No | `''` | GCP project for CDN invalidation |
| `path` | No | `/*` | Path(s) to invalidate |
| `host` | No | `''` | Optional host for CDN invalidation |

## Requirements

- The job must run **after** `google-github-actions/auth` and `google-github-actions/setup-gcloud` (or equivalent) so `gsutil` and `gcloud` are available and authenticated.
- **GCS:** Identity needs `storage.objects.list`, `get`, `create`, `update` and `delete` on the objects it deploys (`roles/storage.objectAdmin`). Without `update`, old files are never removed.
- **CDN:** If using invalidation, identity needs e.g. `compute.urlMaps.invalidateCache` (or `compute.networkAdmin` / `compute.loadBalancerAdmin`).

## Tests

`python -m unittest discover -s tests` runs the real steps of this action against a stand-in for Cloud Storage. It needs bash, Python 3 and PyYAML.

Full doc: [docs/deploys/spa-sync-gcs.md](../../../docs/deploys/spa-sync-gcs.md)
