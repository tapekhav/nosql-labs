-- Заполненные даты пропускаются; параллельные импорты защищаются общей flock-блокировкой.
INSERT INTO workshop.tool_requests (requested_at, request_id, tool, result)
WITH
    intDiv(number, 144) AS day_index,
    number % 144 AS event_index,
    addDays({first_day:Date}, day_index) AS day,
    intDiv(event_index, 36) AS tool_index,
    event_index % 36 AS slot
SELECT
    toDateTime(day, 'UTC') + toIntervalMinute(480 + slot * 19 + tool_index * 13),
    toUInt32(toYYYYMMDD(day) * 144 + event_index + 1),
    ['Дрель', 'Шуруповёрт', 'Лобзик', 'Шлифмашина'][tool_index + 1],
    if(if(tool_index = 0 AND day_index BETWEEN 4 AND 8, slot % 3 != 0, slot % 10 = 0),
       'Отказ: нет в наличии', 'Выдан')
FROM numbers(14 * 144)
WHERE slot < 18 + ((day_index * 3 + tool_index * 2) % 5) * 4
  AND day NOT IN
      (SELECT toDate(requested_at)
       FROM workshop.tool_requests
       WHERE requested_at >= toDateTime({first_day:Date}, 'UTC')
         AND requested_at < toDateTime(addDays({first_day:Date}, 14), 'UTC'));

SELECT count() AS requests_in_period
FROM workshop.tool_requests
WHERE requested_at >= toDateTime({first_day:Date}, 'UTC')
  AND requested_at < toDateTime(addDays({first_day:Date}, 14), 'UTC');
