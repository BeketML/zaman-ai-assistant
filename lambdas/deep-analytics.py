import json
import boto3
import logging
import os
import time
from decimal import Decimal
from typing import Optional, Tuple
from boto3.dynamodb.conditions import Key, Attr
import pandas as pd
import requests

REGION = os.environ.get('REGION_NAME', 'eu-central-1')
MODEL_ID = os.environ.get('MODEL_ID')
WEB_SEARCH_LAMBDA_URL = os.environ.get('WEB_SEARCH_LAMBDA_URL')
# "transcations" is the real name of the hackathon table, not a typo to fix here
TRANSACTIONS_TABLE = os.environ.get('TRANSACTIONS_TABLE', 'transcations')
USER_INFO_TABLE = os.environ.get('USER_INFO_TABLE', 'user_info')

logger = logging.getLogger()
logger.setLevel(logging.INFO)

bedrock_runtime = boto3.client('bedrock-runtime', region_name=REGION)
dynamodb = boto3.resource('dynamodb', region_name=REGION)
table = dynamodb.Table(TRANSACTIONS_TABLE)
table_users_bad_habits = dynamodb.Table(USER_INFO_TABLE)


def get_transactions(start_date, end_date, user_id):
    # Convert user_id to integer if it is a string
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

def to_df(transactions):
    df = pd.DataFrame(transactions)
    return df

def clean_json_response(response) -> dict:
    """
    Cleans the model's response from markdown wrappers and extracts pure JSON.
    More robust version with multiple parsing strategies and fallbacks.
    """
    if not response:
        logger.warning("Empty response received")
        return {"error": "Empty response"}

    try:
        # Strategy 1: Already a dict
        if isinstance(response, dict):
            return response

        # Strategy 2: Convert to string if needed
        if not isinstance(response, str):
            response = str(response)

        response_stripped = response.strip()

        # Strategy 3: Direct JSON parsing
        if response_stripped.startswith('{') and response_stripped.endswith('}'):
            try:
                return json.loads(response_stripped)
            except json.JSONDecodeError:
                pass

        # Strategy 4: Look for array format (for product lists)
        if response_stripped.startswith('[') and response_stripped.endswith(']'):
            try:
                parsed_array = json.loads(response_stripped)
                if isinstance(parsed_array, list):
                    return parsed_array  # Return list directly for product names
            except json.JSONDecodeError:
                pass

        # Strategy 5: Extract from ```json blocks
        if '```json' in response:
            start_marker = '```json'
            end_marker = '```'

            start_index = response.find(start_marker)
            if start_index != -1:
                start_index += len(start_marker)
                while start_index < len(response) and response[start_index] in ['\n', '\r', ' ']:
                    start_index += 1

                end_index = response.find(end_marker, start_index)
                if end_index != -1:
                    json_text = response[start_index:end_index]
                else:
                    json_text = response[start_index:]

                cleaned_json = json_text.strip()
                if cleaned_json:
                    try:
                        return json.loads(cleaned_json)
                    except json.JSONDecodeError:
                        pass

        # Strategy 6: Extract from any ``` blocks
        if '```' in response:
            code_blocks = response.split('```')
            for block in code_blocks:
                block = block.strip()
                if (block.startswith('{') and block.endswith('}')) or (block.startswith('[') and block.endswith(']')):
                    try:
                        return json.loads(block)
                    except json.JSONDecodeError:
                        continue

        # Strategy 7: Find JSON object by braces
        first_open_brace = response.find('{')
        if first_open_brace != -1:
            json_text = response[first_open_brace:]

            brace_count = 0
            json_end = -1

            for i, char in enumerate(json_text):
                if char == '{':
                    brace_count += 1
                elif char == '}':
                    brace_count -= 1
                    if brace_count == 0:
                        json_end = i
                        break

            if json_end != -1:
                json_text = json_text[:json_end + 1]
                try:
                    return json.loads(json_text.strip())
                except json.JSONDecodeError:
                    pass

        # Strategy 8: Find JSON array by brackets
        first_open_bracket = response.find('[')
        if first_open_bracket != -1:
            json_text = response[first_open_bracket:]

            bracket_count = 0
            json_end = -1

            for i, char in enumerate(json_text):
                if char == '[':
                    bracket_count += 1
                elif char == ']':
                    bracket_count -= 1
                    if bracket_count == 0:
                        json_end = i
                        break

            if json_end != -1:
                json_text = json_text[:json_end + 1]
                try:
                    return json.loads(json_text.strip())
                except json.JSONDecodeError:
                    pass

        # If all strategies fail, log and return error
        logger.warning(f"Could not parse JSON from response: {response[:200]}...")
        return {"error": "Could not parse JSON", "raw_response": response}

    except Exception as e:
        logger.error(f"Unexpected error in clean_json_response: {e}")
        return {"error": "Parsing error", "raw_response": response}

