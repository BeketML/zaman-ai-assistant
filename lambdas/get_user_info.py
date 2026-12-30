import json
import boto3
import uuid
import logging
from datetime import datetime
import os 
from typing import List, Dict
from datetime import timedelta
from decimal import Decimal
import re
from typing import Optional, Tuple
from boto3.dynamodb.conditions import Key, Attr

REGION = "eu-central-1"


logger = logging.getLogger()
logger.setLevel(logging.INFO)
dynamodb = boto3.resource('dynamodb', region_name=REGION)
table_users_bad_habits = dynamodb.Table('user_info')



def lambda_handler(event, context):
    """
    Lambda функция для получения bad habits пользователя из таблицы users_bad_habits
    Входные параметры: user_id
    """
    try:
        # Получаем user_id из event - поддерживаем разные форматы
        user_id = None
        
        # Сначала проверяем прямой параметр
        if 'user_id' in event:
            user_id = event.get('user_id')
        # Затем проверяем queryStringParameters (для API Gateway)
        elif 'queryStringParameters' in event and event['queryStringParameters']:
            user_id = event['queryStringParameters'].get('user_id')
        # Проверяем body если это POST запрос (JSON)
        elif 'body' in event and event['body']:
            try:
                body = json.loads(event['body'])
                user_id = body.get('user_id')
            except (json.JSONDecodeError, TypeError):
                pass
        
        if not user_id:
            return {
                'statusCode': 400,
                'body': json.dumps({
                    'error': 'user_id is required',
                    'status': 0
                }),
                # 'headers': {
                #     'Content-Type': 'application/json',
                #     'Access-Control-Allow-Origin': '*',
                #     'Access-Control-Allow-Methods': '*',
                #     'Access-Control-Allow-Headers': '*',
                #     'Access-Control-Allow-Credentials': 'true',
                # }
            }
        
        # Логируем исходный user_id для отладки
        logger.info(f"Original user_id: {user_id}, type: {type(user_id)}")
        
        # Попробуем получить информацию о схеме таблицы
        try:
            table_description = table_users_bad_habits.meta.client.describe_table(
                TableName='user_info'
            )
            key_schema = table_description['Table']['KeySchema']
            logger.info(f"Table key schema: {key_schema}")
        except Exception as e:
            logger.warning(f"Could not describe table: {e}")
        
        # Сначала попробуем как строку (возможно таблица ожидает строку)
        user_id_str = str(user_id)
        logger.info(f"Trying to get item with user_id as string: {user_id_str}")
        
        try:
            # Попытка 1: user_id как строка
            response = table_users_bad_habits.get_item(
                Key={
                    'user_id': user_id_str
                }
            )
        except Exception as e1:
            logger.warning(f"Failed with string user_id: {e1}")
            try:
                # Попытка 2: user_id как число
                user_id_int = int(user_id) if isinstance(user_id, str) else user_id
                logger.info(f"Trying to get item with user_id as int: {user_id_int}")
                response = table_users_bad_habits.get_item(
                    Key={
                        'user_id': user_id_int
                    }
                )
            except Exception as e2:
                logger.error(f"Failed with both string and int user_id. String error: {e1}, Int error: {e2}")
                raise e2
        
        # Проверяем, найдена ли запись
        if 'Item' in response:
            item = response['Item']
            # Извлекаем analysis из ответа
            analysis = item.get('analysis', {})
            
            return {
                'statusCode': 200,
                'body': json.dumps({
                    'user_id': user_id,
                    'analysis': analysis,
                    'status': 1
                }, default=str),
                # 'headers': {
                #     'Content-Type': 'application/json',
                #     'Access-Control-Allow-Origin': '*',
                #     'Access-Control-Allow-Methods': '*',
                #     'Access-Control-Allow-Headers': '*',
                #     'Access-Control-Allow-Credentials': 'true',
                # }
            }
        else:
            # Запись не найдена
            return {
                'statusCode': 404,
                'body': json.dumps({
                    'error': f'No bad habits analysis found for user_id: {user_id}',
                    'user_id': user_id,
                    'status': 0
                }),
                # 'headers': {
                #     'Content-Type': 'application/json',
                #     'Access-Control-Allow-Origin': '*',
                #     'Access-Control-Allow-Methods': '*',
                #     'Access-Control-Allow-Headers': '*',
                #     'Access-Control-Allow-Credentials': 'true',
                # }
            }
            
    except Exception as e:
        logger.error(f"Error in get_bad_habits_handler: {str(e)}")
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': str(e),
                'status': 0
            }),
            # 'headers': {
            #     'Content-Type': 'application/json',
            #     'Access-Control-Allow-Origin': '*',
            #     'Access-Control-Allow-Methods': '*',
            #     'Access-Control-Allow-Headers': '*',
            #     'Access-Control-Allow-Credentials': 'true',
            # }
        }

if __name__ == "__main__":
    # Тест функции получения bad habits
    test_data = {
        'user_id': 1
    }
    result = lambda_handler(test_data, None)
    print("Test result:", json.dumps(result, indent=2, default=str))

