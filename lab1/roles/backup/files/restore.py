import hashlib
import json
import re
import sys

from bson import encode, json_util
from pymongo import MongoClient


def snapshot(collection):
    names = collection.database.list_collection_names(filter={'name': collection.name})
    if collection.name not in names:
        raise RuntimeError('Expected a materialized collection')
    digest = hashlib.sha256()
    count = 0
    for document in collection.find().sort('_id', 1):
        digest.update(encode(document))
        count += 1
    return {
        'count': count,
        'sha256': digest.hexdigest(),
        'indexes': json_util.dumps(collection.index_information(), sort_keys=True),
        'options': json_util.dumps(collection.options(), sort_keys=True),
    }


settings = json.load(sys.stdin)
if not re.fullmatch(r'restore_books_\d{8}T\d{6}Z_one_[A-Za-z0-9_]+', settings['stage']):
    raise ValueError('Unexpected staging collection name')
with MongoClient(
    settings['host'],
    settings['port'],
    username=settings['user'],
    password=settings['password'],
    authSource='admin',
    serverSelectionTimeoutMS=5000,
) as client:
    catalog = client.lab_catalog
    staged = catalog[settings['stage']]
    current = {'books': snapshot(catalog.books), 'private_notes': snapshot(catalog.private_notes)}

    if sys.argv[1] == 'drop':
        # shortcut: run restore with book writes paused, add coordinated maintenance for concurrent writers.
        if current['books']['count'] < 100 or catalog.books.find_one({'_id': 0}) is None:
            raise RuntimeError('Expected the seeded books baseline')
        if current['books'] != snapshot(staged):
            raise RuntimeError('Archive and original collection differ')
        catalog.books.drop()
        if catalog.list_collection_names(filter={'name': 'books'}):
            raise RuntimeError('books still exists')
        print(json.dumps(current))
    elif sys.argv[1] == 'verify':
        if current != settings['before']:
            raise RuntimeError('Restored data or private notes differ')
        if current['books'] != snapshot(staged):
            raise RuntimeError('The recovery collection differs')
        staged.drop()
    else:
        raise ValueError('Unknown restore phase')
