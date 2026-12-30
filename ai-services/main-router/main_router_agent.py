import json
import boto3
import os
from datetime import datetime, timezone
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, ValidationError
import uuid
import logging
from decimal import Decimal
from boto3.dynamodb.conditions import Key
from config import ROUTER_SYSTEM_PROMPT
# Environment variables
MODEL_ID = os.environ.get('MODEL_ID')
SESSION_TABLE_NAME = os.environ.get('SESSION_TABLE_NAME')
CHAT_HISTORY_TABLE = os.environ.get('CHAT_HISTORY_TABLE')
HABIT_AGENT_ARN = os.environ.get('HABIT_AGENT_ARN')
TRANSACTION_AGENT_ARN = os.environ.get('TRANSACTION_AGENT_ARN')
GOAL_AGENT_ARN = os.environ.get('GOAL_AGENT_ARN')
PAYMENT_AGENT_ARN = os.environ.get('PAYMENT_AGENT_ARN')
USER_COMPARE_AGENT_ARN = os.environ.get('USER_COMPARE_AGENT_ARN')
WEB_SCRAPPER_ARN = os.environ.get('WEB_SCRAPPER_ARN')
REGION_NAME = os.environ.get('REGION_NAME')


# Initialize AWS clients
dynamodb = boto3.resource('dynamodb', region_name=REGION_NAME)
session_table = dynamodb.Table(SESSION_TABLE_NAME)
chat_table = dynamodb.Table(CHAT_HISTORY_TABLE)

bedrock_runtime = boto3.client('bedrock-runtime', region_name=REGION_NAME)
lambda_client = boto3.client('lambda', region_name=REGION_NAME)

# ============= Pydantic Models =============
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

def contextualize_chat_history(chat_history):
    required_keys = ['question', 'answer']
    contextualized_chat_history = []
    for item in chat_history:
        contextualized_chat_item = {key: item[key] for key in required_keys if key in item}
        contextualized_chat_history.append(contextualized_chat_item)
    return contextualized_chat_history

def get_chat_history(user_id: str, limit: int = 5) -> List[Dict]:
    try:
        response = chat_table.query(
            IndexName='user_id-timestamp-index',
            KeyConditionExpression=Key('user_id').eq(user_id),
            ScanIndexForward=False,  # Sort by timestamp descending
            Limit=limit
        )

        items = response.get('Items', [])
        items.reverse()
        logger.info(f"Retrieved {len(items)} chat history items for user {user_id}")
        return items

    except Exception as e:
        logger.error(f"Error querying chat history for user {user_id}: {str(e)}")
        return []

def save_chat_message(user_id: str, question: str, answer: str,
                     message_id: str = None):
    try:
        now = int(datetime.now(timezone.utc).timestamp())
        if not message_id:
            message_id = f"{user_id}-{str(uuid.uuid4())[:8]}"
        item = {
            'message_id': message_id,
            'user_id': user_id,
            'timestamp': now,
            'question': question,
            'answer': json.dumps(answer)
        }
        chat_table.put_item(Item=item)
        return message_id

    except Exception as e:
        logger.error(f"Error saving chat message: {str(e)}")
        return None

class CallHabitAgentInput(BaseModel):
    message: str = Field(..., description="Message to send to habit manager")

class CallTransactionAgentInput(BaseModel):
    start_date: str = Field(..., description="Start date in YYYY-MM-DD format")
    end_date: str = Field(..., description="End date in YYYY-MM-DD format")

class CallPaymentAgentInput(BaseModel):
    message: str = Field(..., description="Message to send to payment manager")

class CallWebScrapperAgentInput(BaseModel):
    message: str = Field(..., description="Message to web request")

class CallUserCompareAgentInput(BaseModel):
    message: str = Field(..., description="Message to send to users compare manager")

class CallGoalAgentInput(BaseModel):
    message: str = Field(..., description="Message to send to goal manager")


class AskUserInput(BaseModel):
    question: str = Field(..., description="Question to ask the user for clarification")


class RequestApprovalInput(BaseModel):
    action_summary: str = Field(..., description="Summary of action to approve")
    action_details: Dict[str, Any] = Field(..., description="Details of the action")


class ProvideAnswerInput(BaseModel):
    answer: str = Field(..., description="Final answer to provide to the user")


