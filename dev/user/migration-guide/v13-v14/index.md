# Migrate from V13 to V14

## Helm options for deploying are set on the component

The options for `helm upgrade --install` are now set in `helm_config` of each Helm component: `create_namespace`, `timeout`, `force_replace`, `server_side` and `force_conflicts`. Set them for all components under `helm-app` in `defaults.yaml`. A component can override single options, the others keep their default.

The global Helm options `context`, `debug` and `api_version` stay in `config.yaml`. Their key is renamed from `helm_config` to `helm`.

#### config.yaml

```diff
- create_namespace: true
- helm_config:
+ helm:
    context: my-context
-   timeout: 10m
-   force_replace: true
```

#### defaults.yaml

```diff
  helm-app:
-   timeout: 10m
+   helm_config:
+     create_namespace: true
+     timeout: 10m
+     force_replace: true
```

#### pipeline.yaml

```diff
  - type: streams-app
    name: slow-app
-   timeout: 30m
+   helm_config:
+     timeout: 30m
```

Rename the environment variables `KPOPS_HELM_CONFIG__CONTEXT`, `KPOPS_HELM_CONFIG__DEBUG` and `KPOPS_HELM_CONFIG__API_VERSION` to `KPOPS_HELM__CONTEXT`, `KPOPS_HELM__DEBUG` and `KPOPS_HELM__API_VERSION`. The other options cannot be set with environment variables anymore. Use a placeholder in `defaults.yaml` instead, e.g. `timeout: ${HELM_TIMEOUT}`.

KPOps fails with an error if `config.yaml`, a dotenv file or the environment still sets `helm_config`, `create_namespace`, `KPOPS_HELM_CONFIG__*` or `KPOPS_CREATE_NAMESPACE`.

KPOps now rejects unknown keys in `config.yaml`, `helm`, `helm_config`, `repo_config` and `repo_config.repo_auth` instead of ignoring them.

## Components reject unknown keys

Before, KPOps kept unknown keys on a component and printed them in the output of `kpops generate`. Now it fails with `Extra inputs are not permitted`. This applies to `pipeline.yaml` and `defaults.yaml`. Free-form sections such as `values` and the connector `config` still accept any key.

Remove keys that no component field uses, for example misspelled keys or fields that were removed in earlier versions. Custom components must declare their fields.

If you used an unknown key only as a variable for `${component.<key>}`, use an environment variable instead.

#### pipeline.yaml

```diff
  - type: streams-app
    name: app
-   partitions: 3
    to:
      topics:
        output:
          type: output
-         partitions_count: ${component.partitions}
+         partitions_count: ${PARTITIONS}
```

## Topics are only set in `from` and `to`

KPOps writes the topics of a component from its `from` and `to` sections into the chart values or the connector config. Before, you could also set them there directly, and KPOps merged both. Now KPOps fails if `pipeline.yaml`, `pipeline_{environment}.yaml` or `defaults.yaml` sets one of these keys:

- streams-bootstrap apps: `inputTopics`, `labeledInputTopics`, `inputPattern`, `labeledInputPatterns`, `outputTopic`, `labeledOutputTopics` and `errorTopic` under `values.kafka`
- `kafka-sink-connector`: `topics`, `topics.regex` and `errors.deadletterqueue.topic.name` under `config`

The same applies to `helm_release_name` and `helm_name_override`. KPOps derives both from `prefix` and `name` and ignored them in the input before. To change the chart name, set `values.nameOverride`.

#### pipeline.yaml

```diff
  - type: streams-app
    name: app
    values:
      kafka:
-       inputTopics:
-         - input
-       errorTopic: app-error
+   from:
+     topics:
+       input:
+         type: input
+   to:
+     topics:
+       app-error:
+         type: error
```

```diff
  - type: kafka-sink-connector
    name: sink
    config:
-     topics.regex: input-.*
-     errors.deadletterqueue.topic.name: sink-dead-letters
+   from:
+     topics:
+       input-.*:
+         type: pattern
+   to:
+     topics:
+       sink-dead-letters:
+         type: error
```

