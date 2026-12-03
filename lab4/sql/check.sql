SELECT
    throwIf(count() != 1448, 'Expected 1448 requests') AS total_ok,
    throwIf(countIf(result = 'Выдан') != 1211, 'Expected 1211 issued requests') AS issued_ok,
    throwIf(countIf(result = 'Отказ: нет в наличии') != 237, 'Expected 237 denied requests') AS denied_ok,
    throwIf(uniqExact(toDate(requested_at)) != 14, 'Expected 14 dates') AS days_ok,
    throwIf(uniqExact(tool) != 4, 'Expected 4 tools') AS tools_ok,
    throwIf(uniqExact(request_id) != count(), 'Duplicate request IDs') AS ids_ok,
    throwIf(countIf(tool = 'Дрель'
        AND toDate(requested_at) BETWEEN addDays({first_day:Date}, 4) AND addDays({first_day:Date}, 8)
        AND result = 'Отказ: нет в наличии') != 85, 'Expected drill shortage on days 5–9') AS shortage_ok
FROM workshop.tool_requests
WHERE requested_at >= toDateTime({first_day:Date}, 'UTC')
  AND requested_at < toDateTime(addDays({first_day:Date}, 14), 'UTC');
