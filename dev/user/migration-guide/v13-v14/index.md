# Migrate from V13 to V14

## Helm flags are split by command

This change only affects custom components written in Python. Pipelines, `defaults.yaml` and `config.yaml` need no changes.

Search your Python code for `HelmFlags`, `helm_flags`, `HelmUpgradeInstallFlags` and `HelmTemplateFlags` to check whether your project is affected. If none of them appear, skip this section.

### What changed

`HelmFlags` used to define the flags for all Helm commands. This meant KPOps also passed flags like `--wait` to `helm template`, although they only matter for `helm upgrade --install`.

Now each command has its own flags class. Flags that every command uses are defined in the new class `HelmChartFlags`:

- `HelmChartFlags` has the fields to find and render the chart: `repo_auth`, `version` and `set_file`.
- `HelmUpgradeInstallFlags` has the fields `chart_flags`, `create_namespace`, `force`, `timeout`, `wait` and `wait_for_jobs`.
- `HelmTemplateFlags` has the fields `chart_flags` and `api_version`.

`HelmFlags` and `HelmApp.helm_flags` have been removed.

| Before (`HelmFlags`) | Now |
| --- | --- |
| `HelmApp.helm_flags` | `HelmApp.chart_flags` or `HelmApp.deploy_flags` |
| `username`, `password`, `ca_file`, `cert_file`, `insecure_skip_tls_verify` | `HelmChartFlags.repo_auth.<name>` |
| `version`, `set_file` | `HelmChartFlags.<name>` |
| `create_namespace`, `force`, `timeout`, `wait`, `wait_for_jobs` | `HelmUpgradeInstallFlags.<name>` |

### Override `chart_flags` instead of `helm_flags`

Override `chart_flags` to change the flags for all Helm commands of a component, such as files passed with `set_file`. Override `deploy_flags` to change the flags for deployment only.

The flag classes are now immutable, so assigning a field raises an error. Return a changed copy with `model_copy` instead:

```diff
- from kpops.component_handlers.helm.model import HelmFlags
+ from kpops.component_handlers.helm.model import HelmChartFlags


  class MyApp(HelmApp):
      @property
      @override
-     def helm_flags(self) -> HelmFlags:
-         flags = super().helm_flags
-         flags.set_file = {"config": Path("config.yaml")}
-         return flags
+     def chart_flags(self) -> HelmChartFlags:
+         return super().chart_flags.model_copy(
+             update={"set_file": {"config": Path("config.yaml")}}
+         )
```

Update code that reads flags:

```diff
- self.helm_flags.set_file
+ self.chart_flags.set_file
```

`model_copy` does not validate the update. Use the field names and types from the table above.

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
