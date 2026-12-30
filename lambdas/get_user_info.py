import json
import boto3
import logging
import os

REGION = os.environ.get('REGION_NAME', 'eu-central-1')
USER_INFO_TABLE = os.environ.get('USER_INFO_TABLE', 'user_info')

logger = logging.getLogger()
logger.setLevel(logging.INFO)
dynamodb = boto3.resource('dynamodb', region_name=REGION)
table_users_bad_habits = dynamodb.Table(USER_INFO_TABLE)


def lambda_handler(event, context):
    """
    Returns the saved spending analysis of a user
    Input: user_id
    """
    try:
        # Direct invocation, query string and JSON body are all accepted
        user_id = None

        if 'user_id' in event:
            user_id = event.get('user_id')
        elif 'queryStringParameters' in event and event['queryStringParameters']:
            user_id = event['queryStringParameters'].get('user_id')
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
            }

        # The table key is a string, see deep-analytics.py
        response = table_users_bad_habits.get_item(Key={'user_id': str(user_id)})

        if 'Item' in response:
            item = response['Item']
            analysis = item.get('analysis', {})

            return {
                'statusCode': 200,
                'body': json.dumps({
                    'user_id': user_id,
                    'analysis': analysis,
                    'status': 1
                }, default=str),
            }
        else:
            return {
                'statusCode': 404,
                'body': json.dumps({
                    'error': f'No bad habits analysis found for user_id: {user_id}',
                    'user_id': user_id,
                    'status': 0
                }),
            }

    except Exception:
        logger.exception("Error in get_user_info handler")
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': 'Internal server error',
                'status': 0
            }),
        }

if __name__ == "__main__":
    test_data = {
        'user_id': 1
    }
    result = lambda_handler(test_data, None)
    print("Test result:", json.dumps(result, indent=2, default=str))