def convert_floats_to_decimal(obj):
    """
    Recursively converts all float values to Decimal for DynamoDB.
    """
    if isinstance(obj, float):
        return Decimal(str(obj))
    elif isinstance(obj, dict):
        return {key: convert_floats_to_decimal(value) for key, value in obj.items()}
    elif isinstance(obj, list):
        return [convert_floats_to_decimal(item) for item in obj]
    else:
        return obj

def model_invoke(prompt: str) -> Tuple[str, int, int]:
    if not prompt or not prompt.strip():
        raise ValueError("Prompt cannot be empty")

    native_request = {
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": 4096,
        "temperature": 0.0,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": prompt.strip(),
                    }
                ],
            }
        ],
    }

    request = json.dumps(native_request)
    response = bedrock_runtime.invoke_model(modelId=MODEL_ID, body=request)
    response_body = response["body"].read()
    data = json.loads(response_body)

    usage = data.get("usage", {})
    input_tokens = usage.get("input_tokens", 0)
    output_tokens = usage.get("output_tokens", 0)
    content = data.get("content", [])
    text = content[0].get("text", "") if content else ""
    return text, input_tokens, output_tokens

def total_cost(df: pd.DataFrame) -> int:
    """Total spending; top-ups ("Пополнение") are income and do not count."""
    return int(df.loc[df['type'] != 'Пополнение', 'amount'].sum())

def top_20_purchase_category_costs(df: pd.DataFrame) -> Optional[pd.Series]:
    grouped = df[df['type'] == 'Покупка'].groupby('details')['amount'].sum()
    if grouped.empty:
        return None
    return grouped.sort_values(ascending=False).head(20)

