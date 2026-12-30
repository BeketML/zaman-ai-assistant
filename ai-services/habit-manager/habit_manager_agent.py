import json
import boto3
import os
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from datetime import datetime, timezone
from typing import List, Optional
import logging
import uuid
from pydantic import BaseModel, Field, ValidationError
from config import SYSTEM_PROMPT
# Environment variables
MODEL_ID = os.environ.get('MODEL_ID')
HABITS_TABLE_NAME = os.environ.get('USER_GOOD_HABITS_TABLE')
REGION_NAME = os.environ.get('REGION_NAME')

# Initialize AWS clients
dynamodb = boto3.resource('dynamodb', region_name=REGION_NAME)
habits_table = dynamodb.Table(HABITS_TABLE_NAME)
bedrock_runtime = boto3.client('bedrock-runtime', region_name=REGION_NAME)

# Configure logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)


def parse_request_body(event):
    """Return the payload of a direct invocation or of an HTTP event (body may be JSON-encoded twice)."""
    body = event.get('body', event)
    try:
        for _ in range(2):
            if isinstance(body, str):
                body = json.loads(body)
    except json.JSONDecodeError as e:
        logger.error(f"Error parsing request body: {e}")
    return body if isinstance(body, dict) else {}

# ============= Pydantic Models =============

class ToolInput(BaseModel):
    """Base class for tool inputs"""
    pass


class CreateHabitInput(ToolInput):
    habit_description: str = Field(..., description="Description of the habit to create")


class ListHabitsInput(ToolInput):
    pass

class DeleteHabitInput(ToolInput):
    habit_id: str = Field(..., description="The ID of the habit to delete")


class UpdateHabitInput(ToolInput):
    habit_id: str = Field(..., description="The ID of the habit to update")
    new_description: str = Field(..., description="The new description for the habit")


class ToolResponse(BaseModel):
    success: bool
    message: Optional[str] = None
    error: Optional[str] = None
    data: Optional[dict] = None


class Habit(BaseModel):
    habit_id: str
    user_id: str
    create_date: int  # Unix seconds
    timestamp: int  # Unix milliseconds, the sort key shared with backend/
    habit_description: str
    status: str = "active"


class LambdaRequest(BaseModel):
    user_id: str
    message: str


# ============= Tool Definitions =============

TOOLS = [
    {
        "name": "create_habit",
        "description": "Creates a new habit for the user",
        "input_schema": CreateHabitInput.model_json_schema()
    },
    {
        "name": "list_habits",
        "description": "Lists all habits for the user",
        "input_schema": ListHabitsInput.model_json_schema()
    },
    {
        "name": "delete_habit",
        "description": "Deletes a specific habit",
        "input_schema": DeleteHabitInput.model_json_schema()
    },
    {
        "name": "update_habit",
        "description": "Updates an existing habit",
        "input_schema": UpdateHabitInput.model_json_schema()
    }
]


# ============= Habit Manager =============

class HabitManager:
    """Manages habit-related operations"""

    def __init__(self, user_id: str):
        self.user_id = user_id

    def create_habit(self, input_data: CreateHabitInput) -> ToolResponse:
        """Creates a new habit"""
        try:
            habit_id = f"{self.user_id}-{str(uuid.uuid4())[:8]}"
            now = datetime.now(timezone.utc).timestamp()

            habit = Habit(
                habit_id=habit_id,
                user_id=self.user_id,
                create_date=int(now),
                timestamp=int(now * 1000),
                habit_description=input_data.habit_description
            )
            habits_table.put_item(Item=habit.model_dump())

            return ToolResponse(
                success=True,
                message=f"Habit '{input_data.habit_description}' created successfully!",
                data={"habit_id": habit_id}
            )

        except Exception:
            logger.exception("Error creating habit")
            return ToolResponse(success=False, error="Could not create the habit")

    def list_habits(self, input_data: ListHabitsInput) -> ToolResponse:
        """Lists all habits for a user"""
        try:
            response = habits_table.query(
                IndexName='user_id-index',
                KeyConditionExpression=Key('user_id').eq(self.user_id),
            )
            habits = response.get('Items', [])
            habits.reverse()

            return ToolResponse(
                success=True,
                data={"habits": habits, "count": len(habits)}
            )

        except Exception:
            logger.exception("Error listing habits")
            return ToolResponse(success=False, error="Could not list habits")

    def delete_habit(self, input_data: DeleteHabitInput) -> ToolResponse:
        """Deletes a specific habit"""
        try:
            habits_table.delete_item(
                Key={'habit_id': input_data.habit_id},
                ConditionExpression='user_id = :uid',
                ExpressionAttributeValues={':uid': self.user_id}
            )

            return ToolResponse(
                success=True,
                message=f"Habit {input_data.habit_id} deleted successfully"
            )

        except Exception as e:
            if isinstance(e, ClientError) and e.response['Error']['Code'] == 'ConditionalCheckFailedException':
                return ToolResponse(success=False, error=f"Habit {input_data.habit_id} not found")
            logger.exception("Error deleting habit")
            return ToolResponse(success=False, error="Could not delete the habit")

    def update_habit(self, input_data: UpdateHabitInput) -> ToolResponse:
        """Updates an existing habit"""
        try:
            habits_table.update_item(
                Key={'habit_id': input_data.habit_id},
                UpdateExpression="SET habit_description = :desc",
                ConditionExpression='user_id = :uid',
                ExpressionAttributeValues={
                    ':desc': input_data.new_description,
                    ':uid': self.user_id
                }
            )

            return ToolResponse(
                success=True,
                message=f"Habit {input_data.habit_id} updated successfully"
            )

        except Exception as e:
            if isinstance(e, ClientError) and e.response['Error']['Code'] == 'ConditionalCheckFailedException':
                return ToolResponse(success=False, error=f"Habit {input_data.habit_id} not found")
            logger.exception("Error updating habit")
            return ToolResponse(success=False, error="Could not update the habit")


