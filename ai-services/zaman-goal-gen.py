import json
import boto3
import os
import re
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from dateutil import parser
from dateutil.relativedelta import relativedelta
from datetime import datetime, timezone
from typing import List, Optional, Tuple
import logging
import uuid
from pydantic import BaseModel, Field, ValidationError

# Environment variables
MODEL_ID = os.environ.get('MODEL_ID')
GOALS_TABLE_NAME = os.environ.get('GOALS_TABLE_NAME')
REGION_NAME = os.environ.get('REGION_NAME')
USER_TABLE = os.environ.get('USER_TABLE')

# Initialize AWS clients
dynamodb = boto3.resource('dynamodb', region_name=REGION_NAME)
goals_table = dynamodb.Table(GOALS_TABLE_NAME)
user_table = dynamodb.Table(USER_TABLE)
bedrock_runtime = boto3.client('bedrock-runtime', region_name=REGION_NAME)

# Configure logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# System prompt for the agent
SYSTEM_PROMPT = """You are a Financial Goals Assistant for a banking application.
Your role is to help users set and manage their financial goals.

Always start by listing existing goals before creating new ones.
Before creating a goal, ensure this goal (or something similar) doesn't already exist in the user's goal list.

Answer ONLY in the language in request body.

When a user describes their goals, you should:
1. Extract all financial goals mentioned
2. Identify costs if explicitly stated
3. Be specific and clear in goal descriptions
4. Handle multiple goals in a single request

Examples:
- "I want to buy a car and save for vacation" -> 2 goals
- "I need 5000 kzt for a laptop" -> 1 goal with cost 5000 kzt
- "Save for retirement, emergency fund, and house" -> 3 goals

Always respond in a friendly, helpful manner and confirm the actions you've taken."""


# ============= Pydantic Models =============

class ToolInput(BaseModel):
    pass


class CreateGoalInput(ToolInput):
    goal_description: str = Field(..., description="Natural language description of the goal(s) to create")


class ListGoalsInput(ToolInput):
    pass


class DeleteGoalInput(ToolInput):
    goal_id: str = Field(..., description="The ID of the goal to delete")


class UpdateGoalInput(ToolInput):
    goal_id: str = Field(..., description="The ID of the goal to update")
    new_title: Optional[str] = Field(None, description="The new title for the goal")
    new_cost: Optional[int] = Field(None, description="The new cost for the goal")
    transfer: Optional[int] = Field(None, description="The amount of money to be transferred to or from the goal(deposit or withdraw). add '-' if withdraw")
    new_payment_period: Optional[str] = Field(None, description="New payment period: daily, weekly, or monthly")
    new_payment_period_cost: Optional[int] = Field(None, description="New payment cost per period")
    new_deadline: Optional[int] = Field(None, description="New deadline as Unix timestamp")


class ToolResponse(BaseModel):
    success: bool
    message: Optional[str] = None
    error: Optional[str] = None
    data: Optional[dict] = None


class Goal(BaseModel):
    title: str = Field(..., description="The goal title/description")
    cost: Optional[float] = Field(None, description="The cost of the goal if known")
    payment_period: Optional[str] = Field(None, description="Payment period: daily, weekly, or monthly")
    payment_period_cost: Optional[float] = Field(None, description="How much to pay per period")
    deadline: Optional[str] = Field(None, description="Deadline for the goal (e.g., '2025-12-31', 'in 6 months', '1 year')")


class GoalEntity(BaseModel):
    goal_id: str
    user_id: str
    timestamp: int  # Unix milliseconds, the sort key shared with backend/
    goal_title: str
    goal_cost: int
    goal_cost_collected: int = 0
    completed: bool = False
    payment_period: str = "monthly"  # daily, weekly, or monthly
    payment_period_cost: int = 0
    deadline: Optional[int] = None  # Unix timestamp
    last_updated: Optional[int] = None


