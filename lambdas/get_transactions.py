import json
import boto3
import logging
import os
from boto3.dynamodb.conditions import Key, Attr

REGION = os.environ.get('REGION_NAME', 'eu-central-1')
# "transcations" is the real name of the hackathon table, not a typo to fix here
TRANSACTIONS_TABLE = os.environ.get('TRANSACTIONS_TABLE', 'transcations')

logger = logging.getLogger()
logger.setLevel(logging.INFO)

dynamodb = boto3.resource('dynamodb', region_name=REGION)
table = dynamodb.Table(TRANSACTIONS_TABLE)

def get_transactions(start_date, end_date, user_id):
    """
    Returns every transaction of the user in the given period
    """
    # The table key is a number
    if isinstance(user_id, str):
        user_id = int(user_id)

    query = {
        'KeyConditionExpression': Key('user_id').eq(user_id),
        'FilterExpression': Attr('date').between(start_date, end_date)
    }
    response = table.query(**query)
    items = response['Items']
    while 'LastEvaluatedKey' in response:
        response = table.query(**query, ExclusiveStartKey=response['LastEvaluatedKey'])
        items.extend(response['Items'])
    return items

def lambda_handler(event, context):
    """
    Returns every transaction of the user in the given period
    Input: start_date, end_date, user_id
    """
    try:
        # Direct invocation, query string and JSON body are all accepted
        start_date = None
        end_date = None
        user_id = None

        if all(key in event for key in ['start_date', 'end_date', 'user_id']):
            start_date = event.get('start_date')
            end_date = event.get('end_date')
            user_id = event.get('user_id')
        elif 'queryStringParameters' in event and event['queryStringParameters']:
            params = event['queryStringParameters']
            start_date = params.get('start_date')
            end_date = params.get('end_date')
            user_id = params.get('user_id')
        elif 'body' in event and event['body']:
            try:
                body = json.loads(event['body'])
                start_date = body.get('start_date')
                end_date = body.get('end_date')
                user_id = body.get('user_id')
            except (json.JSONDecodeError, TypeError):
                pass

        if not (start_date and end_date and user_id):
            return {
                'statusCode': 400,
                'body': json.dumps({
                    'error': 'Missing required parameters: start_date, end_date, user_id',
                    'status': 0
                }),
            }

        logger.info(f"Getting transactions for user_id: {user_id}, period: {start_date} to {end_date}")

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
        }

    except Exception:
        logger.exception("Error in get_transactions handler")
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': 'Internal server error',
                'status': 0
            }),
        }

if __name__ == "__main__":
    test_data = {
        'start_date': '2025-09-01',
        'end_date': '2025-10-01',
        'user_id': 1
    }
    result = lambda_handler(test_data, None)
    print("Test result:", json.dumps(result, indent=2, default=str))
