import json
import logging
import os
from datetime import datetime, timezone
from urllib.request import urlopen, Request
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from shared.auth import verify_api_request
from shared.models import Category

import azure.functions as func


engine = create_engine(os.environ['POSTGRESQL_CONNECTION_URL'], connect_args={
                       'sslmode': 'require'}, pool_recycle=60)


def main(req: func.HttpRequest) -> func.HttpResponse:
    try:
        if req.method in ('DELETE', 'PUT'):
            permission = 'delete:all' if req.method == 'DELETE' else 'update:all'
            
            if verify_api_request(req.headers.get('X-Authorization'), permission) is None:
                return func.HttpResponse(status_code=401, mimetype='', charset='')

        id = int(req.route_params.get('id'))
        Session = sessionmaker(bind=engine)

        if req.method == 'DELETE':
            session = Session()

            try:
                category = session.query(Category).filter(
                    Category.id == id).one()

                session.delete(category)
                session.commit()

                return func.HttpResponse(json.dumps({
                    'id': category.id,
                    'name': category.name,
                    'updated_at': category.updated_at.strftime('%Y-%m-%dT%H:%M:%SZ')
                }), status_code=200, mimetype='application/json', charset='utf-8')

            except Exception as e:
                session.rollback()

                raise e

            finally:
                session.close()

        elif req.method == 'PUT':
            if req.headers.get('Content-Type') == 'application/json':
                name = req.get_json()['name']
                session = Session()

                try:
                    category = session.query(Category).filter(
                        Category.id == id).one()
                    category.name = name
                    category.updated_at = datetime.now(timezone.utc)

                    session.commit()

                    return func.HttpResponse(json.dumps({
                        'id': category.id,
                        'name': category.name,
                        'updated_at': category.updated_at.strftime('%Y-%m-%dT%H:%M:%SZ')
                    }), status_code=200, mimetype='application/json', charset='utf-8')

                except Exception as e:
                    session.rollback()

                    raise e

                finally:
                    session.close()

            else:
                return func.HttpResponse(status_code=400, mimetype='', charset='')

        else:
            session = Session()

            try:
                category = session.query(Category).filter(
                    Category.id == id).one_or_none()

                if category is not None:
                    category = {
                        'id': category.id,
                        'name': category.name,
                        'updated_at': category.updated_at.strftime('%Y-%m-%dT%H:%M:%SZ')
                    }

                return func.HttpResponse(json.dumps(category), status_code=200, mimetype='application/json', charset='utf-8')

            finally:
                session.close()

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
