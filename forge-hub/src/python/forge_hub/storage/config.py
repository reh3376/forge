"""Storage configuration for all Forge database engines."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import quote

from forge_core.coerce import env_boolean


def _address(scheme: str, user: str, password: str, host: str, port: int, database: str) -> str:
    """A database address with its user and password escaped.

    Unescaped, a password with a slash, an at sign or a colon in it broke the address
    apart: the connection failed, and the fault that said so carried a piece of the
    password into health and the hub's info (found 2026-11-30, FB-374).
    """
    return f"{scheme}://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}/{database}"


@dataclass(frozen=True)
class PostgresConfig:
    """PostgreSQL connection configuration."""

    host: str = "localhost"
    port: int = 5432
    database: str = "forge"
    user: str = "forge"
    password: str = "changeme"
    min_pool_size: int = 5
    max_pool_size: int = 20

    @property
    def dsn(self) -> str:
        return _address("postgresql", self.user, self.password, self.host, self.port, self.database)

    @property
    def async_dsn(self) -> str:
        return _address(
            "postgresql+asyncpg", self.user, self.password, self.host, self.port, self.database
        )


@dataclass(frozen=True)
class TimescaleConfig:
    """TimescaleDB connection configuration."""

    host: str = "localhost"
    port: int = 5433
    database: str = "forge_ts"
    user: str = "forge"
    password: str = "changeme"
    min_pool_size: int = 2
    max_pool_size: int = 10

    @property
    def dsn(self) -> str:
        return _address("postgresql", self.user, self.password, self.host, self.port, self.database)


@dataclass(frozen=True)
class Neo4jConfig:
    """Neo4j connection configuration."""

    uri: str = "bolt://localhost:7687"
    user: str = "neo4j"
    password: str = "changeme"
    max_connection_pool_size: int = 50


@dataclass(frozen=True)
class RedisConfig:
    """Redis connection configuration."""

    url: str = "redis://localhost:6379/0"
    max_connections: int = 20


@dataclass(frozen=True)
class ObjectStoreConfig:
    """The object store, named by its role: any store that speaks S3 and passes
    ``forge_hub.storage.object_store_check`` (FB-314). Forge ships RustFS."""

    endpoint: str = "localhost:9000"
    access_key: str = "forge"
    secret_key: str = "changeme"
    secure: bool = False
    #: The region the store signs for; ``None`` leaves it to the client (most stores take any).
    region: str | None = None
    default_bucket: str = "forge-archive"


@dataclass(frozen=True)
class KafkaConfig:
    """Kafka streaming configuration."""

    bootstrap_servers: str = "localhost:9092"
    group_id: str = "forge-storage"
    auto_offset_reset: str = "earliest"


@dataclass(frozen=True)
class RabbitMQConfig:
    """RabbitMQ connection configuration."""

    url: str = "amqp://forge:changeme@localhost:5672/"
    vhost: str = "/"
    consumer_group: str = "forge-hub"
    prefetch_count: int = 100
    connection_timeout: float = 10.0


@dataclass(frozen=True)
class StorageConfig:
    """Unified storage configuration for all Forge engines.

    Reads from environment variables with FORGE_ prefix, falling back
    to sensible development defaults.
    """

    postgres: PostgresConfig = field(default_factory=PostgresConfig)
    timescale: TimescaleConfig = field(default_factory=TimescaleConfig)
    neo4j: Neo4jConfig = field(default_factory=Neo4jConfig)
    redis: RedisConfig = field(default_factory=RedisConfig)
    object_store: ObjectStoreConfig = field(default_factory=ObjectStoreConfig)
    kafka: KafkaConfig = field(default_factory=KafkaConfig)
    rabbitmq: RabbitMQConfig = field(default_factory=RabbitMQConfig)

    @classmethod
    def from_env(cls) -> StorageConfig:
        """Build StorageConfig from environment variables."""
        return cls(
            postgres=PostgresConfig(
                host=os.getenv("POSTGRES_HOST", "localhost"),
                port=int(os.getenv("POSTGRES_PORT", "5432")),
                database=os.getenv("POSTGRES_DB", "forge"),
                user=os.getenv("POSTGRES_USER", "forge"),
                password=os.getenv("POSTGRES_PASSWORD", "changeme"),
            ),
            timescale=TimescaleConfig(
                host=os.getenv("TIMESCALE_HOST", "localhost"),
                port=int(os.getenv("TIMESCALE_PORT", "5433")),
                database=os.getenv("TIMESCALE_DB", "forge_ts"),
                user=os.getenv("TIMESCALE_USER", "forge"),
                password=os.getenv("TIMESCALE_PASSWORD", "changeme"),
            ),
            neo4j=Neo4jConfig(
                uri=os.getenv("NEO4J_URI", "bolt://localhost:7687"),
                user=os.getenv("NEO4J_USER", "neo4j"),
                password=os.getenv("NEO4J_PASSWORD", "changeme"),
            ),
            redis=RedisConfig(
                url=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
            ),
            object_store=ObjectStoreConfig(
                endpoint=os.getenv("OBJECT_STORE_ENDPOINT", "localhost:9000"),
                access_key=os.getenv("OBJECT_STORE_ACCESS_KEY", "forge"),
                secret_key=os.getenv("OBJECT_STORE_SECRET_KEY", "changeme"),
                secure=env_boolean("OBJECT_STORE_SECURE", False),
                region=os.getenv("OBJECT_STORE_REGION") or None,
            ),
            kafka=KafkaConfig(
                bootstrap_servers=os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
            ),
            rabbitmq=RabbitMQConfig(
                url=os.getenv("RABBITMQ_URL", "amqp://forge:changeme@localhost:5672/"),
                vhost=os.getenv("RABBITMQ_VHOST", "/"),
                consumer_group=os.getenv("RABBITMQ_CONSUMER_GROUP", "forge-hub"),
                prefetch_count=int(os.getenv("RABBITMQ_PREFETCH_COUNT", "100")),
                connection_timeout=float(os.getenv("RABBITMQ_CONNECTION_TIMEOUT", "10.0")),
            ),
        )
