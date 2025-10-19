import boto3
import json
import logging
import os
from typing import Dict, List, Any, Optional
from decimal import Decimal

# Configure logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Initialize DynamoDB
dynamodb = boto3.resource('dynamodb', region_name=os.getenv('REGION_NAME'))

# Table names from environment variables
USER_INFO_TABLE = os.getenv('USER_INFO_TABLE')
GOALS_TABLE = os.getenv('GOALS_TABLE')
HABITS_TABLE = os.getenv('HABITS_TABLE')


class DecimalEncoder(json.JSONEncoder):
    """Helper class to convert DynamoDB Decimal types to JSON"""
    def default(self, obj):
        if isinstance(obj, Decimal):
            return float(obj)
        return super(DecimalEncoder, self).default(obj)


class FinancialComparator:
    """Main class for comparing financial profiles and finding similar users"""

    def __init__(self):
        self.user_info_table = dynamodb.Table(USER_INFO_TABLE)
        self.goals_table = dynamodb.Table(GOALS_TABLE)
        self.habits_table = dynamodb.Table(HABITS_TABLE)

    def get_user_financial_profile(self, user_id: str) -> Optional[Dict]:
        """Retrieve financial profile for a specific user"""
        try:
            response = self.user_info_table.get_item(Key={'user_id': user_id})
            return response.get('Item')
        except Exception as e:
            logger.error(f"Error fetching user profile for {user_id}: {str(e)}")
            return None

    def get_all_users_profiles(self, exclude_user_id: str) -> List[Dict]:
        """Retrieve all user profiles except the current user"""
        try:
            response = self.user_info_table.scan()
            items = response.get('Items', [])

            # Handle pagination
            while 'LastEvaluatedKey' in response:
                response = self.user_info_table.scan(
                    ExclusiveStartKey=response['LastEvaluatedKey']
                )
                items.extend(response.get('Items', []))

            # Exclude current user
            return [item for item in items if item.get('user_id') != exclude_user_id]
        except Exception as e:
            logger.error(f"Error scanning user profiles: {str(e)}")
            return []

    def calculate_financial_similarity(self, profile1: Dict, profile2: Dict) -> float:
        """
        Calculate similarity score between two financial profiles
        Higher score = more similar
        """
        score = 0.0
        weights = {
            'spending_level': 0.3,
            'categories': 0.4,
            'bad_habits': 0.2,
            'problem_level': 0.1
        }

        analysis1 = profile1.get('analysis', {})
        analysis2 = profile2.get('analysis', {})

        # 1. Compare spending levels (month_cost)
        cost1 = float(analysis1.get('month_cost', 0))
        cost2 = float(analysis2.get('month_cost', 0))

        if cost1 != 0 and cost2 != 0:
            # Calculate percentage difference (lower is more similar)
            diff_pct = abs(cost1 - cost2) / max(abs(cost1), abs(cost2))
            spending_similarity = max(0, 1 - diff_pct)
            score += spending_similarity * weights['spending_level']

        # 2. Compare spending categories
        cat_data1 = self._extract_categories(analysis1)
        cat_data2 = self._extract_categories(analysis2)

        if cat_data1 and cat_data2:
            category_similarity = self._compare_categories(cat_data1, cat_data2)
            score += category_similarity * weights['categories']

        # 3. Compare bad habits categories
        bad_habits1 = set(habit.get('category', '')
                         for habit in analysis1.get('bad_habits', []))
        bad_habits2 = set(habit.get('category', '')
                         for habit in analysis2.get('bad_habits', []))

        if bad_habits1 or bad_habits2:
            habits_intersection = bad_habits1.intersection(bad_habits2)
            habits_union = bad_habits1.union(bad_habits2)
            habits_similarity = len(habits_intersection) / len(habits_union) if habits_union else 0
            score += habits_similarity * weights['bad_habits']

        # 4. Compare problem levels
        problem_levels1 = [habit.get('problem_level', '')
                          for habit in analysis1.get('bad_habits', [])]
        problem_levels2 = [habit.get('problem_level', '')
                          for habit in analysis2.get('bad_habits', [])]

        common_levels = set(problem_levels1).intersection(set(problem_levels2))
        all_levels = set(problem_levels1).union(set(problem_levels2))

        if all_levels:
            problem_similarity = len(common_levels) / len(all_levels)
            score += problem_similarity * weights['problem_level']

        return score

    def _extract_categories(self, analysis: Dict) -> Dict[str, float]:
        """Extract category spending from analysis"""
        categories = {}
        categorized = analysis.get('categorized_data', {}).get('categorized_purchases', [])

        for item in categorized:
            category = item.get('category', 'Unknown')
            amount = abs(float(item.get('amount', 0)))

            if category in categories:
                categories[category] += amount
            else:
                categories[category] = amount

        return categories

    def _compare_categories(self, cat1: Dict, cat2: Dict) -> float:
        """Compare two category spending dictionaries"""
        if not cat1 or not cat2:
            return 0.0

        # Get all categories
        all_categories = set(cat1.keys()).union(set(cat2.keys()))

        if not all_categories:
            return 0.0

        # Calculate total spending for normalization
        total1 = sum(cat1.values()) or 1
        total2 = sum(cat2.values()) or 1

        # Calculate similarity using normalized values
        similarity_sum = 0.0
        for category in all_categories:
            norm1 = cat1.get(category, 0) / total1
            norm2 = cat2.get(category, 0) / total2
            # 1 - absolute difference gives similarity (0 to 1)
            similarity_sum += 1 - abs(norm1 - norm2)

        # Average similarity across all categories
        return similarity_sum / len(all_categories)

    def find_most_similar_user(self, current_user_id: str) -> Optional[str]:
        """Find the user with the most similar financial profile"""
        current_profile = self.get_user_financial_profile(current_user_id)

        if not current_profile:
            logger.error(f"Current user profile not found: {current_user_id}")
            return None

        all_profiles = self.get_all_users_profiles(current_user_id)

        if not all_profiles:
            logger.warning("No other user profiles found for comparison")
            return None

        best_match = None
        best_score = -1

        for profile in all_profiles:
            similarity_score = self.calculate_financial_similarity(
                current_profile,
                profile
            )

            logger.info(f"User {profile.get('user_id')} similarity: {similarity_score:.3f}")

            if similarity_score > best_score:
                best_score = similarity_score
                best_match = profile.get('user_id')

        logger.info(f"Best match: {best_match} with score {best_score:.3f}")
        return best_match

    def get_goals(self, user_id: str, completed_only: bool = False) -> List[Dict]:
        """Retrieve goals for a user"""
        try:
            # Assuming there's a GSI on user_id
            query_params = {
                'IndexName': 'user_id-timestamp-index',
                'KeyConditionExpression': 'user_id = :uid',
                'ExpressionAttributeValues': {':uid': user_id}
            }

            # Add filter for completed goals if requested
            if completed_only:
                query_params['FilterExpression'] = 'completed = :completed'
                query_params['ExpressionAttributeValues'][':completed'] = True

            response = self.goals_table.query(**query_params)
            goals = response.get('Items', [])

            # Handle pagination
            while 'LastEvaluatedKey' in response:
                query_params['ExclusiveStartKey'] = response['LastEvaluatedKey']
                response = self.goals_table.query(**query_params)
                goals.extend(response.get('Items', []))

            return goals
        except Exception as e:
            logger.error(f"Error fetching goals for {user_id}: {str(e)}")
            return []

    def get_completed_goals(self, user_id: str) -> List[Dict]:
        """Retrieve completed goals for a user"""
        return self.get_goals(user_id, completed_only=True)

    def get_good_habits(self, user_id: str) -> List[Dict]:
        """Retrieve good habits for a user"""
        try:
            # Assuming there's a GSI on user_id
            response = self.habits_table.query(
                IndexName='user_id-timestamp-index',
                KeyConditionExpression='user_id = :uid',
                ExpressionAttributeValues={':uid': user_id}
            )

            habits = response.get('Items', [])

            # Handle pagination
            while 'LastEvaluatedKey' in response:
                response = self.habits_table.query(
                    IndexName='user_id-timestamp-index',
                    KeyConditionExpression='user_id = :uid',
                    ExclusiveStartKey=response['LastEvaluatedKey'],
                    ExpressionAttributeValues={':uid': user_id}
                )
                habits.extend(response.get('Items', []))

            return habits
        except Exception as e:
            logger.error(f"Error fetching habits for {user_id}: {str(e)}")
            return []

    def get_financial_summary(self, user_id: str) -> List[Dict]:
        """Get financial profile summary for response"""
        profile = self.get_user_financial_profile(user_id)

        if not profile or 'analysis' not in profile:
            return []

        analysis = profile['analysis']

        # Extract categories and their costs
        categories = {}
        categorized = analysis.get('categorized_data', {}).get('categorized_purchases', [])

        for item in categorized:
            category = item.get('category', 'Unknown')
            amount = abs(float(item.get('amount', 0)))

            if category in categories:
                categories[category] += amount
            else:
                categories[category] = amount

        # Format as required
        all_categories = [{cat: cost} for cat, cost in categories.items()]

        return [{
            'month_cost': float(analysis.get('month_cost', 0)),
            'year_cost': float(analysis.get('year_cost', 0)),
            'all_categories': all_categories
        }]


