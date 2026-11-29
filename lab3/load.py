import argparse
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

from check import CheckError, Client


def run_reader(client, worker, deadline):
    cycles = errors = 0
    first_error = None
    try:
        while monotonic() < deadline:
            page = (worker + cycles) % 500 + 1
            client.cookie = ""
            try:
                client.request("POST", 201, page=1)
                if not client.cookie:
                    raise CheckError("POST /session: отсутствует cookie")
                client.request("PUT", 200, body={"page": page}, page=page)
                client.request("GET", 200, page=page)
                client.request("DELETE", 204)
                if client.cookie:
                    raise CheckError("DELETE /session: ожидалось истечение cookie")
            except CheckError as error:
                errors += 1
                if first_error is None:
                    first_error = str(error)
                sleep(0.1)
            else:
                cycles += 1
    finally:
        client.connection.close()
    return cycles, client.requests, errors, first_error


def main():
    parser = argparse.ArgumentParser(description="Нагрузочная проверка сессий читателя")
    parser.add_argument("--url", default="http://127.0.0.1:18083")
    parser.add_argument("--seconds", type=int, default=90)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if args.seconds <= 0 or args.workers <= 0:
        parser.error("--seconds и --workers должны быть больше нуля")
    try:
        clients = [Client(args.url) for _ in range(args.workers)]
    except ValueError as error:
        parser.error(str(error))

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        started = monotonic()
        deadline = started + args.seconds
        tasks = [pool.submit(run_reader, client, worker, deadline) for worker, client in enumerate(clients)]
        results = [task.result() for task in tasks]
        elapsed = monotonic() - started

    cycles = sum(result[0] for result in results)
    requests = sum(result[1] for result in results)
    errors = sum(result[2] for result in results)
    print(f"Время: {elapsed:.2f} с")
    print(f"Полные циклы: {cycles}")
    print(f"HTTP-запросы: {requests}")
    print(f"Ошибки: {errors}")
    for worker, (_, _, _, first_error) in enumerate(results, start=1):
        if first_error:
            print(f"Операция первого сбоя у клиента {worker}: {first_error}")
    return int(errors > 0 or cycles == 0)


if __name__ == "__main__":
    raise SystemExit(main())
