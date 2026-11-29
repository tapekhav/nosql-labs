# Лабораторная работа № 2. Эксплуатация OpenSearch 3.8

## Цель работы

Развернуть защищённый кластер OpenSearch для JSON-логов Nginx и разграничить права на их запись и чтение. Проследить за переносом индекса с Hot на Warm и измерить, сколько времени проходит до его удаления. По графикам в Grafana проверить, как запросы к Nginx влияют на нагрузку узлов. [Задание курса, лабораторная № 2](https://docs.google.com/document/d/1_-kuxjBYXiLoZJncgYO_IPvxGk0lp4OTlza0rQ_OXZA/edit)

## Стенд и инструменты

На Mac с Apple Silicon я развернул в Lima две виртуальные машины с Ubuntu 24.04.4 LTS. Каждой выделил 2 vCPU, 3 ГиБ памяти и диск на 16 ГиБ. IP-адреса обеих ВМ в сети `lima:user-v2` Ansible получает по SSH и подставляет в сертификаты и настройки кластера. [Инвентарь](inventory.yml) · [Плейбук](site.yml)

| Узел | IP-адрес в этом запуске | Что на нём работает |
|---|---|---|
| `os-hot` | `192.168.104.1` | OpenSearch принимает новые документы. На этой же ВМ работают Dashboards, Nginx и Fluent Bit. |
| `os-warm` | `192.168.104.3` | Второй узел OpenSearch хранит шарды после ротации. Здесь же установлены Prometheus и Grafana. |

Оба узла хранят данные (`data`) и участвуют в выборах управляющего узла (`cluster_manager`). В кластере из двух узлов для выборов нужны обе ВМ. У каждого индекса потока один первичный шард и ноль реплик. OpenSearch размещает шард на узле с нужным значением атрибута `temp`. Через `_cat/shards` я проверял, где шард находился до и после ротации.

<details>
<summary>Как подготовить стенд на Mac с Apple Silicon</summary>

Для первого запуска нужны Lima и uv. Команды ниже выполняются из корня репозитория. Сначала запустите ВМ для Hot, затем ВМ для Warm в той же сети.

```bash
limactl start --name=nosql-lab2-hot --vm-type=vz --cpus=2 --memory=3 --disk=16 \
  --network=lima:user-v2 --containerd=none --mount-none \
  --port-forward=15602:5601 --port-forward=18082:8080 --yes template:ubuntu-24.04
limactl start --name=nosql-lab2-warm --vm-type=vz --cpus=2 --memory=3 --disk=16 \
  --network=lima:user-v2 --containerd=none --mount-none \
  --port-forward=13002:3000 --port-forward=19092:9090 --yes template:ubuntu-24.04
cd lab2
test -x ~/.local/share/nosql-labs/controller/bin/python || uv venv --python 3.13 ~/.local/share/nosql-labs/controller
source ~/.local/share/nosql-labs/controller/bin/activate
uv pip install 'ansible-core~=2.20.0'
```

Ansible читает пароли из зашифрованного файла вне репозитория. При подготовке нового стенда один раз зашифруйте шаблон и заполните его в редакторе Vault. Для каждого из пяти полей задайте свой пароль длиной от 12 символов. [Шаблон Vault](vault.example.yml)

```bash
export LAB2_VAULT="$HOME/.config/nosql-labs/lab2-vault.yml"
mkdir -p "$(dirname "$LAB2_VAULT")"
test -e "$LAB2_VAULT" || ansible-vault encrypt --output "$LAB2_VAULT" vault.example.yml
ansible-vault edit "$LAB2_VAULT"
```

</details>

## Ход работы

### 1. Установка OpenSearch и настройка TLS

Плейбук я запустил с Mac из каталога лабораторной. Первая команда устанавливает службы и проверяет доставку логов, права пользователей и сбор метрик. Вторая позволяет отдельно повторить проверку логов и прав. Если путь к файлу с паролем Vault задан в `ANSIBLE_VAULT_PASSWORD_FILE`, флаг `--ask-vault-pass` можно опустить.

```bash
ansible-playbook site.yml --ask-vault-pass
ansible-playbook site.yml --tags checks --ask-vault-pass
```

Перед установкой Ansible проверил отделённые подписи пакетов OpenSearch и Dashboards 3.8.0. Сертификаты для межузловых соединений и REST API подписал один локальный центр сертификации (CA). У каждого узла свой ключ, а в сертификате указаны DNS-имя и IP-адрес. Dashboards подключается к кластеру под технической учётной записью. При административных запросах Ansible предъявляет отдельный клиентский сертификат. [Конфигурация OpenSearch](roles/opensearch/templates/opensearch.yml.j2) · [Конфигурация Dashboards](roles/opensearch/templates/opensearch_dashboards.yml.j2)

С Hot я подключился через OpenSSL к транспортному порту `9300` на Warm. Соединение установилось по TLS 1.3. Для сертификата `CN=os-warm` проверка цепочки и IP-адреса вернула `Verification: OK`. По HTTPS на порту `9200` я запросил `_nodes`. Оба узла сообщили версию 3.8.0. Имена и атрибуты узлов в ответе совпали с настройками (`os-hot / hot` и `os-warm / warm`). При обращении к REST API без учётных данных OpenSearch вернул HTTP 401.

Для проверки Dashboards я скопировал с Hot открытый сертификат CA на Mac и передал его `curl`. По пути `/api/status` получил HTTP 200, версию 3.8.0 и `overall.state = green`. Чтобы открыть Dashboards по HTTPS в браузере, добавьте учебный CA в доверенные. [OpenSearch Dashboards на стенде](https://localhost:15602/)

```bash
limactl shell nosql-lab2-hot -- sudo cat /etc/opensearch/certs/root-ca.pem > "$HOME/.config/nosql-labs/lab2-ca.crt"
curl --cacert "$HOME/.config/nosql-labs/lab2-ca.crt" https://localhost:15602/api/status
```

### 2. Пользователи и роли

Для каждого из трёх пользователей я создал отдельную роль. Fluent Bit отправляет логи под `lab_writer`, Prometheus опрашивает оба узла под `lab_monitor`. Ansible проверял права по HTTPS с паролем каждого пользователя. Для проверки ограничений плейбук создал временный индекс, имя которого не попадало под маску `logs*`. [Права ролей](roles/rbac/vars/main.yml) · [Проверки доступа](roles/logs/tasks/checks.yml)

| Пользователь | Что удалось сделать | Какие запросы вернули HTTP 403 |
|---|---|---|
| `lab_writer` | Создал документ в `logs` (HTTP 201). Fluent Bit отправил пакет логов под этой же учётной записью. | Поиск в `logs`, запись в посторонний индекс |
| `lab_reader` | Нашёл документ в `logs` (HTTP 200). Роль разрешает чтение индексов `logs*`. | Запись в `logs`, поиск в постороннем индексе, чтение метрик |
| `lab_monitor` | Получил HTTP 200 от `_cluster/health`, `_nodes/stats` и `_prometheus/metrics`. | Поиск в `logs`, чтение очереди `_cluster/pending_tasks` |

У `lab_monitor` пять кластерных разрешений. Три нужны для запросов из таблицы. Ещё два позволяют экспортёру получить сведения об узлах и прочитать текущее состояние кластера. Прав на индексы у этой роли нет.

### 3. Сбор логов Nginx и управление индексами

Для каждого запроса Nginx записывает время, HTTP-метод, путь, код ответа, размер тела ответа и время обработки. Fluent Bit читает журнал построчно, разбирает JSON и запоминает позицию в файле. Документы он отправляет по HTTPS в поток `logs` операцией `create`. В шаблоне потока я задал полю `@timestamp` тип `date`, а для пути выбрал `keyword`, чтобы искать по точному совпадению. Код ответа, размер и длительность хранятся как числа. [Nginx](roles/logs/files/nginx.conf) · [Fluent Bit](roles/logs/files/fluent-bit.conf) · [Шаблон потока](roles/logs/files/template.yml)

С Mac я выполнил `curl http://localhost:18082/catalog/42`. Nginx ответил `Nginx / OpenSearch lab 2` и записал запрос в журнал.

```json
{"@timestamp":"2026-11-29T01:39:31+03:00","method":"GET","path":"/catalog/42","status":200,"bytes":25,"request_time":0.000}
```

В Dashboards я вошёл под `lab_reader` и нашёл по этому пути один документ в индексе `.ds-logs-000002`. Время запроса, код 200 и размер ответа 25 байт совпали с записью Nginx. Чтобы повторить проверку, запросите новый путь и найдите его до удаления индекса.

![Запрос читателя в Dashboards и найденный документ Nginx](images/dashboards-logs.png)

Новые логи поступают в активный индекс на Hot. В политике Index State Management (ISM) я задал два порога ротации непустого индекса. Если первичные шарды заняли 1 МБ или с создания индекса прошла 1 минута, при очередной проверке ISM переключает запись на следующее поколение. После ротации политика задаёт прежнему индексу `require.temp=warm` и ждёт переноса шарда. Удалить индекс можно через 10 минут после его создания. Планировщик проверяет состояние раз в минуту, а перенос и удаление выполняет в разные проходы. [Политика ISM](roles/logs/files/policy.yml)

29 ноября 2026 года я проследил за индексом `.ds-logs-000001` от создания до удаления. Время ротации и удаления взял из истории ISM, а положение первичного шарда проверял через `_cat/shards`.

| Время, МСК | Что произошло |
|---|---|
| 01:37:19 | OpenSearch создал `.ds-logs-000001`. При первом опросе первичный шард находился на `os-hot`. |
| 01:39:21 | ISM подтвердил ротацию. Запись уже шла в `.ds-logs-000002` на Hot. В первом шарде было 2 документа, он занимал 6 171 байт. Сработал порог возраста. |
| 01:41:26 | Шард `000001` уже находился на `os-warm`. Новые логи по-прежнему поступали на `os-hot`. |
| 01:47:21 | Возраст индекса превысил 10 минут. ISM зарегистрировал переход к удалению. |
| 01:48:21 | В истории ISM появилась запись `Successfully deleted index`. Запрос `HEAD /.ds-logs-000001` вернул HTTP 404. В потоке `logs` к этому времени был активен шестой индекс. |

Чтобы проверить порог размера, я отправил в Nginx 200 запросов с разными длинными путями. Индекс `.ds-logs-000005` появился в 01:45:22 МСК, а в 01:45:47 его первичный шард занимал 1 246 338 байт. Переключение поколений я оставил под управлением ISM. Пробный запрос `POST /logs/_rollover?dry_run=true` показал, какие условия уже выполнены. OpenSearch вернул `max_size: 1mb = true` и `max_age: 1m = false`.

Для наблюдения за ротацией по возрасту запустите в одном терминале на Mac цикл запросов к Nginx. Он отправляет запрос с новым путём каждые пять секунд.

```bash
for i in $(seq 1 150)
do
  curl -fsS "http://localhost:18082/catalog/$i" -o /dev/null
  sleep 5
done
```

Во втором терминале откройте оболочку Hot. Три запроса к OpenSearch покажут текущее поколение потока, размещение шардов и действие, которое выполняет ISM.

```bash
limactl shell nosql-lab2-hot
os_get() {
  sudo curl --fail --silent --show-error --cacert /etc/opensearch/certs/root-ca.pem \
    --cert /etc/opensearch/certs/admin.pem --key /etc/opensearch/certs/admin-key.pem \
    "https://127.0.0.1:9200$1"
}
os_get '/_data_stream/logs?pretty'
os_get '/_cat/shards/.ds-logs-*?v&h=index,node,state,docs,store'
os_get '/_plugins/_ism/explain/.ds-logs-*?pretty'
exit
```

### 4. Мониторинг и нагрузка

На оба узла я установил плагин `prometheus-exporter` версии 3.8.0.0. Prometheus 2.45.3 каждые 10 секунд опрашивает `/_prometheus/metrics` по HTTPS. Он проверяет сертификат по учебному CA и добавляет к каждому ряду метку с именем узла. При проверке обе цели были `UP`. Grafana 13.3.1 загружает дашборд из репозитория. На Mac его можно открыть через порт 13002. [Настройки сбора](roles/monitoring/templates/prometheus.yml.j2) · [Дашборд](roles/monitoring/files/grafana-dashboard.json) · [Открыть Grafana на стенде](http://localhost:13002/d/opensearch-lab2/opensearch-lab-2)

Статус кластера на верхней панели был `Green`. Рядом Grafana показывала `2` узла и `0` неназначенных шардов. На нижних графиках я сравнивал долю занятой кучи JVM, загрузку CPU и скорость индексации на Hot и Warm. Скорость индексации считал для каждого узла по минутному `rate`.

![Состояние кластера, память JVM, CPU и скорость индексации на обоих узлах в Grafana](images/grafana.png)

## Выводы

При повторном запуске `ansible-playbook site.yml` на обеих ВМ я получил `failed=0` и `unreachable=0`. На Hot Ansible отметил как `changed` создание и удаление временного индекса для проверки прав. На Warm изменений не было.

Первый индекс прожил 11 минут 2 секунды. От перехода в состояние `delete` до фактического удаления прошёл один цикл планировщика. Пятому индексу на момент пробной проверки было всего 25 секунд, а его первичный шард уже превысил порог в 1 МБ.

Все шесть запросов панелей Grafana вернули значения. После серии запросов к Nginx скорость индексации на Hot поднялась примерно до 5,8 операции/с. В этот показатель входят и записи в служебные индексы.
