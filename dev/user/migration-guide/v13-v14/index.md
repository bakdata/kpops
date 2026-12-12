# Migrate from V13 to V14

## Helm deploy options moved to the components

The options for deploying Helm releases are now set per component instead of globally in `config.yaml`. To keep applying them to all components, move them to `helm-app` in `defaults.yaml`. The remaining global Helm options are now under `helm`.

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

#### .env

```diff
- KPOPS_HELM_CONFIG__CONTEXT=my-context
+ KPOPS_HELM__CONTEXT=my-context
```

The deploy options can no longer be set with environment variables. Use a placeholder in `defaults.yaml` instead:

```yaml
helm-app:
  helm_config:
    timeout: ${HELM_TIMEOUT}
```

## `repo_auth_flags` renamed to `repo_auth`

#### defaults.yaml or pipeline.yaml

```diff
  repo_config:
    repository_name: my-repo
    url: https://example.com/charts
-   repo_auth_flags:
+   repo_auth:
      username: user
```

## Unknown keys are rejected

Components no longer accept keys they don't define. Previously, KPOps ignored them and only printed them in the generated output. Free-form sections such as `values` and the connector `config` still accept any key.

If you used a key only as a variable for a placeholder, use an environment variable instead.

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

KPOps writes the topics from `from` and `to` into the Helm values and the connector config. Setting them there directly is no longer allowed.

#### pipeline.yaml

```diff
  - type: streams-app
    name: app
-   values:
-     kafka:
-       inputTopics:
-         - input
-       labeledInputTopics:
-         lookup:
-           - lookup-input
-       inputPattern: input-.*
-       labeledInputPatterns:
-         replay: replay-.*
-       outputTopic: output
-       labeledOutputTopics:
-         audit: audit-output
-       errorTopic: app-error
+   from:
+     topics:
+       input:
+         type: input
+       lookup-input:
+         label: lookup
+       input-.*:
+         type: pattern
+       replay-.*:
+         type: pattern
+         label: replay
+   to:
+     topics:
+       output:
+         type: output
+       audit-output:
+         label: audit
+       app-error:
+         type: error
```

```diff
  - type: kafka-sink-connector
    name: sink
    config:
      connector.class: io.confluent.connect.jdbc.JdbcSinkConnector
-     topics: input
-     errors.deadletterqueue.topic.name: sink-dead-letters
+   from:
+     topics:
+       input:
+         type: input
+   to:
+     topics:
+       sink-dead-letters:
+         type: error
```

## KPOps manages the dead letter topic of sink connectors

The dead letter topic of a sink connector is now set in `to`, like other output topics. KPOps creates it on deploy and deletes it on clean. Previously, Kafka Connect created it and KPOps didn't delete it on cleanup. Set the replication factor in `to`.

#### pipeline.yaml

```diff
  - type: kafka-sink-connector
    name: sink
    config:
      connector.class: io.confluent.connect.jdbc.JdbcSinkConnector
-     errors.deadletterqueue.topic.replication.factor: 3
    to:
      topics:
        sink-dead-letters:
          type: error
+         partitions_count: 1
+         replication_factor: 3
```

## Connector name is set by KPOps

KPOps sets `name` in the connector config to the component name. Setting it is no longer allowed.

#### pipeline.yaml

```diff
  - type: kafka-sink-connector
    name: sink
    config:
      connector.class: io.confluent.connect.jdbc.JdbcSinkConnector
-     name: ${pipeline.name}-sink
```

## Connectors only accept topics they use

A sink connector only writes to its dead letter topic, so its `to` section only accepts `type: error`. A source connector has no dead letter topic, so its `to` section rejects `type: error`. Previously, KPOps created these topics, but nothing wrote to them.

A sink connector also rejects labeled topics in `from`. Previously, KPOps ignored them.

#### pipeline.yaml