KPOps creates the topics in `to` on deploy and deletes them on clean. This now includes the dead letter topic of a sink connector. Set its `partitions_count` and `replication_factor` in `to`. Kafka Connect ignores `errors.deadletterqueue.topic.replication.factor` because the topic already exists.

## `repo_auth_flags` is renamed to `repo_auth`

#### defaults.yaml or pipeline.yaml

```diff
  repo_config:
    repository_name: my-repo
    url: https://example.com/charts
-   repo_auth_flags:
+   repo_auth:
      username: user
```

## Helm flags are split by command

This change only affects custom components written in Python. Pipelines, `defaults.yaml` and `config.yaml` need no changes.

Search your Python code for `HelmFlags`, `helm_flags`, `HelmUpgradeInstallFlags` and `HelmTemplateFlags` to check whether your project is affected. If none of them appear, skip this section.

### What changed

`HelmFlags` used to define the flags for all Helm commands. This meant KPOps also passed flags like `--wait` to `helm template`, although they only matter for `helm upgrade --install`.

Now each command has its own flags class. Flags that every command uses are defined in the new class `HelmChartFlags`:

- `HelmChartFlags` has the fields to find and render the chart: `repo_auth`, `version` and `set_file`.
- `HelmUpgradeInstallFlags` has the fields `chart_flags`, `create_namespace`, `force_replace`, `timeout`, `wait`, `wait_for_jobs`, `server_side` and `force_conflicts`.
- `HelmTemplateFlags` has the fields `chart_flags` and `api_version`.

`HelmFlags`, `HelmApp.helm_flags` and `HelmApp.print_helm_diff` have been removed.

| Before (`HelmFlags`) | Now |
| --- | --- |
| `HelmApp.helm_flags` | `HelmApp.chart_flags` or `HelmApp.deploy_flags` |
| `username`, `password`, `ca_file`, `cert_file`, `insecure_skip_tls_verify` | `HelmChartFlags.repo_auth.<name>` |
| `version`, `set_file` | `HelmChartFlags.<name>` |
| `force` | `HelmUpgradeInstallFlags.force_replace` |
| `create_namespace`, `timeout`, `wait`, `wait_for_jobs` | `HelmUpgradeInstallFlags.<name>` |

### Override `chart_flags` instead of `helm_flags`

Override `chart_flags` to change the flags for all Helm commands of a component, such as files passed with `set_file`. Override `deploy_flags` to change the flags for deployment only. The method body does not need to change:

```diff
- from kpops.component_handlers.helm.model import HelmFlags
+ from kpops.component_handlers.helm.model import HelmChartFlags


  class MyApp(HelmApp):
      @property
      @override
-     def helm_flags(self) -> HelmFlags:
-         flags = super().helm_flags
+     def chart_flags(self) -> HelmChartFlags:
+         flags = super().chart_flags
          flags.set_file = {"config": Path("config.yaml")}
          return flags
```

### Building flags directly

Pass the chart flags as `chart_flags`:

```diff
- HelmUpgradeInstallFlags(version="1.0.0", username="user", wait_for_jobs=True)
+ HelmUpgradeInstallFlags(
+     chart_flags=HelmChartFlags(
+         version="1.0.0",
+         repo_auth=RepoAuthFlags(username="user"),
+     ),
+     wait_for_jobs=True,
+ )
```

Unknown fields now fail validation. KPOps used to accept them and ignore them.

### Cleaners

Components that extend `Cleaner` always wait for their jobs to finish. Remove any override of `helm_flags` in a custom cleaner that only set `wait_for_jobs=True`.

### Fewer flags for `helm template`

KPOps no longer passes `--timeout`, `--wait`, `--wait-for-jobs`, `--create-namespace` and `--force` to `helm template`. These flags do not change the rendered manifests. Update tests that assert the exact `helm template` command.
