import json
import boto3
import logging
from datetime import datetime
from typing import Optional
from boto3.dynamodb.conditions import Key, Attr

REGION = "us-east-1"

logger = logging.getLogger()
logger.setLevel(logging.INFO)

dynamodb = boto3.resource('dynamodb', region_name=REGION)
table = dynamodb.Table('Transactions')

def get_transactions(start_date, end_date, user_id):
    """
    Получает все транзакции пользователя за указанный период
    """
    # Преобразуем user_id в число, если это строка
    if isinstance(user_id, str):
        user_id = int(user_id)
    
    try:
        response = table.query(
            KeyConditionExpression=Key('user_id').eq(user_id),
            FilterExpression=Attr('date').between(start_date, end_date)
        )
        return response['Items']
    except Exception as e:
        logger.error(f"Error getting transactions: {e}")
        raise e

def lambda_handler(event, context):
    """
    Lambda функция для получения всех транзакций пользователя за указанный период
    Входные параметры: start_date, end_date, user_id
    """
    try:
        # Получаем параметры из event - поддерживаем разные форматы
        start_date = None
        end_date = None
        user_id = None
        
        # Сначала проверяем прямые параметры
        if all(key in event for key in ['start_date', 'end_date', 'user_id']):
            start_date = event.get('start_date')
            end_date = event.get('end_date')
            user_id = event.get('user_id')
        # Затем проверяем queryStringParameters (для API Gateway)
        elif 'queryStringParameters' in event and event['queryStringParameters']:
            params = event['queryStringParameters']
            start_date = params.get('start_date')
            end_date = params.get('end_date')
            user_id = params.get('user_id')
        # Проверяем body если это POST запрос (JSON)
        elif 'body' in event and event['body']:
            try:
                body = json.loads(event['body'])
                start_date = body.get('start_date')
                end_date = body.get('end_date')
                user_id = body.get('user_id')
            except (json.JSONDecodeError, TypeError):
                pass

        # Проверяем наличие всех обязательных параметров
        if not (start_date and end_date and user_id):
            return {
                'statusCode': 400,
                'body': json.dumps({
                    'error': 'Missing required parameters: start_date, end_date, user_id',
                    'status': 0
                }),
                'headers': {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                    'Access-Control-Allow-Methods': '*',
                    'Access-Control-Allow-Headers': '*',
                    'Access-Control-Allow-Credentials': 'true',
                }
            }
        
        logger.info(f"Getting transactions for user_id: {user_id}, period: {start_date} to {end_date}")
        
        # Получаем транзакции из DynamoDB
        transactions = get_transactions(start_date, end_date, user_id)
        
        logger.info(f"Found {len(transactions)} transactions")
        
        return {
            'statusCode': 200,
            'body': json.dumps({
                'user_id': user_id,
                'start_date': start_date,
                'end_date': end_date,
                'transactions': transactions,
                'count': len(transactions),
                'status': 1
            }, default=str),
            'headers': {
                'Content-Type': 'application/json',
                'Access-Control-Allow-Origin': '*',
                'Access-Control-Allow-Methods': '*',
                'Access-Control-Allow-Headers': '*',
                'Access-Control-Allow-Credentials': 'true',
            }
        }
        
    except Exception as e:
        logger.error(f"Error in get_all_transactions_handler: {str(e)}")
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': str(e),
                'status': 0
            }),
            'headers': {
                'Content-Type': 'application/json',
                'Access-Control-Allow-Origin': '*',
                'Access-Control-Allow-Methods': '*',
                'Access-Control-Allow-Headers': '*',
                'Access-Control-Allow-Credentials': 'true',
            }
        }

if __name__ == "__main__":
    # Тест функции получения всех транзакций
    test_data = {
        'start_date': '2025-09-01',
        'end_date': '2025-10-01',
        'user_id': 1
    }
    result = lambda_handler(test_data, None)
    print("Test result:", json.dumps(result, indent=2, default=str))
