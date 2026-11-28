import json
import sys

from pymongo import MongoClient, UpdateOne


settings = json.load(sys.stdin)
with MongoClient(
    settings['host'],
    settings['port'],
    username=settings['user'],
    password=settings['password'],
    authSource='admin',
    serverSelectionTimeoutMS=5000,
) as client:
    inserted = client.lab_catalog.books.bulk_write([
        UpdateOne({'_id': book_id}, {'$setOnInsert': {
            'title': f'Book {book_id}', 'price': book_id * 100,
        }}, upsert=True)
        for book_id in range(100)
    ]).upserted_count
    inserted += int(client.lab_catalog.private_notes.update_one(
        {'_id': 'private'}, {'$setOnInsert': {'text': 'Synthetic private note'}}, upsert=True,
    ).upserted_id is not None)
    inserted += int(client.lab_archive.events.update_one(
        {'_id': 'seed'}, {'$setOnInsert': {'kind': 'seed', 'synthetic': True}}, upsert=True,
    ).upserted_id is not None)
    print(inserted)