class FinancialAnalysisChain:
    def __init__(self):
        self.categories = [
            "Транспорт",
            "Такси и каршеринг",
            "Питание и магазины",
            "Связь и интернет",
            "ЖКХ и квитанции",
            "Подписки и цифровые сервисы",
            "Пожертвования и религия",
            "Финансы и депозиты",
            "Штрафы и налоги",
            "Переводы частным лицам",
            "ИП и малый бизнес",
            "Снятие наличных и банкоматы",
            "Комиссии и прочее",
            "Автомобили и парковка",
            "Другое"
        ]

    def step1_categorize_purchases(self, top_purchases: pd.Series) -> dict:
        """Step 1: Categorize purchases."""
        if top_purchases is None or top_purchases.empty:
            return {"categories": [], "categorized_purchases": []}

        purchases_dict = top_purchases.head(30).to_dict()

        purchases_dict_clean = {}
        for key, value in purchases_dict.items():
            if hasattr(value, '__float__'):
                purchases_dict_clean[key] = float(value)
            else:
                purchases_dict_clean[key] = value

        prompt = f"""Categorize these purchases into the following categories (ONLY use exact category names as given, do NOT translate or make new categories):
Categories: {', '.join(self.categories)}

Purchases for analysis:
{json.dumps(purchases_dict_clean, ensure_ascii=False)}

Return JSON in the following format:
{{
  "categorized_purchases": [
    {{"product": "name", "amount": amount, "category": "category_from_list"}}
  ]
}}

Important: ONLY use categories from the provided list above. Do not translate them."""

        response, input_tokens, output_tokens = model_invoke(prompt)
        logger.info(f"Step 1 - Categories: Input tokens: {input_tokens}, Output tokens: {output_tokens}")

        result = clean_json_response(response)
        if isinstance(result, dict) and 'error' not in result:
            return result
        else:
            logger.warning(f"Step 1 failed, using fallback: {result}")
            # Fallback: put everything into the "other" category
            fallback_categorized = []
            for product, amount in purchases_dict_clean.items():
                fallback_categorized.append({
                    "product": product,
                    "amount": amount,
                    "category": "Другое"
                })
            return {"categorized_purchases": fallback_categorized}

    def step2_analyze_bad_habits(self, categorized_data: dict, month_cost: float, year_cost: float) -> dict:
        """Step 2: Analyze bad financial habits from categorized data."""
        try:
            categorized_data_clean = json.loads(json.dumps(categorized_data, default=float))
        except (TypeError, ValueError):
            categorized_data_clean = categorized_data

        prompt = f"""Analyze the categorized purchases and identify bad_habits (poor financial habits):

Categorized data: {json.dumps(categorized_data_clean, ensure_ascii=False)}
Total spending this month: {month_cost} KZT

Categories to use: {', '.join(self.categories)}

Find problematic financial habits and return JSON in the following format:
{{
  "total_habits": total_number_of_unique_problematic_categories,
  "bad_habits": [
    {{
      "category": "category",
      "total_cost": total_amount_in_category,
      "products": ["list_of_products_in_category"],
      "problem_level": "high/medium/low"
    }}
  ]
}}

Important: ONLY use categories from the provided list above. Do not translate or invent anything."""

        response, input_tokens, output_tokens = model_invoke(prompt)
        logger.info(f"Step 2 - Bad habits: Input tokens: {input_tokens}, Output tokens: {output_tokens}")

        result = clean_json_response(response)
        if isinstance(result, dict) and 'error' not in result:
            return result
        else:
            logger.warning(f"Step 2 failed, using fallback: {result}")
            # Fallback: a single generic habit
            return {
                "total_habits": 1,
                "bad_habits": [{
                    "category": "Общие расходы",
                    "total_cost": month_cost,
                    "products": ["Различные покупки"],
                    "problem_level": "medium"
                }]
            }

    def step3_generate_recommendations(self, bad_habits_data: dict, month_cost: float, year_cost: float, zamanbank_products: dict) -> str:
        """Step 3: Generate recommendations incorporating ZamanBank products."""
        try:
            bad_habits_data_clean = json.loads(json.dumps(bad_habits_data, default=float))
            zamanbank_products_clean = json.loads(json.dumps(zamanbank_products, default=float))
        except (TypeError, ValueError):
            bad_habits_data_clean = bad_habits_data
            zamanbank_products_clean = zamanbank_products

        prompt = f"""Based on the analysis, provide comprehensive recommendations incorporating suggested ZamanBank products:

Bad_habits analysis: {json.dumps(bad_habits_data_clean.get('bad_habits', [])[:3], ensure_ascii=False)}
Monthly spending: {month_cost} KZT
Yearly spending: {year_cost} KZT
Suggested ZamanBank products: {json.dumps(zamanbank_products_clean.get('suggested_products', [])[:3], ensure_ascii=False)}

Provide concise, actionable recommendations (3-4 points, 2-3 sentences each) that:
1. Address the most problematic bad habits
2. Incorporate specific ZamanBank products where relevant
3. Focus on concrete actions for saving money and improving financial health

Structure: Brief introduction, then numbered recommendations."""

        response, input_tokens, output_tokens = model_invoke(prompt)
        logger.info(f"Step 3 - Recommendations: Input tokens: {input_tokens}, Output tokens: {output_tokens}")

        return response.strip()

    def step4_suggest_zamanbank_products(self, bad_habits_data: dict, categorized_data: dict, month_cost: float) -> dict:
        """Step 4: Suggest ZamanBank products using iterative Perplexity API calls."""
        try:
            # Prepare the data for the Perplexity prompt
            bad_habits_clean = json.loads(json.dumps(bad_habits_data, default=float))
        except (TypeError, ValueError):
            bad_habits_clean = bad_habits_data

        # Step 1: get the names of ZamanBank products
        logger.info("Step 4a: Getting ZamanBank products list...")
        products_list = self._get_zamanbank_products_list(bad_habits_clean, month_cost)

        if not products_list:
            logger.warning("Step 4a: Failed to get products list, using fallback")
            return self._get_fallback_zamanbank_products(bad_habits_clean)

        logger.info(f"Step 4a: Got {len(products_list)} products: {products_list}")

        # Step 2: get the details of each product
        detailed_products = []
        for i, product_name in enumerate(products_list[:3]):  # At most 3 products
            logger.info(f"Step 4b.{i+1}: Getting details for '{product_name}'...")
            product_details = self._get_product_details(product_name, bad_habits_clean, month_cost)
            if product_details:
                detailed_products.append(product_details)
                logger.info(f"Step 4b.{i+1}: Successfully got details for '{product_name}'")
            else:
                logger.warning(f"Step 4b.{i+1}: Failed to get details for '{product_name}', skipping")

        if not detailed_products:
            logger.warning("Step 4b: Failed to get any product details, using fallback")
            return self._get_fallback_zamanbank_products(bad_habits_clean)

        return {
            "suggested_products": detailed_products,
            "summary": f"Рекомендуем {len(detailed_products)} продуктов ZamanBank для улучшения финансовой ситуации"
        }

    def _get_zamanbank_products_list(self, bad_habits_data: dict, month_cost: float) -> list:
        """Gets the names of ZamanBank products."""

        prompt = f"""Based on this financial analysis, suggest ONLY the names of 3-5 ZamanBank products that would help:

Monthly spending: {month_cost} KZT
Bad habits: {json.dumps(bad_habits_data.get('bad_habits', [])[:3], ensure_ascii=False)}

Return ONLY a JSON array with product names:
["Product Name 1", "Product Name 2", "Product Name 3"]

Focus on real ZamanBank products like savings accounts, cards, loans, apps."""

        try:
            response = self._call_web_search_lambda(prompt)
            if response:
                products_data = clean_json_response(response)

                # Check the answer for an error
                if isinstance(products_data, dict) and 'error' in products_data:
                    logger.warning(f"Error in Perplexity response for products list: {products_data.get('error')}")
                    return self._get_fallback_products_list()

                if isinstance(products_data, list):
                    logger.info(f"Got products list: {products_data}")
                    return products_data[:5]  # At most 5 products
                elif isinstance(products_data, dict) and 'products' in products_data:
                    logger.info(f"Got products from dict: {products_data['products']}")
                    return products_data['products'][:5]
                elif isinstance(products_data, dict) and 'suggested_products' in products_data:
                    # The full format came back, keep only the names
                    products = []
                    for item in products_data.get('suggested_products', []):
                        if isinstance(item, dict) and 'product_name' in item:
                            products.append(item['product_name'])
                    logger.info(f"Extracted product names: {products}")
                    return products[:5]
                else:
                    logger.warning(f"Unexpected response format for products list: {type(products_data)}")
                    return self._get_fallback_products_list()
            else:
                logger.warning("No response from Perplexity API for products list")
                return self._get_fallback_products_list()
        except Exception as e:
            logger.warning(f"Error getting products list: {e}")
            return self._get_fallback_products_list()

    def _get_product_details(self, product_name: str, bad_habits_data: dict, month_cost: float) -> dict:
        """Gets the details of one product."""

        prompt = f"""Get detailed information about this specific ZamanBank product: "{product_name}"

User context:
- Monthly spending: {month_cost} KZT
- Bad habits: {json.dumps(bad_habits_data.get('bad_habits', [])[:2], ensure_ascii=False)}

Provide ONLY JSON with these exact fields:
{{
  "product_name": "{product_name}",
  "product_type": "Type (e.g., Savings Account, Credit Card, etc.)",
  "description": "Brief description of what this product does",
  "benefit": "How this specific product helps the user",
  "target_issue": "Which bad habit this addresses",
  "estimated_savings": "Potential monthly savings in KZT",
  "link": "Direct link to this product on zamanbank.kz"
}}

Be specific about {product_name} - focus only on this one product."""

        try:
            response = self._call_web_search_lambda(prompt)
            if response:
                product_data = clean_json_response(response)

                # Check the answer for an error
                if isinstance(product_data, dict) and 'error' in product_data:
                    logger.warning(f"Error in Perplexity response for {product_name}: {product_data.get('error')}")
                    return self._get_fallback_product_details(product_name)

                if isinstance(product_data, dict) and 'product_name' in product_data:
                    logger.info(f"Got details for {product_name}")
                    return product_data
                else:
                    logger.warning(f"Unexpected response format for {product_name}: {type(product_data)}")
                    return self._get_fallback_product_details(product_name)
            else:
                logger.warning(f"No response from Perplexity API for {product_name}")
                return self._get_fallback_product_details(product_name)
        except Exception as e:
            logger.warning(f"Error getting details for {product_name}: {e}")
            return self._get_fallback_product_details(product_name)

    def _call_web_search_lambda(self, prompt: str) -> str:
        """Calls the web search Lambda and returns the answer text."""

        headers = {
            "Content-Type": "application/json"
        }

        payload = {
            "message": prompt
        }

        try:
            response = requests.post(WEB_SEARCH_LAMBDA_URL, headers=headers, json=payload, timeout=45)

            if response.status_code == 200:
                lambda_response = response.json()

                # Unwrap the body if this is a raw Lambda response
                if 'body' in lambda_response:
                    if isinstance(lambda_response['body'], str):
                        body_data = json.loads(lambda_response['body'])
                    else:
                        body_data = lambda_response['body']
                else:
                    body_data = lambda_response

                content = body_data.get('response', '')
                logger.info(f"Web Search Lambda call successful, response length: {len(content)}")

                if content:
                    citations = body_data.get('citations', [])
                    if citations:
                        logger.info(f"Got {len(citations)} citations from Web Search Lambda")
                else:
                    logger.warning("Web Search Lambda returned empty content")

                return content
            elif response.status_code == 503:
                logger.error("Web Search Lambda service unavailable (503)")
                return None
            elif response.status_code == 429:
                logger.error("Web Search Lambda rate limited (429)")
                return None
            else:
                logger.error(f"Web Search Lambda error: {response.status_code}, {response.text}")
                return None

        except requests.exceptions.Timeout:
            logger.error("Web Search Lambda timeout")
            return None
        except Exception as e:
            logger.error(f"Web Search Lambda request error: {e}")
            return None

    def _get_fallback_products_list(self) -> list:
        """Fallback list of ZamanBank products."""
        return ["ZamanBank Savings Account", "ZamanBank Digital App", "ZamanBank Cashback Card"]

    def _get_fallback_product_details(self, product_name: str) -> dict:
        """Fallback details for one product."""
        return {
            "product_name": product_name,
            "product_type": "Banking Product",
            "description": "ZamanBank product to help improve financial habits",
            "benefit": "Helps address identified financial issues",
            "target_issue": "Multiple bad habits",
            "estimated_savings": "5-15% monthly savings",
            "link": "https://zamanbank.kz"
        }

    def _get_fallback_zamanbank_products(self, bad_habits_data: dict) -> dict:
        """Fallback ZamanBank products for when the Perplexity API is unavailable."""
        return {
            "suggested_products": [
                {
                    "product_name": "ZamanBank Savings Account",
                    "product_type": "Savings Account",
                    "description": "Shariah-compliant savings account with competitive returns",
                    "benefit": "Helps reduce cash withdrawals and build savings",
                    "target_issue": "High cash withdrawals",
                    "estimated_savings": "5-10% monthly savings",
                    "link": "https://zamanbank.kz/deposits"
                },
                {
                    "product_name": "ZamanBank Digital App",
                    "product_type": "Mobile Banking",
                    "description": "Digital banking app for expense tracking and budgeting",
                    "benefit": "Better expense tracking and budgeting",
                    "target_issue": "Poor spending control",
                    "estimated_savings": "10-15% expense reduction",
                    "link": "https://play.google.com/store/apps/details?id=kz.zamanbank.sme"
                },
                {
                    "product_name": "ZamanBank Cashback Card",
                    "product_type": "Credit Card",
                    "description": "Cashback card for everyday purchases",
                    "benefit": "Earn cashback on daily expenses",
                    "target_issue": "High spending on food and shopping",
                    "estimated_savings": "2-5% cashback on purchases",
                    "link": "https://zamanbank.kz/cards"
                }
            ],
            "summary": "Рекомендации на основе стандартных продуктов ZamanBank"
        }

    def execute_chain(self, top_purchases: pd.Series, month_cost: float, year_cost: float,
                     start_date: str, end_date: str, user_id: int) -> dict:
        """Executes the full analysis chain."""

        try:
            logger.info("Chain Step 1: Categorizing purchases...")
            categorized_data = self.step1_categorize_purchases(top_purchases)

            logger.info("Chain Step 2: Analyzing bad habits...")
            bad_habits_data = self.step2_analyze_bad_habits(categorized_data, month_cost, year_cost)

            logger.info("Chain Step 3: Suggesting ZamanBank products...")
            zamanbank_products = self.step4_suggest_zamanbank_products(bad_habits_data, categorized_data, month_cost)

            logger.info("Chain Step 4: Generating final recommendations incorporating ZamanBank products...")
            recommendations = self.step3_generate_recommendations(bad_habits_data, month_cost, year_cost, zamanbank_products)

            final_result = {
                **bad_habits_data,
                "month_cost": month_cost,
                "year_cost": year_cost,
                "recommendations": recommendations,
                "zamanbank_products": zamanbank_products,
                "categorized_data": categorized_data
            }

            logger.info(f"Chain completed successfully. Final result keys: {list(final_result.keys())}")
            return final_result

        except Exception as e:
            logger.error(f"Error in chain execution: {e}")
            # Fallback: return a basic result
            return {
                "total_habits": 1,
                "bad_habits": [{
                    "category": "Общие расходы",
                    "total_cost": month_cost,
                    "products": ["Различные покупки"],
                    "problem_level": "medium"
                }],
                "month_cost": month_cost,
                "year_cost": year_cost,
                "recommendations": "Рекомендуем контролировать расходы и использовать банковские продукты для улучшения финансового состояния.",
                "zamanbank_products": self._get_fallback_zamanbank_products({}),
                "categorized_data": {"categorized_purchases": []}
            }


