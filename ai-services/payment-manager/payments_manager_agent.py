import json
import boto3
import os
from datetime import datetime, timezone
from typing import List, Optional
import logging
import uuid
from pydantic import BaseModel, Field
from config import SYSTEM_PROMPT
# Environment variables
MODEL_ID = os.environ.get('MODEL_ID')
USER_PAYMENTS_TABLE = os.environ.get('USER_PAYMENTS_TABLE')
USER_TABLE = os.environ.get('USER_TABLE')
REGION_NAME = os.environ.get('REGION_NAME')

# Initialize AWS clients
dynamodb = boto3.resource('dynamodb', region_name=REGION_NAME)
payments_table = dynamodb.Table(USER_PAYMENTS_TABLE)
dynamodb = boto3.resource('dynamodb', region_name=REGION_NAME)
user_table = dynamodb.Table(USER_TABLE)

bedrock_runtime = boto3.client('bedrock-runtime', region_name=REGION_NAME)

# Configure logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

def parse_request_body(event):
    try:
        if 'body' in event:
            body = event['body']
            if isinstance(body, str):
                body = json.loads(body)
                logger.info(f"Parsed request body: {body}")
                if isinstance(body, str):
                    body = json.loads(body)
                    logger.info(f"Double Parsed request body: {body}")

            return body
        else:
            return event
    except (json.JSONDecodeError, TypeError) as e:
        logger.error(f"Error parsing request body: {e}")
        logger.error(f"Original body: {event.get('body', 'No body found')}")
        return {}

# ============= Pydantic Models =============

class ToolInput(BaseModel):
    """Base class for tool inputs"""
    pass

class ListPaymentsInput(ToolInput):
    pass

class PayPaymentInput(ToolInput):
    required_payment_id: str = Field(..., description="The ID of the payment to pay")


class ToolResponse(BaseModel):
    success: bool
    message: Optional[str] = None
    error: Optional[str] = None
    data: Optional[dict] = None


class Payment(BaseModel):
    required_payment_id: str
    cost: int
    user_id: str
    create_at: str
    name: str
    paid: bool
    payment_day: str
    updated_at: str


class LambdaRequest(BaseModel):
    user_id: str
    message: str


# ============= Tool Definitions =============

TOOLS = [
    {
        "name": "list_payments",
        "description": "Lists all payments for the user",
        "input_schema": ListPaymentsInput.model_json_schema()
    },
    {
        "name": "pay_payment",
        "description": "Pays a specific payment from balance",
        "input_schema": PayPaymentInput.model_json_schema()
    }
]


# ============= Payment Manager =============

class PaymentManager:
    """Manages payment-related operations"""

    def __init__(self, user_id: str):
        self.user_id = user_id

    def list_payments(self, input_data: ListPaymentsInput) -> ToolResponse:
        """Lists all payments for a user"""
        try:
            response = payments_table.query(
                IndexName='user_id-index',
                KeyConditionExpression=boto3.dynamodb.conditions.Key('user_id').eq(self.user_id),
            )
            payments = response.get('Items', [])
            payments.reverse()

            return ToolResponse(
                success=True,
                data={"payments": payments, "count": len(payments)}
            )

        except Exception as e:
            logger.error(f"Error listing payments: {str(e)}")
            return ToolResponse(success=False, error=str(e))

    def pay_payment(self, input_data: PayPaymentInput) -> ToolResponse:
        """Deletes a specific payment"""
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

            payment_response = payments_table.get_item(
                Key={'required_payment_id': input_data.required_payment_id}
            )

            if 'Item' not in payment_response:
                return ToolResponse(
                    success=False,
                    error=f"Payment {input_data.required_payment_id} not found"
                )
            payment = payment_response['Item']

            account_balance = user.get('account_balance', 0)
            payment_cost = payment.get('cost', 0)
            if payment_cost <= account_balance:
                new_balance = account_balance - payment_cost

                user_table.update_item(
                    Key={'user_id': self.user_id},
                    UpdateExpression="SET account_balance = :new_balance",
                    ExpressionAttributeValues={
                        ':new_balance': new_balance
                    }
                )

                payments_table.update_item(
                    Key={'required_payment_id': input_data.required_payment_id},
                    UpdateExpression="SET paid = :paid",
                    ExpressionAttributeValues={
                        ':paid': True
                    }
                )

                return ToolResponse(
                    success=True,
                    message=f"Payment {input_data.required_payment_id} paid successfully. New balance: {new_balance}"
                )
            else:
                return ToolResponse(
                    success=False,
                    message=f"Payment {input_data.required_payment_id} wasn't paid due to insufficient balance. Required: {payment_cost}, Available: {account_balance}"
                )


        except Exception as e:
            logger.error(f"Error deleting payment: {str(e)}")
            return ToolResponse(success=False, error=str(e))

# ============= Agent =============

class Agent:
    """AI Agent that can use tools to help users"""

    # Map tool names to input models
    TOOL_INPUT_MODELS = {
        "list_payments": ListPaymentsInput,
        "pay_payment": PayPaymentInput,
    }

    def __init__(self, user_id: str):
        self.user_id = user_id
        self.payment_manager = PaymentManager(user_id)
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
        logger.info(f"Executing tool: {tool_name} with input: {tool_input}")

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
        tool_method = getattr(self.payment_manager, tool_name, None)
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
    """Lambda handler for the payment management agent"""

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

    except Exception as e:
        logger.error(f"Error in lambda handler: {str(e)}", exc_info=True)
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': 'Internal server error',
                'details': str(e)
            })
        }