```diff
  - type: kafka-sink-connector
    name: sink
    to:
      topics:
-       sink-output:
-         type: output
        sink-dead-letters:
          type: error
```

```diff
  - type: kafka-source-connector
    name: source
    to:
      topics:
        source-output:
          type: output
-       source-errors:
-         type: error
```

```diff
  - type: kafka-sink-connector
    name: sink
    from:
      topics:
        input:
          type: input
-       lookup:
-         label: lookup
```

Topics in `to` under `kafka-connector` in `defaults.yaml` apply to both connector types.

#### defaults.yaml

```diff
- kafka-connector:
+ kafka-source-connector:
    to:
      topics:
        ${pipeline.name}-output:
          type: output
```

## `type: pattern` is rejected in `from.components`

KPOps used the output topic name of the component as the pattern. Use `from.topics` with that topic name instead.

#### pipeline.yaml

```diff
  - type: streams-app
    name: app
    from:
-     components:
-       producer:
-         type: pattern
+     topics:
+       producer-output:
+         type: pattern
```

## Port protocol is set with `protocol`

The streams-bootstrap charts read the protocol of a port from `protocol` and ignore `schema`. Kubernetes therefore always used TCP.

#### pipeline.yaml

```diff
  - type: streams-app
    name: app
    values:
      ports:
        - containerPort: 8080
          name: http
-         schema: UDP
+         protocol: UDP
```

## Resource requests and limits accept any resource name

`requests` and `limits` are now a map from resource name to quantity. Previously, KPOps silently dropped every name except `cpu`, `memory` and `ephemeral-storage`, so the resource never reached the Helm chart. These three names keep their validation. Other names take a positive number or a Kubernetes quantity string.

#### pipeline.yaml

```yaml
- type: streams-app
  name: app
  values:
    resources:
      limits:
        cpu: 0.5
        memory: 2G
        nvidia.com/gpu: 1
```

Check your `resources` for names that KPOps dropped before, as they are now deployed.

## Default streams-bootstrap chart version is 7.7.0

Components without `version` now use chart 7.7.0. Consumer apps need 6.0.0 or newer, because older chart versions don't contain them. Set the version explicitly to keep an older chart.

#### defaults.yaml

```diff
  streams-bootstrap:
+   version: 3.6.1
```

## Custom components (Python API)

- Components no longer accept attributes that are not fields. In tests, patch methods on the class instead of the instance.

```diff
- component.destroy = mocker.AsyncMock()
+ mocker.patch.object(type(component), "destroy")
```

- `PortConfig.schema_` has been renamed to `protocol`.
- `ResourceDefinition` has been replaced by `ResourceList`, a `dict` from resource name to quantity. `Resources.requests` and `Resources.limits` are no longer models.

```diff
- cpu = app.values.resources.requests.cpu
- storage = app.values.resources.requests.ephemeral_storage
+ cpu = app.values.resources.requests.get("cpu")
+ storage = app.values.resources.requests.get("ephemeral-storage")
```

```diff
- Resources(requests=ResourceDefinition(cpu="500m", memory="2G"))
+ Resources(requests={"cpu": "500m", "memory": "2G"})
```

- The Helm deploy options moved from the KPOps config to `component.helm_config`. The other Helm options are in `get_config().helm`.
- `HelmApp.timeout` has been removed.
- `HelmFlags` has been replaced by one flags class per Helm command. Flags that all commands use are in `HelmChartFlags`.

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

Override `deploy_flags` instead to change the flags for `helm upgrade --install` only.

To build the flags directly, pass the chart flags as `chart_flags`:

```diff
- HelmUpgradeInstallFlags(version="1.0.0", username="user", force=True, wait_for_jobs=True)
+ HelmUpgradeInstallFlags(
+     chart_flags=HelmChartFlags(
+         version="1.0.0",
+         repo_auth=RepoAuthFlags(username="user"),
+     ),
+     force_replace=True,
+     wait_for_jobs=True,
+ )
```