def lambda_handler(event, context):
    start_time = time.time()
    try:
        # Handle CORS preflight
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

        # Parse HTTP body or local input
        if 'body' in event and isinstance(event['body'], str):
            try:
                body = json.loads(event['body'])
            except Exception as e:
                logger.error(f"Could not parse JSON body: {e}")
                body = {}
        else:
            body = event

        start_date = body.get('start_date')
        end_date = body.get('end_date')
        user_id = body.get('user_id')

        # Validate required parameters
        if not (start_date and end_date and user_id):
            return {
                'statusCode': 400,
                'body': json.dumps({
                    'error': 'Missing required parameters: start_date, end_date, user_id',
                    'status': 0
                })
            }

        logger.info(f"Processing request for user_id: {user_id}, period: {start_date} to {end_date}")

        transactions = get_transactions(start_date, end_date, user_id)

        if not transactions:
            return {
                'statusCode': 200,
                'body': json.dumps({
                    'message': 'No transactions found for the specified period',
                    'user_id': user_id,
                    'period': f"{start_date} to {end_date}",
                    'status': 1
                })
            }

        df = to_df(transactions)
        logger.info(f"Found {len(transactions)} transactions in dataframe")

        month_cost = total_cost(df)
        # Year to date, up to the end of the requested period
        year_cost = total_cost(to_df(get_transactions(min(start_date, f"{end_date[:4]}-01-01"), end_date, user_id)))
        top_purchases = top_20_purchase_category_costs(df)

        # Use Sequential Chain for the analysis
        logger.info("Starting Sequential Chain analysis...")
        chain = FinancialAnalysisChain()
        cleaned_analysis = chain.execute_chain(
            top_purchases=top_purchases,
            month_cost=month_cost,
            year_cost=year_cost,
            start_date=start_date,
            end_date=end_date,
            user_id=user_id
        )
        logger.info(f"Chain analysis completed. Result type: {type(cleaned_analysis)}")

        end_time = time.time()
        processing_time = end_time - start_time

        try:
            ddb_analysis = convert_floats_to_decimal(cleaned_analysis)
            table_users_bad_habits.put_item(Item={
                'user_id': str(user_id),  # the other services read this key as a string
                'analysis': ddb_analysis,
            })
            logger.info(f"Successfully saved analysis to DynamoDB for user {user_id}")
        except Exception as e:
            logger.error(f"Failed to save analysis to DynamoDB: {e}")

        data = {
            'analysis': cleaned_analysis,
            'user_id': user_id,
            'processing_time': processing_time,
            'chain_used': True,
            'status': 1
        }

        return {
            'statusCode': 200,
            'body': json.dumps(data, default=str)
        }

    except Exception:
        logger.exception("Error in deep-analytics handler")
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': 'Internal server error',
                'status': 0
            })
        }
