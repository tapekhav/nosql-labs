CREATE DATABASE IF NOT EXISTS workshop;

CREATE TABLE IF NOT EXISTS workshop.tool_requests
(
    requested_at DateTime('UTC'),
    request_id UInt32,
    tool LowCardinality(String),
    result Enum8('Выдан' = 1, 'Отказ: нет в наличии' = 2)
)
ENGINE = MergeTree
PARTITION BY toDate(requested_at)
ORDER BY (tool, requested_at, request_id);