class LambdaRequest(BaseModel):
    user_id: str = Field(..., description="User identifier")
    message: str = Field(..., description="User's message/request")


# ============= Tool Definitions =============

TOOLS = [
    {
        "name": "create_goal",
        "description": "Creates new financial goal(s) for the user based on natural language description. Extracts goals, validates costs, and saves to database.",
        "input_schema": CreateGoalInput.model_json_schema()
    },
    {
        "name": "list_goals",
        "description": "Lists all financial goals for the user",
        "input_schema": ListGoalsInput.model_json_schema()
    },
    {
        "name": "delete_goal",
        "description": "Deletes a specific goal by its ID",
        "input_schema": DeleteGoalInput.model_json_schema()
    },
    {
        "name": "update_goal",
        "description": "Updates an existing goal's title, cost or date",
        "input_schema": UpdateGoalInput.model_json_schema()
    }
]


# ============= Goal Manager =============

class GoalManager:

    def __init__(self, user_id: str):
        self.user_id = user_id

    @staticmethod
    def _get_period_in_days(payment_period: str) -> int:
        """Convert payment period to days"""
        periods = {
            "daily": 1,
            "weekly": 7,
            "monthly": 30  # Approximate
        }
        return periods.get(payment_period.lower(), 30)

    @staticmethod
    def _parse_deadline(deadline_str: str) -> Optional[int]:
        if not deadline_str:
            return None

        current_time = datetime.now(timezone.utc)

        try:
            # Try parsing as ISO date
            deadline_date = parser.parse(deadline_str)
            if deadline_date.tzinfo is None:
                deadline_date = deadline_date.replace(tzinfo=timezone.utc)
            return int(deadline_date.timestamp())
        except (ValueError, OverflowError):
            pass

        # Handle relative dates
        deadline_lower = deadline_str.lower().strip()

        # Extract number and unit
        match = re.search(r'(\d+)\s*(day|week|month|year)s?', deadline_lower)
        if match:
            amount = int(match.group(1))
            unit = match.group(2)

            if unit == 'day':
                deadline_date = current_time + relativedelta(days=amount)
            elif unit == 'week':
                deadline_date = current_time + relativedelta(weeks=amount)
            elif unit == 'month':
                deadline_date = current_time + relativedelta(months=amount)
            elif unit == 'year':
                deadline_date = current_time + relativedelta(years=amount)
            else:
                return None

            return int(deadline_date.timestamp())

        return None

    @staticmethod
    def _calculate_goal_values(
        goal_cost: Optional[int] = None,
        goal_cost_collected: Optional[int] = None,
        payment_period: str = "monthly",
        payment_period_cost: Optional[int] = None,
        deadline: Optional[int] = None
    ) -> dict:

        current_time = int(datetime.now(timezone.utc).timestamp())
        period_days = GoalManager._get_period_in_days(payment_period)

        result = {
            "goal_cost": goal_cost,
            "goal_cost_collected": goal_cost_collected,
            "payment_period": payment_period,
            "payment_period_cost": payment_period_cost,
            "deadline": deadline
        }

        # Calculate based on what's provided
        if goal_cost and deadline and not payment_period_cost:
            # Calculate payment_period_cost
            days_until_deadline = (deadline - current_time) / 86400  # Convert to days
            if days_until_deadline > 0:
                num_periods = days_until_deadline / period_days
                if num_periods > 0:
                    result["payment_period_cost"] = int(goal_cost / num_periods)

        elif goal_cost and payment_period_cost and not deadline:
            # Calculate deadline
            if payment_period_cost > 0:
                num_periods = goal_cost / payment_period_cost
                days_to_add = num_periods * period_days
                result["deadline"] = int(current_time + (days_to_add * 86400))

        elif deadline and payment_period_cost and not goal_cost:
            # Calculate goal_cost
            days_until_deadline = (deadline - current_time) / 86400
            if days_until_deadline > 0:
                num_periods = days_until_deadline / period_days
                result["goal_cost"] = int(payment_period_cost * num_periods)

        # Set defaults for missing values
        if result["payment_period_cost"] is None:
            result["payment_period_cost"] = 0
        if result["goal_cost"] is None:
            result["goal_cost"] = 0  # Default placeholder

        return result

    def _extract_goals_from_llm(self, user_input: str) -> List[Goal]:
        """Extract goals from user input using Claude"""

        prompt = f"""Thoroughly analyze the user_input and extract all financial goals mentioned by the user.

For each goal, identify:
1. The goal title/description (be specific and clear)
2. The cost if explicitly mentioned (otherwise set to null)
3. The payment period if mentioned: "daily", "weekly", or "monthly" (default to null if not mentioned)
4. The payment amount per period if mentioned (otherwise set to null)
5. The deadline if mentioned (format as string, e.g., "2025-12-31", "in 6 months", "1 year")

User Input: {user_input}

Respond ONLY with valid JSON in this exact format:
{{
  "goals": [
    {{
      "title": "goal title here",
      "cost": 5000,
      "payment_period": "monthly",
      "payment_period_cost": 500,
      "deadline": "2025-12-31"
    }},
    {{
      "title": "another goal",
      "cost": null,
      "payment_period": null,
      "payment_period_cost": null,
      "deadline": null
    }}
  ]
}}

Examples:
- "Save 5000 kzt for laptop paying 500 kzt monthly" -> cost: 5000, payment_period: "monthly", payment_period_cost: 500
- "Buy a car in 2 years" -> deadline: "in 2 years"
- "Save for vacation, paying 100 kzt per week" -> payment_period: "weekly", payment_period_cost: 100"""

        request = {
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": 2048,
            "temperature": 0.3,
            "messages": [
                {
                    "role": "user",
                    "content": prompt
                }
            ]
        }

        try:
            response = bedrock_runtime.invoke_model(
                modelId=MODEL_ID,
                body=json.dumps(request)
            )

            response_body = json.loads(response["body"].read())
            content = response_body['content'][0]['text'].strip()

            # Clean markdown code blocks if present
            if content.startswith("```json"):
                content = content[7:]
            if content.startswith("```"):
                content = content[3:]
            if content.endswith("```"):
                content = content[:-3]

            parsed = json.loads(content.strip())

            # Convert to Pydantic models
            goals = []
            for goal_dict in parsed.get('goals', []):
                goals.append(Goal(**goal_dict))

            return goals

        except Exception as e:
            raise RuntimeError("Failed to parse goals from the model response") from e

    def _validate_and_process_goals(self, goals: List[Goal]) -> List[Tuple[Goal, Optional[int]]]:
        processed_goals = []

        for goal in goals:
            # Set default payment period if not provided
            if not goal.payment_period:
                goal.payment_period = "monthly"

            # Validate payment period
            if goal.payment_period.lower() not in ["daily", "weekly", "monthly"]:
                goal.payment_period = "monthly"

            # Parse deadline if it's a string
            deadline_timestamp = None
            if goal.deadline:
                deadline_timestamp = self._parse_deadline(goal.deadline)

            # Calculate interdependent values
            calculated = self._calculate_goal_values(
                goal_cost=int(goal.cost) if goal.cost else None,
                payment_period=goal.payment_period.lower(),
                payment_period_cost=int(goal.payment_period_cost) if goal.payment_period_cost else None,
                deadline=deadline_timestamp
            )

            # Update goal with calculated values
            goal.cost = calculated["goal_cost"]
            goal.payment_period = calculated["payment_period"]
            goal.payment_period_cost = calculated["payment_period_cost"]

            # Update deadline in the Goal object for entity creation
            goal.deadline = str(calculated["deadline"]) if calculated["deadline"] else None

            processed_goals.append((goal, calculated["deadline"]))

        return processed_goals

    def create_goal(self, input_data: CreateGoalInput) -> ToolResponse:
        try:
            # Extract goals using LLM
            goals = self._extract_goals_from_llm(input_data.goal_description)

            if not goals:
                return ToolResponse(
                    success=False,
                    error="No goals could be extracted from the description"
                )

            # Validate and process goals with payment calculations
            processed_goals = self._validate_and_process_goals(goals)

            # Create entities
            timestamp = int(datetime.now(timezone.utc).timestamp() * 1000)
            created_goals = []

            for goal, deadline_timestamp in processed_goals:
                goal_id = str(uuid.uuid4())

                entity = GoalEntity(
                    goal_id=goal_id,
                    user_id=self.user_id,
                    timestamp=timestamp,
                    goal_title=goal.title,
                    goal_cost=int(goal.cost),
                    goal_cost_collected=0,
                    completed=False,
                    payment_period=goal.payment_period.lower(),
                    payment_period_cost=int(goal.payment_period_cost),
                    deadline=deadline_timestamp
                )

                # Save to DynamoDB
                goals_table.put_item(Item=entity.model_dump())
                created_goals.append(entity.model_dump())
                logger.info(f"Created goal: {goal_id}")

            # Generate response message
            titles = [g['goal_title'] for g in created_goals]
            if len(titles) == 1:
                message = f"Successfully created goal: {titles[0]}"
            else:
                goal_list = ", ".join(titles[:-1]) + f", and {titles[-1]}"
                message = f"Successfully created {len(titles)} goals: {goal_list}"

            return ToolResponse(
                success=True,
                message=message,
                data={"goals": created_goals, "count": len(created_goals)}
            )

        except Exception:
            logger.exception("Error creating goals")
            return ToolResponse(success=False, error="Could not create the goals")

    def list_goals(self, input_data: ListGoalsInput) -> ToolResponse:
        try:
            response = goals_table.query(
                IndexName='user_id-index',
                KeyConditionExpression=Key('user_id').eq(self.user_id),
            )

            goals = response.get('Items', [])

            if not goals:
                return ToolResponse(
                    success=True,
                    message="You don't have any goals yet.",
                    data={"goals": [], "count": 0}
                )

            return ToolResponse(
                success=True,
                message=f"Found {len(goals)} goal(s)",
                data={"goals": goals, "count": len(goals)}
            )

        except Exception:
            logger.exception("Error listing goals")
            return ToolResponse(success=False, error="Could not list goals")

    def delete_goal(self, input_data: DeleteGoalInput) -> ToolResponse:
        """Deletes a goal and returns the collected money to the account balance"""
        try:
            user = user_table.get_item(Key={'user_id': self.user_id}).get('Item')
            if not user:
                return ToolResponse(success=False, error=f"User {self.user_id} not found")

            goal = goals_table.get_item(Key={'goal_id': input_data.goal_id}).get('Item')
            if not goal or goal.get('user_id') != self.user_id:
                return ToolResponse(success=False, error=f"Goal {input_data.goal_id} not found")

            collected = goal.get('goal_cost_collected', 0)
            self._transact(
                balance_delta=collected,
                goal_operation={'Delete': {
                    'TableName': GOALS_TABLE_NAME,
                    'Key': {'goal_id': input_data.goal_id},
                    'ConditionExpression': 'user_id = :uid AND (attribute_not_exists(goal_cost_collected) OR goal_cost_collected = :old)',
                    'ExpressionAttributeValues': {':uid': self.user_id, ':old': collected}
                }}
            )

            return ToolResponse(
                success=True,
                message=f"Successfully deleted goal: {goal.get('goal_title')} and balance now is {user.get('account_balance', 0) + collected}"
            )

        except Exception as e:
            return self._write_error(e, "Could not delete the goal")

    def _transact(self, balance_delta, goal_operation: dict) -> None:
        """Apply a balance change and a goal change atomically; the balance never goes below zero."""
        values = {':delta': balance_delta, ':zero': 0}
        balance_guard = {'ConditionExpression': 'attribute_exists(user_id)', 'ExpressionAttributeValues': values}
        if balance_delta < 0:
            balance_guard['ConditionExpression'] = 'account_balance >= :needed'
            values[':needed'] = -balance_delta
        dynamodb.meta.client.transact_write_items(TransactItems=[
            {'Update': {
                'TableName': USER_TABLE,
                'Key': {'user_id': self.user_id},
                'UpdateExpression': 'SET account_balance = if_not_exists(account_balance, :zero) + :delta',
                **balance_guard
            }},
            goal_operation
        ])

    @staticmethod
    def _write_error(e: Exception, message: str) -> ToolResponse:
        if isinstance(e, ClientError) and e.response['Error']['Code'] == 'TransactionCanceledException':
            return ToolResponse(success=False, error="The balance or the goal changed meanwhile, nothing was saved")
        logger.error(message, exc_info=e)
        return ToolResponse(success=False, error=message)

    def update_goal(self, input_data: UpdateGoalInput) -> ToolResponse:
        """Updates an existing goal and recalculates dependent values"""
        try:
            user_response = user_table.get_item(
                Key={'user_id': self.user_id}
            )
            if 'Item' not in user_response:
                return ToolResponse(
                    success=False,
                    error=f"User {self.user_id} not found"
                )
            user = user_response['Item']
            # First, verify the goal exists and belongs to this user
            goal_response = goals_table.get_item(
                Key={'goal_id': input_data.goal_id}
            )

            goal = goal_response.get('Item')
            if not goal:
                return ToolResponse(
                    success=False,
                    error=f"Goal {input_data.goal_id} not found"
                )

            if goal.get('user_id') != self.user_id:
                return ToolResponse(
                    success=False,
                    error="You don't have permission to update this goal"
                )

            # Get current values
            current_cost = goal.get('goal_cost', 0)
            current_payment_period = goal.get('payment_period', 'monthly')
            current_payment_period_cost = goal.get('payment_period_cost', 0)
            current_deadline = goal.get('deadline')

            # Determine what's being updated
            transfer = input_data.transfer if input_data.transfer is not None else 0
            new_cost = input_data.new_cost if input_data.new_cost is not None else current_cost
            new_payment_period = input_data.new_payment_period if input_data.new_payment_period else current_payment_period
            new_payment_period_cost = input_data.new_payment_period_cost if input_data.new_payment_period_cost is not None else current_payment_period_cost
            new_deadline = input_data.new_deadline if input_data.new_deadline is not None else current_deadline
            old_collected = goal.get('goal_cost_collected', 0)
            goal_cost_collected = old_collected + transfer
            if transfer > user.get('account_balance', 0):
                return ToolResponse(success=False, error="Insufficient account balance for this transfer")
            if goal_cost_collected < 0:
                return ToolResponse(success=False, error=f"Only {old_collected} KZT is collected on this goal")

            # Drop the value that has to follow from the changed ones, otherwise nothing is recalculated
            now = datetime.now(timezone.utc).timestamp()
            if input_data.new_payment_period_cost is not None and input_data.new_deadline is None:
                new_deadline = None
            elif (
                (input_data.new_cost is not None or input_data.new_deadline is not None or input_data.new_payment_period)
                and input_data.new_payment_period_cost is None
                and new_deadline and new_deadline > now
            ):
                new_payment_period_cost = None

            # Recalculate dependent values
            calculated = self._calculate_goal_values(
                goal_cost=new_cost,
                goal_cost_collected=goal_cost_collected,
                payment_period=new_payment_period,
                payment_period_cost=new_payment_period_cost,
                deadline=new_deadline
            )

            # Build update expression
            update_parts = []
            expr_values = {}
            updates = []

            if input_data.new_title:
                update_parts.append("goal_title = :title")
                expr_values[':title'] = input_data.new_title
                updates.append(f"title to '{input_data.new_title}'")

            # Always update calculated values if any financial field changed
            if (input_data.new_cost is not None or
                input_data.transfer is not None or
                input_data.new_payment_period or
                input_data.new_payment_period_cost is not None or
                input_data.new_deadline is not None):

                update_parts.append("goal_cost = :cost")
                expr_values[':cost'] = calculated["goal_cost"]

                update_parts.append("goal_cost_collected = :transfer")
                expr_values[':transfer'] = calculated["goal_cost_collected"]

                update_parts.append("payment_period = :period")
                expr_values[':period'] = calculated["payment_period"]

                update_parts.append("payment_period_cost = :period_cost")
                expr_values[':period_cost'] = calculated["payment_period_cost"]

                update_parts.append("completed = :completed")
                expr_values[':completed'] = bool(
                    calculated["goal_cost"] and goal_cost_collected >= calculated["goal_cost"]
                )

                if calculated["deadline"]:
                    update_parts.append("deadline = :deadline")
                    expr_values[':deadline'] = calculated["deadline"]

                if input_data.new_cost is not None:
                    updates.append(f"cost to kzt{calculated['goal_cost']}")
                if input_data.new_payment_period:
                    updates.append(f"payment period to {calculated['payment_period']}")
                if input_data.new_payment_period_cost is not None:
                    updates.append(f"periodic payment to kzt{calculated['payment_period_cost']}")
                if input_data.new_deadline is not None:
                    updates.append("deadline")
                if transfer:
                    updates.append(f"collected amount to kzt{goal_cost_collected}")

            if not update_parts:
                return ToolResponse(
                    success=False,
                    error="No updates provided"
                )

            # Add last_updated timestamp
            timestamp = int(datetime.now(timezone.utc).timestamp() * 1000)
            update_parts.append("last_updated = :ts")
            expr_values[':ts'] = timestamp

            # Update the goal
            goal_update = {
                'Key': {'goal_id': input_data.goal_id},
                'UpdateExpression': "SET " + ", ".join(update_parts),
                'ExpressionAttributeValues': expr_values
            }
            if transfer:
                expr_values[':old_collected'] = old_collected
                self._transact(balance_delta=-transfer, goal_operation={'Update': {
                    'TableName': GOALS_TABLE_NAME,
                    'ConditionExpression': 'attribute_not_exists(goal_cost_collected) OR goal_cost_collected = :old_collected',
                    **goal_update
                }})
            else:
                goals_table.update_item(**goal_update)

            logger.info(f"Updated goal {input_data.goal_id}")

            return ToolResponse(
                success=True,
                message=f"Successfully updated {' and '.join(updates)}. Related values recalculated automatically.",
                data={"calculated_values": calculated}
            )

        except Exception as e:
            return self._write_error(e, "Could not update the goal")


# ============= Agent =============

class Agent:
    """AI Agent that can use tools to help users manage goals"""

    # Map tool names to input models
    TOOL_INPUT_MODELS = {
        "create_goal": CreateGoalInput,
        "list_goals": ListGoalsInput,
        "delete_goal": DeleteGoalInput,
        "update_goal": UpdateGoalInput,
    }

    def __init__(self, user_id: str):
        self.user_id = user_id
        self.goal_manager = GoalManager(user_id)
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
        tool_method = getattr(self.goal_manager, tool_name, None)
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
    """
    Lambda handler for the goal management agent.

    Input format:
    {
        "user_id": "string",
        "message": "string - user's message/request"
    }

    Examples:
    - "I want to save for a car and vacation"
    - "Show me my goals"
    - "Delete goal abc-123"
    - "Change the cost of goal xyz-789 to 5000"
    """

    try:
        # Parse and validate request
        body = event.get('body', event)
        if isinstance(body, str):
            body = json.loads(body)

        request = LambdaRequest(**body)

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