class SessionState(BaseModel):
    session_id: str
    user_id: str
    messages: List[dict] = []
    pending_approval: Optional[Dict[str, Any]] = None
    agent_results: Dict[str, Any] = {}
    created_at: int
    ttl: int
    last_updated: int


# ============= Tool Definitions =============

ROUTER_TOOLS = [
    {
        "name": "call_habit_agent",
        "description": "Call the habit manager to create, list, update, or delete habits",
        "input_schema": CallHabitAgentInput.model_json_schema()
    },
    {
        "name": "call_transaction_agent",
        "description": "Call the transaction analyzer to analyze spending habits and get recommendations about products of Bank. Requires start_date and end_date.",
        "input_schema": CallTransactionAgentInput.model_json_schema()
    },
    {
        "name": "call_payment_agent",
        "description": "Call the payment manager to list incoming payments and pay them",
        "input_schema": CallPaymentAgentInput.model_json_schema()
    },
    {
        "name": "call_web_scrapper_agent",
        "description": "Call the web scrapper of the Zaman Bank's official sites and site with up-to-date inflation rate of Kazakhstan",
        "input_schema": CallWebScrapperAgentInput.model_json_schema()
    },
    {
        "name": "call_user_compare_agent",
        "description": "Call the users compare agent to get same persons as a user",
        "input_schema": CallUserCompareAgentInput.model_json_schema()
    },
    {
        "name": "call_goal_agent",
        "description": "Call the goal manager to set, update, or check financial goals",
        "input_schema": CallGoalAgentInput.model_json_schema()
    },
    {
        "name": "ask_user",
        "description": "Ask the user for missing information or clarification",
        "input_schema": AskUserInput.model_json_schema()
    },
    {
        "name": "request_approval",
        "description": "Request user approval before executing an action",
        "input_schema": RequestApprovalInput.model_json_schema()
    },
    {
        "name": "provide_answer",
        "description": "Provide the final answer to the user when the task is complete",
        "input_schema": ProvideAnswerInput.model_json_schema()
    }
]

# ============= Session Manager =============

class SessionManager:
    @staticmethod
    def get_or_create_session(session_id: str, user_id: str) -> SessionState:
        try:
            response = session_table.get_item(Key={'session_id': session_id})
            if 'Item' in response:
                return SessionState(**response['Item'])
        except Exception as e:
            logger.warning(f"Could not load the session, creating a new one: {str(e)}")

        # Create new session
        now = int(datetime.now(timezone.utc).timestamp())
        ttl = now + 3600  # 1 hour expiry

        session = SessionState(
            session_id=session_id,
            last_updated=now,
            user_id=user_id,
            created_at=now,
            ttl=ttl
        )
        return session

    @staticmethod
    def save_session(session: SessionState):
        session.last_updated = int(datetime.now(timezone.utc).timestamp())
        # DynamoDB rejects floats, so numbers are stored as Decimal
        item = json.loads(json.dumps(session.model_dump(), default=float), parse_float=Decimal)
        session_table.put_item(Item=item)


# ============= Agent Caller =============

class AgentCaller:
    @staticmethod
    def _invoke(function_arn: str, payload: dict) -> dict:
        """Invoke an agent Lambda synchronously and return its decoded body"""
        response = lambda_client.invoke(
            FunctionName=function_arn,
            InvocationType='RequestResponse',
            Payload=json.dumps(payload)
        )
        result = json.loads(response['Payload'].read())
        if response.get('FunctionError') or 'body' not in result:
            raise RuntimeError(f"{function_arn} failed: {result.get('errorType', 'no body in response')}")
        return json.loads(result['body'])

    def call_web_scrapper_agent(self, message: str) -> dict:
        return self._invoke(WEB_SCRAPPER_ARN, {'message': message})

    def call_habit_agent(self, user_id: str, message: str) -> dict:
        return self._invoke(HABIT_AGENT_ARN, {'user_id': user_id, 'message': message})

    def call_transaction_agent(self, user_id: str, start_date: str, end_date: str) -> dict:
        return self._invoke(
            TRANSACTION_AGENT_ARN,
            {'user_id': user_id, 'start_date': start_date, 'end_date': end_date}
        )

    def call_user_compare_agent(self, user_id: str, message: str) -> dict:
        return self._invoke(USER_COMPARE_AGENT_ARN, {'user_id': user_id, 'message': message})

    def call_payment_agent(self, user_id: str, message: str) -> dict:
        return self._invoke(PAYMENT_AGENT_ARN, {'user_id': user_id, 'message': message})

    def call_goal_agent(self, user_id: str, message: str) -> dict:
        return self._invoke(GOAL_AGENT_ARN, {'user_id': user_id, 'message': message})


