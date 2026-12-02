import os
import re
import secrets
from time import perf_counter

from flask import Flask, Response, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from redis import Redis
from redis.exceptions import RedisError
from werkzeug.exceptions import RequestEntityTooLarge

COOKIE_NAME = "reader_sid"
COOKIE_PATH = "/session"
TTL_SECONDS = 60
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
OPERATIONS = {"POST": "create", "GET": "read", "PUT": "save", "DELETE": "close"}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1024
redis = Redis(
    unix_socket_path=os.getenv("READER_REDIS_SOCKET", "/run/redis/redis-server.sock"),
    socket_connect_timeout=0.5,
    socket_timeout=0.5,
)
requests_total = Counter("reader_requests_total", "HTTP-запросы к сессиям", ("operation", "status"))
request_duration = Histogram(
    "reader_request_duration_seconds",
    "Длительность запроса к сессии",
    buckets=(0.00025, 0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.5, 1),
)


@app.route(COOKIE_PATH, methods=OPERATIONS)
def session():
    if request.method == "HEAD":
        return "", 405, {"Allow": "GET, POST, PUT, DELETE, OPTIONS"}

    started = perf_counter()
    try:
        response = session_response()
    except RedisError:
        response = jsonify(error="Хранилище сессий недоступно")
        response.status_code = 503
    except RequestEntityTooLarge:
        response = invalid_page()

    response.headers["Cache-Control"] = "no-store"
    requests_total.labels(OPERATIONS[request.method], str(response.status_code)).inc()
    request_duration.observe(perf_counter() - started)
    return response


def session_response():
    if request.method == "POST":
        token = secrets.token_urlsafe(32)
        if not redis.set(f"reader:{token}", 1, ex=TTL_SECONDS, nx=True):
            response = jsonify(error="Пожалуйста, повторите создание сессии")
            response.status_code = 503
            return response
        response = page_response(1, status=201)
        response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="Strict", path=COOKIE_PATH)
        return response

    token = request.cookies.get(COOKIE_NAME, "")
    if TOKEN_PATTERN.fullmatch(token) is None:
        return session_missing()
    key = f"reader:{token}"

    if request.method == "GET":
        page = redis.get(key)
        return session_missing() if page is None else page_response(int(page))

    if request.method == "PUT":
        data = request.get_json(silent=True)
        page = data.get("page") if isinstance(data, dict) else None
        if type(page) is not int or not 1 <= page <= 500:
            return invalid_page()
        return page_response(page) if redis.set(key, page, ex=TTL_SECONDS, xx=True) else session_missing()

    if not redis.delete(key):
        return session_missing()
    response = Response(status=204)
    response.delete_cookie(COOKIE_NAME, httponly=True, samesite="Strict", path=COOKIE_PATH)
    return response


def session_missing():
    response = jsonify(error="Сессия не найдена")
    response.status_code = 404
    return response


def invalid_page():
    response = jsonify(error="Укажите целую страницу от 1 до 500")
    response.status_code = 400
    return response


def page_response(page, status=200):
    response = jsonify(page=page)
    response.status_code = status
    return response


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), content_type=CONTENT_TYPE_LATEST)