# ============= Agent =============

class Agent:
    """AI Agent that can use tools to help users"""

    # Map tool names to input models
    TOOL_INPUT_MODELS = {
        "create_habit": CreateHabitInput,
        "list_habits": ListHabitsInput,
        "delete_habit": DeleteHabitInput,
        "update_habit": UpdateHabitInput,
    }

    def __init__(self, user_id: str):
        self.user_id = user_id
        self.habit_manager = HabitManager(user_id)
        self.messages = []

    def _invoke_bedrock(self, messages: List[dict]) -> dict:
        """Invoke Claude model with native tool support"""
        request = {
            "anthropic_version": "bedrock-2023-05-31",
            "system": SYSTEM_PROMPT,
            "max_tokens": 4096,
            "temperature": 0.0,
            "messages": messages,
            "tools": TOOLS
        }

        response = bedrock_runtime.invoke_model(
            modelId=MODEL_ID,
            body=json.dumps(request)
        )

        return json.loads(response["body"].read())

    def _execute_tool(self, tool_name: str, tool_input: dict) -> ToolResponse:
        """Execute a tool with validated input"""
        logger.info(f"Executing tool: {tool_name}")

        # Validate input using Pydantic
        input_model = self.TOOL_INPUT_MODELS.get(tool_name)
        if not input_model:
            return ToolResponse(success=False, error=f"Unknown tool: {tool_name}")

        try:
            validated_input = input_model(**tool_input)
        except Exception as e:
            logger.error(f"Input validation error: {str(e)}")
            return ToolResponse(success=False, error=f"Invalid input: {str(e)}")

        # Execute the tool method
        tool_method = getattr(self.habit_manager, tool_name, None)
        if not tool_method:
            return ToolResponse(success=False, error=f"Tool method not found: {tool_name}")

        return tool_method(validated_input)

    def process_message(self, user_message: str) -> str:
        """Process user message using native Claude tool use"""

        # Add user message
        self.messages.append({
            "role": "user",
            "content": user_message
        })

        # Agentic loop
        while True:
            response = self._invoke_bedrock(self.messages)

            # Add assistant response to messages
            self.messages.append({
                "role": "assistant",
                "content": response["content"]
            })

            # Check stop reason
            if response["stop_reason"] == "end_turn":
                # Extract text from response
                return self._extract_text(response["content"])

            elif response["stop_reason"] == "tool_use":
                # Process tool uses
                tool_results = []

                for content_block in response["content"]:
                    if content_block["type"] == "tool_use":
                        tool_name = content_block["name"]
                        tool_input = content_block["input"]
                        tool_id = content_block["id"]

                        # Execute tool
                        result = self._execute_tool(tool_name, tool_input)

                        # Add tool result
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": tool_id,
                            "content": result.model_dump_json()
                        })

                # Add tool results as user message
                self.messages.append({
                    "role": "user",
                    "content": tool_results
                })

                # Continue loop to get next response
            else:
                # Unexpected stop reason
                logger.warning(f"Unexpected stop reason: {response['stop_reason']}")
                return self._extract_text(response["content"])

    @staticmethod
    def _extract_text(content: List[dict]) -> str:
        """Extract text from response content blocks"""
        text_parts = [
            block["text"]
            for block in content
            if block["type"] == "text"
        ]
        return "".join(text_parts)


# ============= Lambda Handler =============

def lambda_handler(event, context):
    """Lambda handler for the habit management agent"""

    try:
        event = parse_request_body(event)

        request = LambdaRequest(**event)

        # Create agent and process message
        agent = Agent(request.user_id)
        response = agent.process_message(request.message)

        return {
            'statusCode': 200,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps({
                'response': response,
                'user_id': request.user_id
            })
        }

    except ValidationError as e:
        logger.warning(f"Invalid request: {e.error_count()} validation error(s)")
        return {
            'statusCode': 400,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps({'error': 'user_id and message are required strings'})
        }

    except Exception:
        logger.exception("Error in lambda handler")
        return {
            'statusCode': 500,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps({'error': 'Internal server error'})
        }