# ============= Router Agent =============

class RouterAgent:
    def __init__(self, session: SessionState, question: str):
        self.question = question
        self.session = session
        self.agent_caller = AgentCaller()

    def _invoke_bedrock(self, messages: List[dict], chat_history: List[dict]) -> dict:
        current_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        request = {
            "anthropic_version": "bedrock-2023-05-31",
            "system": ROUTER_SYSTEM_PROMPT.format(current_date=current_date, user_question=self.question, chat_history=chat_history),
            "max_tokens": 10000,
            "temperature": 0.1,
            "messages": messages,
            "tools": ROUTER_TOOLS
        }

        response = bedrock_runtime.invoke_model(
            modelId=MODEL_ID,
            body=json.dumps(request, default=float)  # restored sessions contain Decimal
        )

        return json.loads(response["body"].read())

    def _execute_tool(self, tool_name: str, tool_input: dict) -> dict:
        logger.info(f"Executing tool: {tool_name}")

        try:
            if tool_name == "call_habit_agent":
                validated = CallHabitAgentInput(**tool_input)
                result = self.agent_caller.call_habit_agent(
                    self.session.user_id,
                    validated.message
                )
                self.session.agent_results['habit'] = result
                return {"success": True, "result": result}

            elif tool_name == "call_web_scrapper_agent":
                validated = CallWebScrapperAgentInput(**tool_input)
                result = self.agent_caller.call_web_scrapper_agent(
                    validated.message
                )
                self.session.agent_results['web'] = result
                return {"success": True, "result": result}

            elif tool_name == "call_payment_agent":
                validated = CallPaymentAgentInput(**tool_input)
                result = self.agent_caller.call_payment_agent(
                    self.session.user_id,
                    validated.message
                )
                self.session.agent_results['payment'] = result
                return {"success": True, "result": result}

            elif tool_name == "call_user_compare_agent":
                validated = CallUserCompareAgentInput(**tool_input)
                result = self.agent_caller.call_user_compare_agent(
                    self.session.user_id,
                    validated.message
                )
                self.session.agent_results['compare'] = json.dumps(result)
                return {"success": True, "result": result}

            elif tool_name == "call_transaction_agent":
                validated = CallTransactionAgentInput(**tool_input)
                result = self.agent_caller.call_transaction_agent(
                    self.session.user_id,
                    validated.start_date,
                    validated.end_date
                )
                self.session.agent_results['transaction'] = json.dumps(result)
                return {"success": True, "result": result}

            elif tool_name == "call_goal_agent":
                validated = CallGoalAgentInput(**tool_input)
                result = self.agent_caller.call_goal_agent(
                    self.session.user_id,
                    validated.message
                )
                self.session.agent_results['goal'] = result
                return {"success": True, "result": result}

            elif tool_name == "ask_user":
                validated = AskUserInput(**tool_input)
                return {
                    "action": "ask_user",
                    "question": validated.question,
                    "waiting_for_user": True
                }

            elif tool_name == "request_approval":
                validated = RequestApprovalInput(**tool_input)
                self.session.pending_approval = validated.action_details
                return {
                    "action": "request_approval",
                    "summary": validated.action_summary,
                    "waiting_for_user": True
                }

            elif tool_name == "provide_answer":
                validated = ProvideAnswerInput(**tool_input)
                return {
                    "action": "complete",
                    "answer": validated.answer,
                    "final": True
                }

            else:
                return {"success": False, "error": f"Unknown tool: {tool_name}"}

        except Exception as e:
            logger.exception(f"Tool {tool_name} failed")
            if isinstance(e, ValidationError):
                return {"success": False, "error": f"Invalid input for {tool_name}"}
            return {"success": False, "error": f"{tool_name} is unavailable right now"}

    def process_message(self, user_message: str, chat_history: List[dict]) -> dict:

        if self.session.pending_approval:
            if user_message.lower() in ['yes', 'approve', 'confirm', 'ok']:
                user_message = (
                    "User approved. Now run the approved action with the matching agent tool: "
                    f"{json.dumps(self.session.pending_approval, default=float)}"
                )
            elif user_message.lower() in ['no', 'cancel', 'reject']:
                self.session.pending_approval = None
                return {
                    "response": "Action cancelled.",
                    "requires_input": False
                }
            # Any other reply goes to the model, a later "ok" must not approve this action
            self.session.pending_approval = None

        messages = self.session.messages
        if messages and messages[-1]["role"] == "user":
            # The last turn stopped on tool results: roles must alternate, so extend that turn
            messages[-1]["content"].append({"type": "text", "text": user_message})
        else:
            messages.append({
                "role": "user",
                "content": [{"type": "text", "text": user_message}]
            })

        max_iterations = 10
        iteration = 0

        while iteration < max_iterations:
            iteration += 1

            response = self._invoke_bedrock(self.session.messages, chat_history=chat_history)

            self.session.messages.append({
                "role": "assistant",
                "content": response["content"]
            })

            if response["stop_reason"] == "end_turn":
                return {
                    "response": self._extract_text(response["content"]),
                    "requires_input": False
                }

            elif response["stop_reason"] == "tool_use":
                tool_results = []
                waiting_for_user = False
                final_response = None

                for block in response["content"]:
                    if block["type"] == "tool_use":
                        result = self._execute_tool(block["name"], block["input"])

                        if result.get("waiting_for_user"):
                            waiting_for_user = True
                            final_response = result
                        elif result.get("final"):
                            final_response = result

                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block["id"],
                            "content": json.dumps(result)
                        })

                # Every tool_use needs its tool_result, also when the turn ends here
                self.session.messages.append({
                    "role": "user",
                    "content": tool_results
                })
                SessionManager.save_session(self.session)

                if waiting_for_user:
                    return {
                        "response": final_response.get("question") or final_response.get("summary"),
                        "requires_input": True,
                        "action": final_response.get("action")
                    }

                if final_response and final_response.get("final"):
                    return {
                        "response": final_response["answer"],
                        "requires_input": False
                    }

            else:
                logger.warning(f"Unexpected stop reason: {response['stop_reason']}")
                return {
                    "response": self._extract_text(response["content"]),
                    "requires_input": False
                }

        return {
            "response": "Maximum iterations reached. Please try again.",
            "requires_input": False
        }

    @staticmethod
    def _extract_text(content: List[dict]) -> str:
        """Extract text from content blocks"""
        return "".join([b["text"] for b in content if b["type"] == "text"])