def lambda_handler(event, context):
    """
    AWS Lambda handler function

    Input format:
    {
        "user_id": "string",
        "input_text": "string"
    }

    Output format:
    {
        "current_user": {
            "user_id": "string",
            "goals": [...],
            "habits": [...],
            "financial_profile": [...]
        },
        "similar_user": {
            "user_id": "string",
            "goals": [...],
            "habits": [...],
            "financial_profile": [...]
        }
    }
    """
    try:
        # Parse input
        body = event if isinstance(event, dict) else json.loads(event.get('body', '{}'))

        user_id = body.get('user_id')
        input_text = body.get('message', '')

        if not user_id:
            return {
                'statusCode': 400,
                'body': json.dumps({
                    'error': 'user_id is required'
                }, ensure_ascii=False)
            }

        logger.info(f"Processing request for user_id: {user_id}")
        logger.info(f"Input text: {input_text}")

        # Initialize comparator
        comparator = FinancialComparator()

        # Find most similar user
        similar_user_id = comparator.find_most_similar_user(user_id)

        if not similar_user_id:
            return {
            'statusCode': 404,
            'body': json.dumps({
                'error': 'No similar users found or current user profile not found'
            }, ensure_ascii=False)
        }

        logger.info(f"Found similar user: {similar_user_id}")

        # Get data for CURRENT user
        current_goals = comparator.get_goals(user_id)
        current_habits = comparator.get_good_habits(user_id)
        current_financial_profile = comparator.get_financial_summary(user_id)

        logger.info(f"Current user: {len(current_goals)} goals, {len(current_habits)} habits")

        # Get data for SIMILAR user
        similar_goals = comparator.get_goals(similar_user_id)
        similar_habits = comparator.get_good_habits(similar_user_id)
        similar_financial_profile = comparator.get_financial_summary(similar_user_id)

        logger.info(f"Similar user: {len(similar_goals)} goals, {len(similar_habits)} habits")

        # Prepare response with both users' data
        response_data = {
            'current_user': {
                'user_id': user_id,
                'goals': current_goals,
                'habits': current_habits,
                'financial_profile': current_financial_profile
            },
            'similar_user': {
                'user_id': similar_user_id,
                'goals': similar_goals,
                'habits': similar_habits,
                'financial_profile': similar_financial_profile
            }
        }

        return {
            'statusCode': 200,
            'headers': {
                'Content-Type': 'application/json',
                'Access-Control-Allow-Origin': '*'
            },
            'body': json.dumps(response_data, cls=DecimalEncoder, ensure_ascii=False)
        }

    except Exception as e:
        logger.error(f"Error processing request: {str(e)}", exc_info=True)
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': 'Internal server error',
                'message': str(e)
            }, ensure_ascii=False)
        }


# # For local testing
# if __name__ == '__main__':
#     # Test event
#     test_event = {
#         'user_id': '2',
#         'input_text': 'I am having troubles in reaching my savings goal, help me organize my habits'
#     }

#     result = lambda_handler(test_event, None)
#     print(json.dumps(json.loads(result['body']), indent=2, cls=DecimalEncoder))

