# deploy-explorer-docker-django

Deploy Django a GCP Cloud Run con migraciones automaticas y soporte multi-region.

## Uso

```yaml
jobs:
  deploy:
    uses: TetherEducation/tether-ci-cd/.github/workflows/deploy-explorer-docker-django.yml@staging
    with:
      environment: staging
      bootstrap_project_id: my-bootstrap-project
      bootstrap_project_number: "123456789"
      bootstrap_workload_identity_provider: projects/123/locations/global/workloadIdentityPools/github/providers/github
      bootstrap_service_account: github-actions@my-project.iam.gserviceaccount.com
      deployment_config_secret_name: deployment-config-staging
      service_name: core
      migration_job_key: core-run-migrations
      core_buildkit: true
    secrets: inherit
```

## Inputs

| Input                                  | Tipo    | Requerido | Default | Descripcion                |
| -------------------------------------- | ------- | --------- | ------- | -------------------------- |
| `environment`                          | string  | Si        | -       | Ambiente                   |
| `bootstrap_project_id`                 | string  | Si        | -       | Project ID bootstrap       |
| `bootstrap_project_number`             | string  | Si        | -       | Project number             |
| `bootstrap_workload_identity_provider` | string  | Si        | -       | WIF provider path          |
| `bootstrap_service_account`            | string  | Si        | -       | SA email                   |
| `deployment_config_secret_name`        | string  | Si        | -       | Secret con config          |
| `service_name`                         | string  | Si        | -       | Key del servicio           |
| `migration_job_key`                    | string  | Si        | -       | Key del job de migraciones |
| `force_migrations`                     | boolean | No        | false   | Obsoleto, se ignora        |
| `core_buildkit`                        | boolean | No        | false   | Montaje BuildKit de Core   |
| `isolated_core_us`                     | boolean | No        | false   | Identidad dedicada para el despliegue de Core en EE. UU. |
| `docker_build_args`                    | string  | No        | -       | Build args custom          |

## Configuracion en Secret Manager

Similar a `deploy-explorer-docker`, pero incluye `jobs`:

```json
{
  "infrastructure": {
    "us": {
      "region": "us-central1",
      "services": {
        "core": {
          "service_name": "core-us",
          "image_name": "core"
        }
      },
      "jobs": {
        "core-run-migrations": {
          "job_name": "core-migrations-us"
        }
      }
    }
  }
}
```

## Despliegue

1. El workflow lee la configuración de los servicios y genera las matrices por imagen y región.
2. BuildKit compila cada imagen y guarda el digest linux/amd64 de esta ejecución.
3. En cada región, el workflow comprueba que haya tráfico asignado a la última revisión. Configura el job con el digest guardado, aplica las migraciones y ejecuta `migrate_schemas --check`. Ambas ejecuciones deben usar la misma generación del job y el mismo digest.
4. El despliegue empieza cuando todas las regiones pasan las comprobaciones. Verifica la revisión activa, el digest, las etiquetas y los porcentajes de tráfico.

Cada repositorio debe serializar los despliegues que usen el mismo job de migración.

## BuildKit en Core

Publica primero este workflow en la rama que usa Core. Activa `core_buildkit: true` en el mismo cambio que añade el montaje `id=github_token` al Dockerfile de TetherEducation/core. BuildKit recibe `GH_PAT` mediante ese montaje. La opción rechaza `docker_build_args` personalizados.

Antes de migrar, el servicio de Core debe tener `SECRET_SOURCE=gcp` y la referencia a la clave externa de Secret Manager. El workflow también configura `SECRET_SOURCE=gcp` en el job de migración.

## Despliegue aislado de Core en DEV

`isolated_core_us` se activa desde el workflow de Core en la rama `staging`.
Antes de compilar o migrar, se valida que exista un único destino de EE. UU.
y que coincidan el repositorio, la región, el proyecto y la imagen.
La compilación, las migraciones y las otras regiones conservan sus identidades.

Antes de activarlo, protege el entorno de despliegue, fija el workflow reutilizable
al commit revisado y restringe la federación a ese commit y entorno.
Comprueba los permisos de despliegue y la identidad de ejecución dedicada.
La actualización usa un token de corta duración y se detiene si falla la
autenticación o cambia la identidad esperada. En ese punto las migraciones
pueden haberse aplicado. Revisa la revisión activa antes de reintentar.