# ============= Lambda Handler =============

def lambda_handler(event, context):
    try:
        if event.get('httpMethod', '').upper() == 'OPTIONS':
            return {
                "statusCode": 200,
                "headers": {
                    'Access-Control-Allow-Origin': '*',
                    'Access-Control-Allow-Methods': '*',
                    'Access-Control-Allow-Headers': '*',
                    'Access-Control-Allow-Credentials': 'true',
                },
            }
        event = parse_request_body(event)
        user_id = event.get('user_id')
        message = event.get('message')
        if not user_id or not message:
            return {
                'statusCode': 400,
                'body': json.dumps({'error': 'user_id and message are required'})
            }
        user_id = str(user_id)
        session_id = event.get('session_id', f"{user_id}-{uuid.uuid4()}")

        session = SessionManager.get_or_create_session(session_id, user_id)
        chat_history = contextualize_chat_history(get_chat_history(user_id=user_id, limit=5))

        agent = RouterAgent(session=session, question=message)
        result = agent.process_message(message, chat_history)

        SessionManager.save_session(session)
        save_chat_message(user_id=user_id, question=message, answer=result.get('response'))
        return {
            'statusCode': 200,
            'body': json.dumps({
                **result,
                'session_id': session_id,
                'user_id': user_id
            })
        }

    except Exception:
        logger.exception("Error in lambda handler")
        return {
            'statusCode': 500,
            'body': json.dumps({'error': 'Internal server error'})
        }
