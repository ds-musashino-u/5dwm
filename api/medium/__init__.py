import math
import json
import logging
import os
from datetime import datetime, timezone
from urllib.request import urlopen, Request
from sqlalchemy import create_engine, desc
from sqlalchemy.exc import DataError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from shared.auth import matches_user_identifier, verify_api_request
from shared.models import Media, MediaFile, MediaData, MediaFileEx, MediaDataEx, ImageVector

import azure.functions as func


engine = create_engine(os.environ['POSTGRESQL_CONNECTION_URL'], connect_args={
                       'sslmode': 'require'}, pool_recycle=60)


def main(req: func.HttpRequest) -> func.HttpResponse:
    try:
        if req.method in ('DELETE', 'PUT'):
            identity = verify_api_request(req.headers.get('X-Authorization'))
            
            if identity is None:
                return func.HttpResponse(status_code=401, mimetype='', charset='')

            token, claims = identity
            permission = 'delete:all' if req.method == 'DELETE' else 'update:all'
            can_manage_all = permission in claims.get('permissions', [])

        id = int(req.route_params.get('id'))
        Session = sessionmaker(bind=engine)

        if req.method == 'DELETE':
            session = Session()

            try:
                media = session.query(Media).filter(Media.id == id).with_for_update().one_or_none()

                if media is None:
                    return func.HttpResponse(status_code=404, mimetype='', charset='')

                if not can_manage_all and not matches_user_identifier(media.username, token, claims):
                    return func.HttpResponse(status_code=403, mimetype='', charset='')

                item = {
                    'id': media.id,
                    'url': media.url,
                    'type': media.type,
                    'categories': media.categories,
                    'address': media.address,
                    'description': media.description,
                    'username': media.username,
                    'location': {'type': 'Point', 'coordinates': [media.longitude, media.latitude]},
                    'collection': media.collection,
                    'created_at': media.created_at.strftime('%Y-%m-%dT%H:%M:%SZ')
                }

                if media.type.startswith('image'):
                    session.query(ImageVector).filter(ImageVector.id == id).delete(synchronize_session=False)

                elif media.type.endswith('csv'):
                    media_file = session.query(MediaFile).filter(MediaFile.media_id == id).one_or_none()
                    extended = media_file is None

                    if extended:
                        media_file = session.query(MediaFileEx).filter(MediaFileEx.media_id == id).one_or_none()

                    if media_file is not None:
                        data_model = MediaDataEx if extended else MediaData
                        query = session.query(data_model).filter(data_model.file_id == media_file.id)
                        data_items = []

                        for media_data in query.yield_per(100):
                            values = (
                                [None if value is None or math.isnan(value) else value for value in media_data.values]
                                if extended else [media_data.value]
                            )
                            data_items.append({
                                'id': media_data.id,
                                'values': values,
                                'time': media_data.time.strftime('%Y-%m-%dT%H:%M:%SZ'),
                                'address': media_data.address,
                                'location': {'type': 'Point', 'coordinates': [media_data.longitude, media_data.latitude]}
                            })

                        item['data'] = {'types': media_file.types if extended else [], 'items': data_items}
                        query.delete(synchronize_session=False)
                        session.delete(media_file)
                        session.flush()

                response_body = json.dumps(item)
                session.delete(media)
                session.commit()

                return func.HttpResponse(response_body, status_code=200, mimetype='application/json', charset='utf-8')

            except Exception:
                session.rollback()

                raise

            finally:
                session.close()

        elif req.method == 'PUT':
            if req.headers.get('Content-Type') == 'application/json':
                data = req.get_json()
                url = data.get('url')
                mimetype = data.get('type')
                categories = data.get('categories')
                address = data.get('address')
                description = data.get('description')
                location = data.get('location')
                collection = data.get('collection')
                created_at = data.get('created_at')
                session = Session()

                try:
                    media = session.query(Media).filter(Media.id == id).with_for_update().one_or_none()

                    if media is None:
                        return func.HttpResponse(status_code=404, mimetype='', charset='')

                    if not can_manage_all and not matches_user_identifier(media.username, token, claims):
                        return func.HttpResponse(status_code=403, mimetype='', charset='')

                    csv_items = None
                    media_type = media.type if mimetype is None else mimetype

                    if 'data' in data and media_type.endswith('csv'):
                        csv_items = {}

                        for data_item in data['data']['items']:
                            row_id = int(data_item['id'])

                            if row_id in csv_items:
                                return func.HttpResponse(status_code=400, mimetype='', charset='')

                            csv_items[row_id] = data_item

                    if url is not None:
                        media.url = url

                    if mimetype is not None:
                        media.type = mimetype

                    if categories is not None:
                        media.categories = categories

                    if address is not None:
                        media.address = address

                    if description is not None:
                        media.description = description

                    if location is not None:
                        media.longitude = location['coordinates'][0]
                        media.latitude = location['coordinates'][1]

                    media.collection = collection

                    if created_at is not None:
                        media.created_at = datetime.fromisoformat(
                            created_at.replace('Z', '+00:00'))

                    session.flush()
                    session.refresh(media)
                    item = {
                        'id': media.id,
                        'url': media.url,
                        'type': media.type,
                        'categories': media.categories,
                        'address': media.address,
                        'description': media.description,
                        'username': media.username,
                        'location': {'type': 'Point', 'coordinates': [media.longitude, media.latitude]},
                        'collection': media.collection,
                        'created_at': media.created_at.strftime('%Y-%m-%dT%H:%M:%SZ')
                    }

                    if csv_items is not None:
                        media_file = session.query(MediaFile).filter(MediaFile.media_id == id).one_or_none()

                        if media_file is None:
                            media_file = session.query(MediaFileEx).filter(MediaFileEx.media_id == id).one_or_none()

                            if media_file is not None:
                                updated_at = data.get('updated_at')
                                
                                media_file.filename = media.url
                                media_file.categories = categories
                                media_file.description = description
                                media_file.username = media.username

                                if 'types' in data['data'] and len(data['data']['types']) > 0:
                                    media_file.types = data['data']['types']

                                if updated_at is None:
                                    media_file.updated_at = datetime.now(timezone.utc)
                                else:
                                    media_file.updated_at = updated_at

                                session.query(MediaDataEx).filter(MediaDataEx.file_id == media_file.id).delete(synchronize_session=False)

                                data_items = []

                                for row_id, data_item in csv_items.items():
                                    media_data = MediaDataEx()
                                    media_data.id = row_id
                                    media_data.file_id = media_file.id
                                    media_data.values = list(map(lambda x: float('nan') if x is None else x, data_item['values']))
                                    media_data.time = datetime.fromisoformat(data_item['time'].replace('Z', '+00:00'))
                                    media_data.address = data_item['address'] if 'address' in data_item else ''
                                    media_data.longitude = data_item['location']['coordinates'][0]
                                    media_data.latitude = data_item['location']['coordinates'][1]
                                    session.add(media_data)
                                    data_items.append({
                                        'id': media_data.id,
                                        'values': list(map(lambda x: None if math.isnan(x) else x, media_data.values)),
                                        'time': media_data.time.strftime('%Y-%m-%dT%H:%M:%SZ'),
                                        'address': media_data.address,
                                        'location': {'type': 'Point', 'coordinates': [media_data.longitude, media_data.latitude]}
                                    })

                                item['data'] = {'types': media_file.types, 'items': data_items}

                        else:
                            updated_at = data.get('updated_at')

                            media_file.filename = media.url
                            media_file.categories = categories
                            media_file.description = description
                            media_file.username = media.username

                            if updated_at is None:
                                media_file.updated_at = datetime.now(timezone.utc)
                            else:
                                media_file.updated_at = updated_at

                            session.query(MediaData).filter(MediaData.file_id == media_file.id).delete(synchronize_session=False)

                            data_items = []

                            for row_id, data_item in csv_items.items():
                                media_data = MediaData()
                                media_data.id = row_id
                                media_data.file_id = media_file.id
                                media_data.value = data_item['values'][0]
                                media_data.time = datetime.fromisoformat(data_item['time'].replace('Z', '+00:00'))
                                media_data.address = data_item['address'] if 'address' in data_item else ''
                                media_data.longitude = data_item['location']['coordinates'][0]
                                media_data.latitude = data_item['location']['coordinates'][1]
                                session.add(media_data)
                                data_items.append({
                                    'id': media_data.id,
                                    'values': [media_data.value],
                                    'time': media_data.time.strftime('%Y-%m-%dT%H:%M:%SZ'),
                                    'address': media_data.address,
                                    'location': {'type': 'Point', 'coordinates': [media_data.longitude, media_data.latitude]}
                                })

                            item['data'] = {'types': [], 'items': data_items}

                    response_body = json.dumps(item)
                    session.commit()

                    return func.HttpResponse(response_body, status_code=200, mimetype='application/json', charset='utf-8')

                except Exception:
                    session.rollback()

                    raise

                finally:
                    session.close()

            else:
                return func.HttpResponse(status_code=400, mimetype='', charset='')

        else:
            session = Session()

            try:
                media = session.query(Media).filter(Media.id == id).one_or_none()

                if media is not None:
                    item = {
                        'id': media.id,
                        'url': media.url,
                        'type': media.type,
                        'categories': media.categories,
                        'address': media.address,
                        'description': media.description,
                        'username': media.username,
                        'location': {'type': 'Point', 'coordinates': [media.longitude, media.latitude]},
                        'collection': media.collection,
                        'created_at': media.created_at.strftime('%Y-%m-%dT%H:%M:%SZ')
                    }

                    if media.type.endswith('csv'):
                        media_file = session.query(MediaFile).filter(
                            MediaFile.media_id == id).one_or_none()

                        if media_file is None:
                            media_file = session.query(MediaFileEx).filter(MediaFileEx.media_id == id).one_or_none()

                            if media_file is not None:
                                limit = 100
                                query = session.query(MediaDataEx).filter(MediaDataEx.file_id == media_file.id)
                                count = float(query.count())
                                query = query.limit(limit)
                                data_items = []
                                
                                for i in range(math.ceil(count / limit)):
                                    for media_data in query.offset(i * limit).all():
                                        data_items.append({
                                            'id': media_data.id,
                                            'values': list(map(lambda x: None if math.isnan(x) else x, media_data.values)),
                                            'time': media_data.time.strftime('%Y-%m-%dT%H:%M:%SZ'),
                                            'address': media_data.address,
                                            'location': {'type': 'Point', 'coordinates': [media_data.longitude, media_data.latitude]}
                                        })

                                item['data'] = {'types': media_file.types, 'items': data_items}

                        else:
                            limit = 100
                            query = session.query(MediaData).filter(MediaData.file_id == media_file.id)
                            count = float(query.count())
                            query = query.limit(limit)
                            data_items = []

                            for i in range(math.ceil(count / limit)):
                                for media_data in query.offset(i * limit).all():
                                    data_items.append({
                                        'id': media_data.id,
                                        'values': [media_data.value],
                                        'time': media_data.time.strftime('%Y-%m-%dT%H:%M:%SZ'),
                                        'address': media_data.address,
                                        'location': {'type': 'Point', 'coordinates': [media_data.longitude, media_data.latitude]}
                                    })

                            item['data'] = {'types': [], 'items': data_items}

                    return func.HttpResponse(json.dumps(item), status_code=200, mimetype='application/json', charset='utf-8')

                return func.HttpResponse(status_code=404, mimetype='', charset='')

            finally:
                session.close()

    except DataError:
        if req.method == 'PUT':
            return func.HttpResponse(status_code=400, mimetype='', charset='')

        return func.HttpResponse(status_code=500, mimetype='', charset='')
    except SQLAlchemyError:
        return func.HttpResponse(status_code=500, mimetype='', charset='')
    except Exception as e:
        logging.error(f'{e}')

        return func.HttpResponse(json.dumps({
            'error': {
                'message': str(e),
                'type': type(e).__name__}
        }),
            status_code=400,
            mimetype='application/json',
            charset='utf-8')
