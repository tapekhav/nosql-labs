# Лабораторная работа № 1. Эксплуатация MongoDB

На Mac с Apple Silicon развёрнута виртуальная машина Lima. Внутри неё MongoDB и мониторинг работают как службы systemd. На двух учебных базах проверены права пользователей, резервное копирование, восстановление коллекции и поведение базы под нагрузкой. [Задание курса](https://docs.google.com/document/d/1_-kuxjBYXiLoZJncgYO_IPvxGk0lp4OTlza0rQ_OXZA/edit)

## 1. Настройка и управление сервером

Стенду выделены 2 CPU, 4 ГиБ памяти и диск 20 ГиБ. В гостевой Ubuntu 24.04 arm64 установлены MongoDB 8.0.38, mongosh 2.14.2, Database Tools 100.20.1, Percona MongoDB Exporter 0.54.0, Prometheus 2.45.3 и Grafana 13.3.1. Контейнеры для работы не требуются. [Окружение](evidence/environment.txt) · [Версии](evidence/versions.txt)

![Окружение учебной ВМ и установленные версии](screenshots/01-environment.jpg)

**Запуск с Mac.** На этой машине уже есть ВМ с именем `nonrelational-lab1`. Из корня клона:

```bash
limactl start nonrelational-lab1 --yes
```

При первом развёртывании на другом Mac ARM64 ВМ создаётся такой командой:

```bash
limactl start --name=nonrelational-lab1 --vm-type=vz --cpus=2 --memory=4 \
  --disk=20 --containerd=none --mount-none --port-forward=13000:3000 \
  --port-forward=19090:9090 --yes template:ubuntu-24.04
```

Следующие команды выполняются из корня клона в одной сессии терминала. В гостевую систему передаются только скрипты и конфигурация лабораторной. Благодаря этому путь к репозиторию на Mac может быть любым.

```bash
guest() { limactl shell --workdir=/tmp nonrelational-lab1 "$@"; }
play() { guest sudo ansible-playbook -i localhost, -c local /opt/nosql-labs/lab1/site.yml "$@"; }

guest sudo install -d -m 0755 /opt/nosql-labs
tar --format=ustar -cf - lab1/site.yml lab1/lab.sh lab1/provision.sh lab1/install-packages.sh \
  lab1/mongo.js lab1/prometheus.yml lab1/grafana | \
  guest sudo tar --no-same-owner -xf - -C /opt/nosql-labs
```

Для чистой Ubuntu сначала нужны Ansible и Grafana OSS. Пакет Grafana 13.3.1 для ARM64 загружается с официальной страницы релиза. SHA256 проверяется до установки. На подготовленной ВМ этот блок можно пропустить. Если все пакеты установлены и исполняемый файл `mongodb_exporter` проходит проверку SHA256, повторный `setup` обходится без загрузок.

```bash
guest bash -s <<'UBUNTU'
set -euo pipefail
sudo apt-get update
sudo apt-get install -y --no-install-recommends ca-certificates curl ansible-core
pkgdir=$(mktemp -d)
trap 'rm -f "$pkgdir/grafana.deb"; rmdir "$pkgdir"' EXIT
curl -fLsS --connect-timeout 10 --max-time 600 \
  https://github.com/grafana/grafana/releases/download/v13.3.1/grafana_13.3.1_42849527790_linux_arm64.deb \
  -o "$pkgdir/grafana.deb"
printf '%s  %s\n' 6b27669256c622014cb413dd26bc53d2a669948427aacc3d22e675b354056ae7 \
  "$pkgdir/grafana.deb" | sha256sum --check
sudo apt-get install -y --no-install-recommends "$pkgdir/grafana.deb"
UBUNTU
```

```bash
play --tags setup,checks
play --tags lifecycle
guest sudo bash /opt/nosql-labs/lab1/lab.sh status
```

Ansible запускается внутри гостя и управляет им через локальное соединение. Установка настраивает авторизацию MongoDB, создаёт учебные данные и включает автозапуск. При остановке `mongod` проверка подключения перестаёт проходить, `status` возвращает `inactive` и код 3. После запуска и перезапуска сервер отвечает `Authenticated ping: OK`. [Playbook](site.yml) · [Установка](provision.sh) · [Команды и результат](evidence/lifecycle-and-roles.txt)

Автозапуск проверен отдельной перезагрузкой ВМ. Идентификатор загрузки изменился, аутентифицированный ping прошёл до ручного запуска MongoDB. Для повторения с Mac используется `limactl restart nonrelational-lab1 --yes`, затем `play`. [Протокол перезагрузки](evidence/reboot.json) · [Статусы после загрузки](evidence/verify-after-reboot.txt)

![Смена идентификатора загрузки и первый ping](screenshots/04-reboot.jpg)
![Службы и мониторинг после перезагрузки](screenshots/05-verify-after-reboot.jpg)

## 2. Пользователи и права

```bash
play --tags rbac
```

| Роль | Что проверяет сценарий | Результат |
|---|---|---|
| `books_reader` | `lab_reader` читает `lab_catalog.books`, затем пытается читать соседнюю `private_notes` и записывать книги | Чтение книг разрешено, обе остальные операции возвращают `Unauthorized` с кодом 13 |
| `events_writer` | `lab_writer` создаёт, читает, изменяет и удаляет тестовое событие в `lab_archive.events`, затем читает книги | Все четыре операции с событием разрешены. Чтение книг запрещено |
| `temporary_reader` | Создание временной роли и пользователя, чтение книги, удаление пользователя и роли | После удаления обе сущности отсутствуют |

Отзыв роли у читателя сразу запрещает чтение через новое подключение. Повторное назначение возвращает доступ. Затем у самой роли к `find` добавляется `insert`: вставка проходит. После возврата к `find` сервер снова отклоняет запись. Проверка сравнивает полный снимок книг до и после этих действий. [Сценарий MongoDB](mongo.js) · [Протокол Ansible от 24 ноября](evidence/ansible-operations-2026-11-24.txt) · [Контроль сохранности данных](evidence/safety-guards.txt)

![Жизненный цикл сервера и проверка ролевой модели](screenshots/02-lifecycle-and-roles.jpg)

## 3. Резервное копирование и восстановление

```bash
play --tags backup
play --tags restore
```

Первый вызов делает две копии `lab_catalog` подряд и третью копию обеих учебных баз. В прогоне 24 ноября получились три разных каталога:

| Копия | Каталог | Содержимое |
|---|---|---|
| Одна база, первый запуск | `backup.fBxijO` | `books`, `private_notes` |
| Одна база, второй запуск | `backup.vt5O0N` | `books`, `private_notes` |
| Обе базы | `backup.6Yoi9c` | Те же коллекции и `lab_archive.events` |

Для восстановления playbook создал свежую копию. Перед удалением `lab_catalog.books` скрипт проверил манифест, BSON и совпадение текущих книг со снимком. В журнале между удалением и восстановлением есть `Confirmed absent: lab_catalog.books`. После `mongorestore` вернулись **100 документов**, SHA256 их полного упорядоченного содержимого совпал с исходным:

```text
8a76321cb24e91da0a656285c2f7f2cf51cc70efcfaa8047a283515462a77e11
```

Отдельный опыт подтвердил сохранность первой копии после следующих двух. Устаревшую или повреждённую копию команда отклоняет до удаления. При прерывании после удаления ту же проверенную копию можно передать в `lab.sh restore-demo` повторно. На время демонстрации запись в `books` должна быть остановлена. [Вывод Ansible с путями и SHA256](evidence/ansible-operations-2026-11-24.txt) · [Проверка копий](evidence/backups-and-restore.txt) · [Проверка повторного восстановления](evidence/final-restore-guards.json)

![Три независимые копии, удаление коллекции и совпадение контрольной суммы](screenshots/03-backups-and-restore.jpg)

## 4. Мониторинг и нагрузка

Prometheus каждые 5 секунд опрашивает Percona MongoDB Exporter. У экспортера отдельная учётная запись для мониторинга. В Grafana пять панелей:

| Панель | Что можно увидеть |
|---|---|
| Доступность | `mongodb_up = 1`, когда экспортер может подключиться к MongoDB |
| Операции в секунду | Скорости чтения, обновления и других операций по счётчикам `opcounters` |
| Соединения | Число открытых клиентских подключений |
| Резидентная память | Сколько физической памяти занимает процесс MongoDB |
| Сетевой трафик | Суммарную скорость входящих и исходящих данных |

При работающей ВМ дашборд открывается на Mac по адресу [Grafana](http://127.0.0.1:13000/d/mongodb-lab1). Чтобы повторить опыт, нужно дать стенду поработать около 45 секунд в фоне, выполнить следующую команду и оставить ещё 45 секунд на восстановление. [Конфигурация Prometheus](prometheus.yml) · [Запросы панелей](grafana/dashboard.json)

```bash
play --tags load -e load_seconds=90
```

24 ноября нагрузка шла с **20:54:24 до 20:55:54 UTC**. За 90 секунд выполнено **424 396 итераций**. В каждой итерации клиент читает до 20 книг и обновляет одно событие. На графике линии чтения и обновления почти совпали на уровне около 4,7 тыс. операций/с каждая. Число подключений выросло с 2 до 10 и вернулось к 2. Резидентная память выросла примерно с 180 до 188 МиБ. Доступность оставалась равной 1. [Журнал нагрузочного прогона](evidence/ansible-load-2026-11-24.txt)

![Grafana на локальной ВМ, фон, 90 секунд под нагрузкой и восстановление 24 ноября](screenshots/08-grafana-load-2026-11-24.jpg)

Для предыдущего прогона 17 ноября сохранены и исходные ряды Prometheus. Средняя суммарная скорость на устойчивых участках составила 4,26 → 5185,83 → 4,27 операции/с. Для расчёта использованы соответственно 6, 10 и 2 отсчёта. Границы отсчётов UTC: 21:14:38.553–21:15:03.553, 21:15:48.553–21:16:33.553 и 21:17:18.553–21:17:23.553. Переходы на графике занимают несколько отсчётов из-за 30-секундного окна `rate`. [Границы опыта](evidence/load-experiment.json) · [Исходные ряды](evidence/metrics-series.json) · [Панели Grafana](screenshots/06-grafana-overview.jpg) · [Сетевой трафик](screenshots/07-grafana-network.jpg)

Снимки 01–05 показывают сохранённый вывод команд с этой ВМ. Снимки 06–08 сделаны в интерфейсе её Grafana. Для локальной проверки скриптов из корня репозитория выполняются `make test` и `make lint`. Для проверки самого стенда используется `play`.
