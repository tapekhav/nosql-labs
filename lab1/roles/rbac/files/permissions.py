import json
import sys
from uuid import uuid4

from pymongo import MongoClient
from pymongo.errors import OperationFailure


settings = json.load(sys.stdin)


def connect(account, database):
    return MongoClient(
        settings['host'],
        settings['port'],
        username=settings['admin_user'] if account == 'admin' else f'lab_{account}',
        password=settings[account],
        authSource=database,
        serverSelectionTimeoutMS=5000,
    )


def denied(operation):
    try:
        operation()
    except OperationFailure as error:
        if error.code == 13:
            return
        raise
    raise RuntimeError('Expected MongoDB Unauthorized (13)')


probe = {'_id': str(uuid4()), 'synthetic': True}
probe_id = {'_id': probe['_id']}
book = {'_id': 0}
book_resource = {'db': 'lab_catalog', 'collection': 'books'}
read_only = [{'resource': book_resource, 'actions': ['find']}]

with connect('admin', 'admin') as admin, connect('reader', 'lab_catalog') as reader:
    catalog = admin.lab_catalog
    books = reader.lab_catalog.books
    privileges = catalog.command('rolesInfo', 'books_reader', showPrivileges=True)['roles'][0]['privileges']
    assert privileges == read_only, 'Run the base role configuration before this demonstration'
    assert books.find_one(book) is not None
    denied(reader.lab_catalog.private_notes.find_one)
    denied(lambda: books.insert_one(probe))

    catalog.command('revokeRolesFromUser', 'lab_reader', roles=['books_reader'])
    try:
        with connect('reader', 'lab_catalog') as revoked:
            denied(lambda: revoked.lab_catalog.books.find_one(book))
    finally:
        catalog.command('grantRolesToUser', 'lab_reader', roles=['books_reader'])

    with connect('reader', 'lab_catalog') as reassigned:
        assert reassigned.lab_catalog.books.find_one(book) is not None

    try:
        catalog.command('updateRole', 'books_reader', privileges=[{
            'resource': book_resource, 'actions': ['find', 'insert'],
        }])
        with connect('reader', 'lab_catalog') as widened:
            assert widened.lab_catalog.books.insert_one(probe).inserted_id == probe['_id']
    finally:
        catalog.command('updateRole', 'books_reader', privileges=read_only)
        catalog.books.delete_one(probe_id)

    with connect('reader', 'lab_catalog') as narrowed:
        denied(lambda: narrowed.lab_catalog.books.insert_one(probe))

    with connect('writer', 'lab_archive') as writer:
        events = writer.lab_archive.events
        try:
            assert events.insert_one(probe).inserted_id == probe['_id']
            assert events.find_one(probe_id) == probe
            assert events.update_one(probe_id, {'$set': {'kind': 'updated'}}).modified_count == 1
            assert events.find_one(probe_id)['kind'] == 'updated'
            assert events.delete_one(probe_id).deleted_count == 1
        finally:
            admin.lab_archive.events.delete_one(probe_id)
        denied(lambda: writer.lab_catalog.books.find_one(book))

with connect('temporary', 'lab_catalog') as temporary:
    assert temporary.lab_catalog.books.find_one(book) is not None
