import argparse
import http.client
import json
from http.cookies import CookieError, SimpleCookie
from time import sleep
from urllib.parse import urlsplit

COOKIE_NAME = "reader_sid"


class CheckError(Exception):
    pass


class Client:
    def __init__(self, url):
        address = urlsplit(url)
        if (
            address.scheme != "http"
            or not address.hostname
            or address.username is not None
            or address.path not in ("", "/")
            or address.query
            or address.fragment
        ):
            raise ValueError("ожидался базовый HTTP URL, например http://127.0.0.1:18083")
        self.connection = http.client.HTTPConnection(address.hostname, address.port, timeout=3)
        self.cookie = ""
        self.requests = 0

    def request(self, method, status, *, page=None, body=None, path="/session"):
        headers = {}
        if self.cookie and path == "/session":
            headers["Cookie"] = f"{COOKIE_NAME}={self.cookie}"
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body)
        self.requests += 1
        try:
            self.connection.request(method, path, body, headers)
            response = self.connection.getresponse()
            data = response.read()
        except (OSError, http.client.HTTPException) as error:
            self.connection.close()
            raise CheckError(f"{method} {path}: {type(error).__name__}") from None

        if response.status != status:
            raise CheckError(f"{method} {path}: ожидался HTTP {status}, получен HTTP {response.status}")

        for header, value in response.getheaders():
            if header.lower() == "set-cookie":
                try:
                    cookie = SimpleCookie(value).get(COOKIE_NAME)
                except CookieError:
                    raise CheckError(f"{method} {path}: неверный формат cookie") from None
                if cookie is not None:
                    if (
                        cookie["path"] != "/session"
                        or cookie["samesite"].lower() != "strict"
                        or not cookie["httponly"]
                    ):
                        raise CheckError(f"{method} {path}: неверные атрибуты cookie")
                    self.cookie = "" if cookie["max-age"] == "0" else cookie.value

        if page is not None:
            try:
                result = json.loads(data)
            except ValueError:
                raise CheckError(f"{method} {path}: ожидался JSON") from None
            if not isinstance(result, dict) or type(result.get("page")) is not int or result["page"] != page:
                raise CheckError(f"{method} {path}: неверная страница, ожидалась {page}")
        return data


def check(url, ttl, skip_expiry):
    first, second = Client(url), Client(url)
    try:
        first.request("GET", 404)
        first.request("POST", 201, page=1)
        second.request("POST", 201, page=1)
        if not first.cookie or not second.cookie or first.cookie == second.cookie:
            raise CheckError("POST /session: ожидались две разные cookie")

        first.request("PUT", 200, body={"page": 42}, page=42)
        first.request("GET", 200, page=42)
        second.request("GET", 200, page=1)

        for invalid in ({}, {"page": True}, {"page": 0}, {"page": 501}, {"page": 1.5}, {"page": "42"}, [42]):
            first.request("PUT", 400, body=invalid)
        first.request("GET", 200, page=42)

        closed_cookie = first.cookie
        first.request("DELETE", 204)
        if first.cookie:
            raise CheckError("DELETE /session: ожидалось истечение cookie")
        first.cookie = closed_cookie
        first.request("GET", 404)
        first.request("PUT", 404, body={"page": 12})
        first.request("DELETE", 404)
        second.request("GET", 200, page=1)
        second.request("DELETE", 204)

        if not skip_expiry:
            first.request("POST", 201, page=1)
            second.request("POST", 201, page=1)
            first.connection.close()
            second.connection.close()
            sleep(ttl * 0.5)
            first.request("GET", 200, page=1)
            second.request("PUT", 200, body={"page": 85}, page=85)
            first.connection.close()
            second.connection.close()
            # Исходный TTL истёк с запасом, продлённая сессия ещё доступна.
            sleep(ttl * 0.6)
            first.request("GET", 404)
            first.request("PUT", 404, body={"page": 12})
            first.request("DELETE", 404)
            second.request("GET", 200, page=85)
            second.request("DELETE", 204)

        metrics = first.request("GET", 200, path="/metrics")
        for metric in (b"reader_requests_total", b"reader_request_duration_seconds_bucket"):
            if metric not in metrics:
                raise CheckError(f"GET /metrics: отсутствует {metric.decode()}")
    finally:
        first.connection.close()
        second.connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Функциональная проверка сессий читателя")
    parser.add_argument("--url", default="http://127.0.0.1:18083")
    parser.add_argument("--ttl", type=int, default=60, help="TTL стенда в секундах")
    parser.add_argument("--skip-expiry", action="store_true", help="выполнить быструю проверку без ожидания TTL")
    args = parser.parse_args()
    if args.ttl <= 0:
        parser.error("--ttl должен быть больше нуля")
    try:
        check(args.url, args.ttl, args.skip_expiry)
    except (CheckError, ValueError) as error:
        raise SystemExit(str(error)) from None
    print("Функциональная проверка пройдена" + (" без ожидания TTL" if args.skip_expiry else ", включая истечение и продление TTL"))
