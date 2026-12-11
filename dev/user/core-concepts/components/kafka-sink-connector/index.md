# KafkaSinkConnector

Subclass of [*KafkaConnector*](<https://bakdata.github.io/kpops/dev/user/core-concepts/components/kafka-connector/index.md>).

### Usage

Lets other systems pull data from Apache Kafka.

### Configuration

> [!NOTE]
>
> **`pipeline.yaml`**
>
> ```yaml
> # Kafka sink connector
> - type: kafka-sink-connector
>   name: kafka-sink-connector # required
>   # Pipeline prefix that will prefix every component name. If you wish to not
>   # have any prefix you can specify an empty string.
>   prefix: ${pipeline.name}-
>   from: # Must not be null
>     topics: # read from topic
>       ${pipeline.name}-input-topic:
>         type: input # Implied when role is NOT specified
>       ${pipeline.name}-input-pattern-topic:
>         type: pattern # Implied to be an input pattern if `label` is undefined
>     components: # read from specific component
>       account-producer:
>         type: input # Implied when role is NOT specified
>   # Topic(s) into which the component will write output
>   to:
>     topics:
>       ${pipeline.name}-dead-letter-topic:
>         type: error # dead letter queue, the only topic type of sink connectors
>         partitions_count: 1
>         replication_factor: 1
>         configs: # https://kafka.apache.org/documentation/#topicconfigs
>           cleanup.policy: compact
>   # Full documentation on connectors: https://kafka.apache.org/documentation/#connectconfigs
>   config: # required
>     tasks.max: 1
> ```

### Operations

#### deploy

- Add the sink connector to the Kafka Connect cluster
- Create the output topics if provided (optional)
- Register schemas in the Schema Registry if provided (optional)

#### destroy

The associated sink connector is removed from the Kafka Connect cluster.

#### reset

Reset the consumer group offsets using [bakdata's sink resetter](<https://github.com/bakdata/kafka-connect-resetter/#sink-resetter>).

#### clean

- Delete associated consumer group
- Delete configured error topics
