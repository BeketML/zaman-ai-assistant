import json
import boto3
import os
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from typing import List, Optional
import logging
from pydantic import BaseModel, Field, ValidationError
from config import SYSTEM_PROMPT
# Environment variables
MODEL_ID = os.environ.get('MODEL_ID')
USER_PAYMENTS_TABLE = os.environ.get('USER_PAYMENTS_TABLE')
USER_TABLE = os.environ.get('USER_TABLE')
REGION_NAME = os.environ.get('REGION_NAME')

# Initialize AWS clients
dynamodb = boto3.resource('dynamodb', region_name=REGION_NAME)
payments_table = dynamodb.Table(USER_PAYMENTS_TABLE)
user_table = dynamodb.Table(USER_TABLE)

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

class ListPaymentsInput(ToolInput):
    pass

class PayPaymentInput(ToolInput):
    required_payment_id: str = Field(..., description="The ID of the payment to pay")


class ToolResponse(BaseModel):
    success: bool
    message: Optional[str] = None
    error: Optional[str] = None
    data: Optional[dict] = None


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
                KeyConditionExpression=Key('user_id').eq(self.user_id),
            )
            payments = response.get('Items', [])
            payments.reverse()

            return ToolResponse(
                success=True,
                data={"payments": payments, "count": len(payments)}
            )

        except Exception:
            logger.exception("Error listing payments")
            return ToolResponse(success=False, error="Could not list payments")

    def pay_payment(self, input_data: PayPaymentInput) -> ToolResponse:
        """Pays a payment from the account balance"""
        payment_id = input_data.required_payment_id
        try:
            user = user_table.get_item(Key={'user_id': self.user_id}).get('Item')
            if not user:
                return ToolResponse(success=False, error=f"User {self.user_id} not found")

            payment = payments_table.get_item(Key={'required_payment_id': payment_id}).get('Item')
            if not payment or payment.get('user_id') != self.user_id:
                return ToolResponse(success=False, error=f"Payment {payment_id} not found")
            if payment.get('paid'):
                return ToolResponse(success=False, error=f"Payment {payment_id} is already paid")

            # backend/ writes payment_cost, older records use cost
            payment_cost = payment.get('payment_cost', payment.get('cost'))
            if payment_cost is None:
                return ToolResponse(success=False, error=f"Payment {payment_id} has no cost")

            account_balance = user.get('account_balance', 0)
            if payment_cost > account_balance:
                return ToolResponse(
                    success=False,
                    message=f"Payment {payment_id} wasn't paid due to insufficient balance. Required: {payment_cost}, Available: {account_balance}"
                )

            # Both updates succeed or fail together, so money cannot be charged twice
            dynamodb.meta.client.transact_write_items(TransactItems=[
                {'Update': {
                    'TableName': USER_TABLE,
                    'Key': {'user_id': self.user_id},
                    'UpdateExpression': 'SET account_balance = account_balance - :cost',
                    'ConditionExpression': 'account_balance >= :cost',
                    'ExpressionAttributeValues': {':cost': payment_cost}
                }},
                {'Update': {
                    'TableName': USER_PAYMENTS_TABLE,
                    'Key': {'required_payment_id': payment_id},
                    'UpdateExpression': 'SET paid = :true',
                    'ConditionExpression': 'attribute_not_exists(paid) OR paid = :false',
                    'ExpressionAttributeValues': {':true': True, ':false': False}
                }}
            ])

            return ToolResponse(
                success=True,
                message=f"Payment {payment_id} paid successfully. New balance: {account_balance - payment_cost}"
            )

        except Exception as e:
            if isinstance(e, ClientError) and e.response['Error']['Code'] == 'TransactionCanceledException':
                return ToolResponse(success=False, error="The balance or the payment changed meanwhile, nothing was paid")
            logger.exception("Error paying payment")
            return ToolResponse(success=False, error="Could not pay the payment")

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
